"""The gateway's service: one OpenAI-compatible endpoint in front of every engine (docs/plan.md, §4.2).

A chat completion goes through these steps, each a promise to the caller:

1. Read: the body and Alfred's headers (alfred.gateway.protocol). A request
   that cannot be answered is refused, 400, before anything is spent.
2. Route: to the local engine. The hosted path, and the four locks that guard
   it, arrive with A3.4; a request that does not ask for it never takes it.
3. Ceiling: a call of a run whose calls have taken ``run_tokens`` already is
   refused, 429. A call is measured when it ends, so the one that crosses the
   line finishes, and the next is refused: a loop cannot run away.
4. Memo: a call a run has made before is answered from its memo, and nothing
   is sent (alfred.gateway.memo).
5. Send: with the budget class's priority (vLLM serves lower numbers first:
   a voice turn before an overnight batch) and its deadline.
6. Answer: whole, or streamed as it comes. A caller that hangs up mid-stream
   closes the engine's request too: the engine stops, and the call is logged
   as cancelled.
7. Log: every call, answered or not, in model_call, in the same transaction
   as its answer goes into the memo. Never what was said.

Each answer carries X-Alfred-Call (the call's id in model_call) and
X-Alfred-Memo (hit, miss, or off for a call outside any run).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import time
import typing
from dataclasses import dataclass
from http import HTTPStatus

import anyio
import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from alfred.core.ids import uuid7
from alfred.gateway.engines import EngineError, Upstream
from alfred.gateway.memo import memo_key
from alfred.gateway.protocol import Ask, BadRequestError, Body, error, read_ask
from alfred.gateway.streams import Assembler, is_usage_only, replay
from alfred.store import calls, database
from alfred.store.vocabulary import BudgetClass, CallOutcome, Engine

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Mapping

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine
    from starlette.requests import Request
    from starlette.responses import Response

    from alfred.core.settings import Settings

__all__ = ["CALL", "DEADLINES", "MEMO", "PRIORITIES", "Gateway", "create_app"]

CALL = "x-alfred-call"
MEMO = "x-alfred-memo"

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
            memo_hit=memo_hit,
            streamed=streamed,
            finish_reason=choices[0].get("finish_reason"),
            error=error,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            cached_tokens=details.get("cached_tokens"),
            first_token_ms=first_token_ms,
        )


class Gateway:
    """The gateway's state: the store, the engines, and the limits it keeps."""

    def __init__(
        self,
        *,
        database: AsyncEngine,
        local: Upstream,
        run_tokens: int,
        deadlines: Mapping[BudgetClass, float] = DEADLINES,
    ) -> None:
        self.database = database
        self.local = local
        self.run_tokens = run_tokens
        self.deadlines = deadlines

    @classmethod
    def from_settings(cls, settings: Settings, *, local_transport: httpx.AsyncBaseTransport | None = None) -> Gateway:
        local = Upstream(
            Engine.LOCAL,
            settings.local.url,
            settings.local.model,
            weights=settings.local.weights,
            transport=local_transport,
        )
        return cls(
            database=database.async_engine(settings.database), local=local, run_tokens=settings.gateway.run_tokens
        )

    async def aclose(self) -> None:
        await self.local.aclose()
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
            ask = read_ask(request.headers, await request.json())
        except json.JSONDecodeError:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", "the body is not JSON")
        except BadRequestError as refusal:
            return error(HTTPStatus.BAD_REQUEST, "invalid_request_error", str(refusal))
        upstream = self.route(ask)
        log = _Log(ask, upstream, clock)
        body = {**ask.body, "model": upstream.model}
        key = memo_key(upstream, body)
        if ask.run_id is not None and (answered := await self._from_the_run(log, ask.run_id, key)) is not None:
            return answered
        return await self._send(log, body, key)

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
        """Send the request to its engine, with its priority, and answer with what comes back."""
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

    def route(self, _ask: Ask) -> Upstream:
        """Return the engine that answers ``ask``: the local one, for every request (A3.4 adds the hosted path)."""
        return self.local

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
