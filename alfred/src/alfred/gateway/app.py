"""The gateway's service: one OpenAI-compatible endpoint in front of every engine (docs/plan.md, §4.2).

A chat completion goes through these steps, each a promise to the caller:

1. Read: the body and Alfred's headers (alfred.gateway.protocol). A request
   that cannot be answered is refused, 400, before anything is spent.
2. Route: a request is answered on the box, unless it asks the gateway to
   render it (X-Alfred-Render) and every lock lets it leave (below).
3. Ceiling: a call of a run whose calls have taken ``run_tokens`` already is
   refused, 429. A call is measured when it ends, so the one that reaches the
   line finishes, and the next is refused: a loop cannot run away.
4. Memo: a call a run has made before is answered from its memo, and nothing
   is sent (alfred.gateway.memo).
5. Send: to the local engine with the budget class's priority (vLLM serves
   lower numbers first: a voice turn before an overnight batch), and with the
   class's deadline everywhere.
6. Answer: whole, or streamed as it comes. A caller that hangs up mid-stream
   closes the engine's request too: the engine stops, and the call is logged
   as cancelled.
7. Log: every call, answered or not, in model_call, in the same transaction
   as its answer goes into the memo. Never what was said.

What may leave the box (§11.1). A request goes to the hosted engine only if:
- it is rendered by the gateway, from a template and a context pack: it
  carries no free text (alfred.gateway.render);
- the hosted engine is on, and has its key;
- its task is one ``[hosted] tasks`` allows, and its template serves that
  task (lock 1);
- the pack and every row in it are public, which a declassified spec can
  be, and nothing else personal ever is (locks 2 and 3);
- the database admits it to the hosted audit, re-reading every label under
  locks, checking the switch and the 24 hours' ceiling, and the admission is
  committed before a byte is sent (locks 3 and 4; m0002).
Otherwise it fails closed: the same template and pack are answered on the
box, and X-Alfred-Fallback says why. A lock that refused it is logged as a
refused hosted call, for the audit view. An answer that left carries
X-Alfred-Audit, its row in the hosted audit.

Each answer carries X-Alfred-Call (the call's id in model_call),
X-Alfred-Memo (hit, miss, or off for a call outside any run) and
X-Alfred-Engine (local or hosted).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import time
import typing
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from http import HTTPStatus

import anyio
import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.gateway import render
from alfred.gateway.engines import EngineError, Upstream
from alfred.gateway.memo import memo_key
from alfred.gateway.protocol import (
    RENDER,
    Ask,
    BadRequestError,
    Body,
    RenderAsk,
    encode,
    error,
    read_ask,
    read_rendered,
)
from alfred.gateway.streams import Assembler, is_usage_only, replay
from alfred.store import calls, database, hosted, packs
from alfred.store.vocabulary import BudgetClass, CallOutcome, Engine
from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Mapping

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine
    from starlette.datastructures import Headers
    from starlette.requests import Request
    from starlette.responses import Response

    from alfred.core.settings import Settings

__all__ = [
    "AUDIT",
    "CALL",
    "DEADLINES",
    "ENGINE",
    "FALLBACK",
    "MEMO",
    "PRIORITIES",
    "Gateway",
    "Hosted",
    "create_app",
]

CALL = "x-alfred-call"
MEMO = "x-alfred-memo"
ENGINE = "x-alfred-engine"
FALLBACK = "x-alfred-fallback"
AUDIT = "x-alfred-audit"

# How long a call of each budget class may take, end to end, in seconds.
DEADLINES: Mapping[BudgetClass, float] = {
    BudgetClass.REFLEX: 20.0,
    BudgetClass.NORMAL: 180.0,
    BudgetClass.DEEP: 900.0,
    BudgetClass.MAX: 3600.0,
}

# vLLM's priority scheduling (--scheduling-policy priority): lower is served first.
PRIORITIES: Mapping[BudgetClass, int] = {
    BudgetClass.REFLEX: 0,
    BudgetClass.NORMAL: 1,
    BudgetClass.DEEP: 2,
    BudgetClass.MAX: 3,
}

_MILLION = Decimal(1_000_000)
_CENT_OF_A_CENT = Decimal("0.000001")  # model_call.dollars and hosted_audit's columns: numeric(12, 6)


@dataclass(frozen=True)
class Hosted:
    """The hosted engine, and the terms it is used on: which tasks (lock 1), at what price, under what ceiling."""

    upstream: Upstream
    tasks: frozenset[str]
    input_dollars: Decimal  # per million tokens
    output_dollars: Decimal
    ceiling_dollars: Decimal  # what any 24 hours may cost

    def reserve(self, content: bytes, max_tokens: int) -> Decimal:
        """Return the most a request can cost: a token is at least a byte, and an answer at most max_tokens."""
        dollars = (len(content) * self.input_dollars + max_tokens * self.output_dollars) / _MILLION
        return dollars.quantize(_CENT_OF_A_CENT, rounding=ROUND_UP)

    def cost(self, completion: Body, reserved: Decimal) -> Decimal:
        """Return what an answer cost, by the usage it reports; the most it could have, if it reports none."""
        usage = typing.cast("Body", completion.get("usage") or {})
        if "prompt_tokens" not in usage or "completion_tokens" not in usage:
            return reserved
        dollars = (
            int(usage["prompt_tokens"]) * self.input_dollars + int(usage["completion_tokens"]) * self.output_dollars
        ) / _MILLION
        return dollars.quantize(_CENT_OF_A_CENT, rounding=ROUND_UP)


@dataclass(frozen=True)
class _Clock:
    """When a call started: the wall clock for its log, and a monotonic one for its durations."""

    at: dt.datetime
    monotonic: float

    @classmethod
    def start(cls) -> _Clock:
        return cls(at=dt.datetime.now(dt.UTC), monotonic=time.monotonic())

    def elapsed_ms(self) -> int:
        return round((time.monotonic() - self.monotonic) * 1000)


@dataclass(frozen=True)
class _Log:
    """What every log of one call shares; ``ended`` makes the record."""

    ask: Ask
    upstream: Upstream
    clock: _Clock

    def ended(
        self,
        outcome: CallOutcome,
        *,
        error: str | None = None,
        completion: Body | None = None,
        memo_hit: bool = False,
        streamed: bool = False,
        first_token_ms: int | None = None,
        audit_id: uuid.UUID | None = None,
        dollars: Decimal | None = None,
    ) -> calls.Call:
        usage = typing.cast("Body", (completion or {}).get("usage") or {}) if not memo_hit else {}
        details = typing.cast("Body", usage.get("prompt_tokens_details") or {})
        choices = typing.cast("list[Body]", (completion or {}).get("choices") or [{}])
        return calls.Call(
            task=self.ask.task,
            budget=self.ask.budget,
            engine=self.upstream.engine,
            model=self.upstream.model,
            weights=self.upstream.weights,
            outcome=outcome,
            started_at=self.clock.at,
            total_ms=self.clock.elapsed_ms(),
            run_id=self.ask.run_id,
            audit_id=audit_id,
            memo_hit=memo_hit,
            streamed=streamed,
            finish_reason=choices[0].get("finish_reason"),
            error=error,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            cached_tokens=details.get("cached_tokens"),
            dollars=dollars,
            first_token_ms=first_token_ms,
        )


@dataclass(frozen=True)
class _Fallback:
    """Why a rendered request stays on the box; ``refused``: a lock said no, which the log keeps."""

    reason: str
    refused: bool


class Gateway:
    """The gateway's state: the store, the engines, and the limits it keeps."""

    def __init__(
        self,
        *,
        database: AsyncEngine,
        local: Upstream,
        run_tokens: int,
        hosted: Hosted | None = None,
        deadlines: Mapping[BudgetClass, float] = DEADLINES,
    ) -> None:
        self.database = database
        self.local = local
        self.hosted = hosted
        self.run_tokens = run_tokens
        self.deadlines = deadlines

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        local_transport: httpx.AsyncBaseTransport | None = None,
        hosted_transport: httpx.AsyncBaseTransport | None = None,
    ) -> Gateway:
        local = Upstream(
            Engine.LOCAL,
            settings.local.url,
            settings.local.model,
            weights=settings.local.weights,
            transport=local_transport,
        )
        terms = settings.hosted
        offered: Hosted | None = None
        if terms.enabled and terms.key.reveal():
            upstream = Upstream(
                Engine.HOSTED,
                terms.url,
                terms.model,
                weights=terms.weights,
                key=terms.key,
                proxy=terms.proxy,
                transport=hosted_transport,
            )
            offered = Hosted(
                upstream=upstream,
                tasks=frozenset(terms.tasks),
                input_dollars=Decimal(str(terms.input_dollars)),
                output_dollars=Decimal(str(terms.output_dollars)),
                ceiling_dollars=Decimal(str(terms.daily_dollars)),
            )
        store = database.async_engine(settings.database)
        return cls(database=store, local=local, hosted=offered, run_tokens=settings.gateway.run_tokens)

    async def aclose(self) -> None:
        await self.local.aclose()
        if self.hosted is not None:
            await self.hosted.upstream.aclose()
        await self.database.dispose()

    async def store[T](self, work: Callable[..., T], *args: object) -> T:
        """Run a repository function in a transaction of its own."""
        async with self.database.begin() as connection:
            return await connection.run_sync(work, *args)

    # ---- the routes ------------------------------------------------------------------------------

    async def chat(self, request: Request) -> Response:
        """Answer a chat completion: steps 1 to 7 of this module's docstring."""
        clock = _Clock.start()
        try:
            raw = await request.json()
        except json.JSONDecodeError:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", "the body is not JSON")
        if RENDER in request.headers:
            return await self._rendered(request.headers, raw, clock)
        try:
            ask = read_ask(request.headers, raw)
        except BadRequestError as refusal:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", str(refusal))
        return await self._answer_locally(ask, clock)

    async def models(self, _request: Request) -> Response:
        model = {"id": self.local.model, "object": "model", "owned_by": "alfred"}
        return JSONResponse({"object": "list", "data": [model]})

    async def health(self, _request: Request) -> Response:
        try:
            async with self.database.connect() as connection:
                await connection.execute(sa.text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse({"status": "the store is unreachable"}, status_code=HTTPStatus.SERVICE_UNAVAILABLE)
        return JSONResponse({"status": "ok"})

    # ---- the local path ----------------------------------------------------------------------------

    async def _answer_locally(self, ask: Ask, clock: _Clock) -> Response:
        """Answer on the box: the run's ceiling and memo, then the local engine."""
        log = _Log(ask, self.local, clock)
        body = {**ask.body, "model": self.local.model}
        key = memo_key(self.local, body)
        answered = None if ask.run_id is None else await self._from_the_run(log, ask.run_id, key)
        response = answered or await self._send(log, body, key)
        response.headers[ENGINE] = Engine.LOCAL.value
        return response

    async def _from_the_run(self, log: _Log, run_id: str, key: str) -> Response | None:
        """Answer from what the run has: a refusal, if its tokens are spent; its memo's answer; or nothing."""
        spent = await self.store(calls.run_tokens, run_id)
        if spent >= self.run_tokens:
            message = f"the run's token budget is spent: {spent} of {self.run_tokens}"
            call_id = await self.store(_settle, log.ended(CallOutcome.REFUSED, error=message))
            return error(HTTPStatus.TOO_MANY_REQUESTS, "budget_exhausted", message, {CALL: str(call_id)})
        remembered = await self.store(calls.remembered, run_id, key)
        if remembered is None:
            return None
        ask = log.ask
        call = log.ended(CallOutcome.ANSWERED, completion=remembered, memo_hit=True, streamed=ask.stream)
        headers = {CALL: str(await self.store(_settle, call)), MEMO: "hit"}
        if ask.stream:
            events = _iterate(replay(remembered, usage_asked=ask.usage_asked))
            return StreamingResponse(events, media_type="text/event-stream", headers=headers)
        return JSONResponse(remembered, headers=headers)

    async def _send(self, log: _Log, body: Body, key: str) -> Response:
        """Send the request to the local engine, with its priority, and answer with what comes back."""
        ask, upstream = log.ask, log.upstream
        sent = {**body, "priority": PRIORITIES[ask.budget]}
        memo = "off" if ask.run_id is None else "miss"
        if ask.stream:
            sent["stream_options"] = {"include_usage": True}  # always: the log counts the tokens
            call_id = uuid7()
            relay = self._relay(log, sent, key, call_id)
            return StreamingResponse(relay, media_type="text/event-stream", headers={CALL: str(call_id), MEMO: memo})
        try:
            completion = await upstream.complete(sent, deadline=self.deadlines[ask.budget])
        except EngineError as failure:
            call_id = await self.store(_settle, log.ended(failure.outcome, error=failure.message))
            return _failed(failure, {CALL: str(call_id), MEMO: memo})
        call = log.ended(CallOutcome.ANSWERED, completion=completion)
        call_id = await self.store(_settle, call, None, key, completion)
        return JSONResponse(completion, headers={CALL: str(call_id), MEMO: memo})

    # ---- the rendered path, and what may leave the box ---------------------------------------------

    async def _rendered(self, headers: Headers, raw: object, clock: _Clock) -> Response:
        """Render a template with a pack, and answer off the box if every lock allows, on it if not."""
        try:
            asked = read_rendered(headers, raw)
            template = render.load(asked.template)
        except (BadRequestError, render.TemplateError) as refusal:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", str(refusal))
        if template.task != asked.task:
            message = f"template {template.ref} serves the task {template.task}, not {asked.task}"
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", message)
        pack = await self.store(packs.read_pack, asked.pack_id)
        if pack is None:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", f"there is no context pack {asked.pack_id}")
        try:
            messages = render.render(template, pack)
        except render.TemplateError as refusal:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", str(refusal))
        max_tokens = min(int(asked.parameters.get("max_tokens", template.max_tokens)), template.max_tokens)
        body = {"messages": messages, **asked.parameters, "max_tokens": max_tokens}
        ask = Ask(task=asked.task, budget=asked.budget, run_id=asked.run_id, body=body, stream=False, usage_asked=False)

        fallback = self._stays_home(ask, pack)
        if fallback is None:
            outcome = await self._off_the_box(ask, asked, template, clock)
            if not isinstance(outcome, _Fallback):
                return outcome
            fallback = outcome
        if fallback.refused and self.hosted is not None:
            refusal = _Log(ask, self.hosted.upstream, clock).ended(CallOutcome.REFUSED, error=fallback.reason)
            await self.store(_settle, refusal)
        response = await self._answer_locally(ask, clock)
        response.headers[FALLBACK] = fallback.reason
        return response

    def _stays_home(self, ask: Ask, pack: packs.Pack) -> _Fallback | None:
        """Return why a rendered request must stay on the box, by what the gateway knows; None if it may go."""
        if self.hosted is None:
            return _Fallback("hosted calls are off", refused=False)
        if ask.task not in self.hosted.tasks:
            return _Fallback(f"the task {ask.task} may not leave the box", refused=False)
        private = [item.ref for item in pack.items if item.label is not Label.PUBLIC]
        if private or pack.label is not Label.PUBLIC:
            named = ", ".join(private) if private else f"the pack, which is {pack.label.value}"
            return _Fallback(f"{hosted.Lock.NOT_PUBLIC.value}: not public: {named}", refused=True)
        return None

    async def _off_the_box(
        self, ask: Ask, asked: RenderAsk, template: render.Template, clock: _Clock
    ) -> Response | _Fallback:
        """Send a rendered request to the hosted engine, once the database has admitted it to the record."""
        terms = self.hosted
        if terms is None:  # _stays_home lets a request go only when there is a hosted engine
            raise RuntimeError("a request may leave the box only for a hosted engine")
        upstream = terms.upstream
        log = _Log(ask, upstream, clock)
        body = {**ask.body, "model": upstream.model}
        key = memo_key(upstream, body)
        if ask.run_id is not None and (answered := await self._from_the_run(log, ask.run_id, key)) is not None:
            answered.headers[ENGINE] = Engine.HOSTED.value
            return answered
        content = encode(body)  # the very bytes the engine gets (Upstream.complete encodes the same way)
        hasher = Blake3()
        hasher.update(content)
        reserved = terms.reserve(content, int(body["max_tokens"]))
        admission = hosted.Admission(
            task=ask.task,
            template=template.ref,
            pack_id=asked.pack_id,
            url=upstream.endpoint,
            model=upstream.model,
            body=content,
            body_hash=hasher.hexdigest(),
            reserved_dollars=reserved,
            ceiling_dollars=terms.ceiling_dollars,
            run_id=ask.run_id,
        )
        try:
            audit_id = await self.store(hosted.admit, admission)  # committed: on the record before a byte leaves
        except hosted.HostedRefusalError as refusal:
            return _Fallback(str(refusal), refused=True)
        headers = {ENGINE: Engine.HOSTED.value, AUDIT: str(audit_id), MEMO: "off" if ask.run_id is None else "miss"}
        try:
            completion = await upstream.complete(body, deadline=self.deadlines[ask.budget])
        except EngineError as failure:
            # A request that timed out may still be billed; one the engine refused, or never got, is not.
            dollars = reserved if failure.outcome is CallOutcome.TIMED_OUT else Decimal(0)
            call = log.ended(failure.outcome, error=failure.message, audit_id=audit_id, dollars=dollars)
            return _failed(failure, {CALL: str(await self.store(_settle, call)), **headers})
        call = log.ended(
            CallOutcome.ANSWERED, completion=completion, audit_id=audit_id, dollars=terms.cost(completion, reserved)
        )
        call_id = await self.store(_settle, call, None, key, completion)
        return JSONResponse(completion, headers={CALL: str(call_id), **headers})

    # ---- streaming -----------------------------------------------------------------------------------

    async def _relay(self, log: _Log, sent: Body, key: str, call_id: uuid.UUID) -> AsyncIterator[str]:
        """Pass the engine's stream on as it comes, then log the call, however the stream ended.

        Errors after the stream began arrive as a last event, {"error": ...},
        as OpenAI's own streams send them: the HTTP status is long gone.
        """
        upstream, ask = log.upstream, log.ask
        assembler = Assembler()
        first_token_ms: int | None = None
        outcome, message = CallOutcome.CANCELLED, "the caller hung up"
        deadline_at = anyio.current_time() + self.deadlines[ask.budget]
        try:
            async with upstream.streaming(sent, deadline_at=deadline_at) as events:
                while (event := await upstream.next_event(events, deadline_at=deadline_at)) is not None:
                    assembler.add(event.chunk)
                    if first_token_ms is None and _says_something(event.chunk):
                        first_token_ms = log.clock.elapsed_ms()
                    if is_usage_only(event.chunk) and not ask.usage_asked:
                        continue  # asked for by the gateway, for its log: not the caller's
                    yield f"data: {event.data}\n\n"
            yield "data: [DONE]\n\n"
            outcome, message = CallOutcome.ANSWERED, None
        except EngineError as failure:
            outcome, message = failure.outcome, failure.message
            yield f"data: {json.dumps({'error': {'message': failure.message, 'type': failure.kind}})}\n\n"
        finally:
            # Shielded: a caller who hung up cancelled this task, and the log must still be written.
            with anyio.CancelScope(shield=True):
                completion = assembler.completion()
                call = log.ended(
                    outcome, error=message, completion=completion, streamed=True, first_token_ms=first_token_ms
                )
                await self.store(_settle, call, call_id, key, completion)


def _settle(
    connection: sa.Connection,
    call: calls.Call,
    call_id: uuid.UUID | None = None,
    key: str | None = None,
    completion: Body | None = None,
) -> uuid.UUID:
    """Log a call, and keep its answer in its run's memo if it was answered afresh: both, or neither."""
    fresh = call.outcome is CallOutcome.ANSWERED and not call.memo_hit
    if fresh and call.run_id is not None and key is not None and completion is not None:
        calls.remember(connection, call.run_id, key, completion)
    return calls.record_call(connection, call, id_=call_id)


def _says_something(chunk: Body) -> bool:
    """Whether a chunk carries any of the answer: text, reasoning, or a tool call."""
    for choice in typing.cast("list[Body]", chunk.get("choices") or []):
        delta = typing.cast("Body", choice.get("delta") or {})
        if any(value for key, value in delta.items() if key != "role"):
            return True
    return False


def _failed(failure: EngineError, headers: Mapping[str, str]) -> Response:
    body: Body = {"error": {"message": failure.message, "type": failure.kind}}
    if failure.detail is not None:
        body["error"]["engine"] = failure.detail  # the engine's own words: for the caller, never the log
    return JSONResponse(body, status_code=failure.status, headers=headers)


async def _iterate(events: Iterable[str]) -> AsyncIterator[str]:
    for event in events:
        yield event


def create_app(gateway: Gateway) -> Starlette:
    """Return the gateway's ASGI application."""

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        yield
        await gateway.aclose()

    return Starlette(
        routes=[
            Route("/v1/chat/completions", gateway.chat, methods=["POST"]),
            Route("/v1/models", gateway.models, methods=["GET"]),
            Route("/health", gateway.health, methods=["GET"]),
        ],
        lifespan=lifespan,
    )
