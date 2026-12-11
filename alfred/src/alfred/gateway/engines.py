"""The engines the gateway calls, and the one client that reaches each.

Every request to an engine leaves from here, as a JSON body Alfred wrote,
through an httpx client Alfred configured:

* It says who it is in one word, "alfred", and nothing about Python, httpx or
  the OS (docs/telemetry.md). It sends no X-Alfred-* header on.
* It reads nothing from the environment (``trust_env=False``): no proxy, CA
  bundle or credentials Alfred did not choose. A proxy set for the rest of the
  box must not carry the call to the engine on 127.0.0.1, nor reroute a hosted
  call; the hosted path names its proxy itself (A3.4).
* It sets no read timeout. The deadline is the caller's, a whole call's
  (``anyio.fail_after``), which holds on any transport: a socket, or the fake
  engine in-process, where a transport's timeouts never fire.

Failures are EngineError, in the gateway's words: an engine's error body may
quote the request, so it goes back to the caller, and never into a log.
"""

from __future__ import annotations

import contextlib
import json
import typing
from dataclasses import dataclass
from http import HTTPStatus

import anyio
import httpx

from alfred.gateway.protocol import encode
from alfred.store.vocabulary import CallOutcome, Engine

if typing.TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator

    from alfred.core.settings import Secret
    from alfred.gateway.protocol import Body

__all__ = ["USER_AGENT", "EngineError", "Event", "Upstream"]

USER_AGENT = "alfred"


class EngineError(Exception):
    """A call to an engine that did not end in an answer."""

    def __init__(
        self, outcome: CallOutcome, status: HTTPStatus, kind: str, message: str, detail: object = None
    ) -> None:
        super().__init__(message)
        self.outcome = outcome  # how the call ended, for its log
        self.status = status  # what the gateway answers its caller
        self.kind = kind  # the error's type, in OpenAI's shape
        self.message = message  # the gateway's own words: safe to log
        self.detail = detail  # the engine's error body, if it sent one: for the caller alone


@dataclass(frozen=True)
class Event:
    """One server-sent event of a stream: its data as the engine sent it, and parsed."""

    data: str
    chunk: Body


class Upstream:
    """One engine: where it is, which model it serves, and the client that reaches it."""

    def __init__(
        self,
        engine: Engine,
        url: str,
        model: str,
        *,
        weights: str = "",
        key: Secret | None = None,
        proxy: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.engine = engine
        self.model = model
        self.weights = weights
        self.endpoint = f"{url.rstrip('/')}/chat/completions"  # where a request goes: what an audit row records
        headers = {"user-agent": USER_AGENT, "content-type": "application/json"}
        if key is not None and key.reveal():
            headers["authorization"] = f"Bearer {key.reveal()}"
        self.client = httpx.AsyncClient(
            base_url=url.rstrip("/") + "/",
            headers=headers,
            transport=transport,
            proxy=proxy or None,  # the one the settings name, if any: never the environment's
            trust_env=False,
            timeout=httpx.Timeout(10.0, read=None),  # connecting, writing, pooling: 10 s; reading: the deadline
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def complete(self, body: Body, *, deadline: float) -> Body:
        """Return the engine's whole answer to ``body``, or raise EngineError."""
        try:
            with anyio.fail_after(deadline):
                response = await self.client.post("chat/completions", content=encode(body))
        except TimeoutError:
            raise self._timed_out() from None
        except httpx.TransportError:
            raise self._unreachable() from None
        if response.status_code != HTTPStatus.OK:
            raise self._refused(response)
        try:
            completion = response.json()
        except json.JSONDecodeError:
            completion = None
        if not isinstance(completion, dict):
            raise self._garbled("its answer is not a JSON object")
        return typing.cast("Body", completion)

    @contextlib.asynccontextmanager
    async def streaming(self, body: Body, *, deadline_at: float) -> AsyncGenerator[AsyncIterator[Event]]:
        """Open a stream of the engine's answer to ``body``: its events, to be read with ``next_event``.

        The engine has answered (or raised EngineError) by the time this is
        entered. Leaving it, however that happens, closes the connection, which
        is what tells the engine to stop: a barge-in costs it nothing more.
        """
        async with contextlib.AsyncExitStack() as stack:
            try:
                with anyio.fail_after(max(deadline_at - anyio.current_time(), 0)):
                    request = self.client.stream("POST", "chat/completions", content=encode(body))
                    response = await stack.enter_async_context(request)
                    if response.status_code != HTTPStatus.OK:
                        await response.aread()
                        raise self._refused(response)
            except TimeoutError:
                raise self._timed_out() from None
            except httpx.TransportError:
                raise self._unreachable() from None
            yield _events(response)

    async def next_event(self, events: AsyncIterator[Event], *, deadline_at: float) -> Event | None:
        """Return the stream's next event, None at its end, or raise EngineError: the deadline holds for each."""
        try:
            with anyio.fail_after(max(deadline_at - anyio.current_time(), 0)):
                return await anext(events, None)
        except TimeoutError:
            raise self._timed_out() from None
        except httpx.TransportError:
            raise self._unreachable() from None
        except json.JSONDecodeError:
            raise self._garbled("it streamed an event that is not a JSON object") from None

    def _timed_out(self) -> EngineError:
        message = f"the {self.engine} engine did not finish in time"
        return EngineError(CallOutcome.TIMED_OUT, HTTPStatus.GATEWAY_TIMEOUT, "engine_timeout", message)

    def _garbled(self, what: str) -> EngineError:
        message = f"the {self.engine} engine's answer is garbled: {what}"
        return EngineError(CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_error", message)

    def _unreachable(self) -> EngineError:
        message = f"the {self.engine} engine is unreachable"
        return EngineError(CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_unreachable", message)

    def _refused(self, response: httpx.Response) -> EngineError:
        try:
            detail: object = response.json()
        except json.JSONDecodeError:
            detail = None
        message = f"the {self.engine} engine answered HTTP {response.status_code}"
        if HTTPStatus.BAD_REQUEST <= response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
            try:
                status = HTTPStatus(response.status_code)  # the request was at fault: the caller's to know
            except ValueError:  # a code of the engine's own
                status = HTTPStatus.BAD_REQUEST
            return EngineError(CallOutcome.FAILED, status, "engine_refused", message, detail)
        return EngineError(CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_error", message, detail)


async def _events(response: httpx.Response) -> AsyncIterator[Event]:
    """Read a stream's server-sent events, up to "[DONE]"; lines that carry no data are skipped."""
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line.removeprefix("data:").strip()
        if data == "[DONE]":
            return
        chunk = json.loads(data)
        if not isinstance(chunk, dict):
            raise json.JSONDecodeError("an event must be a JSON object", data, 0)
        yield Event(data=data, chunk=typing.cast("Body", chunk))
