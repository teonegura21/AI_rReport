"""The fake engine: an OpenAI-compatible server that answers from a script.

Alfred is tested against it, and developed against it until the box arrives
(docs/plan.md, §10.5): every workflow runs without a GPU. It answers what the
gateway asks of an engine, deterministically:

* ``POST /v1/chat/completions``, whole or streamed, with log-probabilities
  when they are asked for;
* ``POST /v1/embeddings``, a vector per text, from a hash of the text;
* ``GET /v1/models``, the one model it serves.

It puts on the faults real engines have: a refusal, a truncation, JSON that
does not parse, a server error, a stall. And it keeps every request exactly as
it arrived, headers and body (``received``): a test can say what reached an
engine, and the privacy tests can prove what never reached the hosted one.

Run on its own, as a stand-in for vLLM: ``uvicorn alfred.gateway.fake:app --port 8000``.
"""

from __future__ import annotations

import enum
import hashlib
import json
import math
import time
import typing
from dataclasses import dataclass, field
from http import HTTPStatus

import anyio
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

if typing.TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping

    from starlette.requests import Request
    from starlette.responses import Response

__all__ = ["FakeEngine", "Fault", "Received", "Reply", "Token", "app", "echo", "last_user_message", "words"]

REFUSAL = "I'm sorry, but I can't help with that."
STALL_SECONDS = 3600.0  # how long a stall lasts when the reply names no delay: past any timeout Alfred sets

type Body = dict[str, typing.Any]


class Fault(enum.StrEnum):
    """What can go wrong with an engine's answer."""

    REFUSAL = "refusal"  # a polite no, given as the answer
    TRUNCATION = "truncation"  # the answer cut in half: finish_reason "length"
    BROKEN_JSON = "broken_json"  # the answer, its last character gone: JSON no longer
    ERROR = "error"  # HTTP 500, as from an engine that crashed
    STALL = "stall"  # nothing for ``delay`` seconds (an hour if it names none), then the answer


@dataclass(frozen=True)
class Token:
    """A token of an answer and its log-probability, with the alternatives an engine weighed."""

    text: str
    logprob: float = 0.0
    alternatives: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class Reply:
    """What the fake answers one request with."""

    content: str = ""
    fault: Fault | None = None
    delay: float = 0.0  # seconds before answering
    pace: float = 0.0  # seconds between the tokens of a stream: time for a caller to hang up mid-answer
    tokens: tuple[Token, ...] | None = None  # the answer's tokens, when log-probabilities matter to a test


@dataclass(frozen=True)
class Received:
    """A request as it arrived: where, its headers (lowercase names), its body, and the bytes it came as."""

    path: str
    headers: dict[str, str]
    body: Body
    raw: bytes


type Script = Callable[[Body], Reply]


def last_user_message(body: Body) -> str:
    """Return the text of the last message from the user, or "" if there is none."""
    messages = typing.cast("list[Body]", body.get("messages") or [])
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else json.dumps(content)
    return ""


def echo(body: Body) -> Reply:
    """Answer with what was asked: the default script, so that a test sees its prompt arrive."""
    return Reply(content=f"echo: {last_user_message(body)}")


@dataclass
class FakeEngine:
    """An engine that answers from ``script``, and remembers what it was sent.

    ``aborted`` counts the streams whose caller hung up before their end: what
    a barge-in must cause, so that the engine stops spending on an answer
    nobody will hear.
    """

    script: Script = echo
    model: str = "fake"
    dims: int = 8
    received: list[Received] = field(default_factory=list[Received])
    aborted: int = 0
    app: Starlette = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.app = Starlette(
            routes=[
                Route("/v1/chat/completions", self._chat, methods=["POST"]),
                Route("/v1/embeddings", self._embeddings, methods=["POST"]),
                Route("/v1/models", self._models, methods=["GET"]),
            ]
        )

    @classmethod
    def scripted(cls, replies: Mapping[str, Reply], *, otherwise: Script = echo, model: str = "fake") -> FakeEngine:
        """Return an engine that answers each user message ``replies`` names as it says, and others by ``otherwise``."""

        def script(body: Body) -> Reply:
            asked = last_user_message(body)
            return replies[asked] if asked in replies else otherwise(body)

        return cls(script=script, model=model)

    def bodies(self, path: str = "/v1/chat/completions") -> list[Body]:
        """Return the bodies received at ``path``, in order."""
        return [request.body for request in self.received if request.path == path]

    async def _receive(self, request: Request) -> Body | Response:
        raw = await request.body()
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            return _error(HTTPStatus.BAD_REQUEST, "the body is not JSON")
        if not isinstance(body, dict):
            return _error(HTTPStatus.BAD_REQUEST, "the body is not a JSON object")
        body = typing.cast("Body", body)
        headers = {name.lower(): value for name, value in request.headers.items()}
        self.received.append(Received(path=request.url.path, headers=headers, body=body, raw=raw))
        return body

    async def _chat(self, request: Request) -> Response:
        body = await self._receive(request)
        if not isinstance(body, dict):
            return body
        if not isinstance(body.get("messages"), list):
            return _error(HTTPStatus.BAD_REQUEST, "messages must be a list")
        reply = self.script(body)
        delay = reply.delay or (STALL_SECONDS if reply.fault is Fault.STALL else 0.0)
        if delay:
            await anyio.sleep(delay)
        if reply.fault is Fault.ERROR:
            return _error(HTTPStatus.INTERNAL_SERVER_ERROR, "the fake engine failed, as it was told to")
        content, finish = _content(reply)
        tokens = reply.tokens or tuple(Token(text=word) for word in words(content))
        usage = {
            "prompt_tokens": sum(len(words(str(m.get("content", "")))) for m in body["messages"]),
            "completion_tokens": len(tokens),
        }
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        if body.get("stream"):
            events = self._stream(body, content, finish, usage, reply.pace)
            return StreamingResponse(events, media_type="text/event-stream")
        choice: Body = {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish}
        if body.get("logprobs"):
            choice["logprobs"] = {"content": [_logprob(token, body) for token in tokens]}
        return JSONResponse(self._completion("chat.completion", [choice], usage))

    async def _stream(self, body: Body, content: str, finish: str, usage: Body, pace: float) -> AsyncIterator[str]:
        finished = False
        try:
            first = {"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}
            yield _event(self._completion("chat.completion.chunk", [first]))
            for word in words(content):
                if pace:
                    await anyio.sleep(pace)
                delta = {"index": 0, "delta": {"content": word}, "finish_reason": None}
                yield _event(self._completion("chat.completion.chunk", [delta]))
            last: Body = {"index": 0, "delta": {}, "finish_reason": finish}
            yield _event(self._completion("chat.completion.chunk", [last]))
            options = typing.cast("Body", body.get("stream_options") or {})
            if options.get("include_usage"):
                yield _event(self._completion("chat.completion.chunk", [], usage))
            yield "data: [DONE]\n\n"
            finished = True
        finally:
            if not finished:  # cancelled, or closed: the caller hung up
                self.aborted += 1

    async def _embeddings(self, request: Request) -> Response:
        body = await self._receive(request)
        if not isinstance(body, dict):
            return body
        texts = body.get("input")
        texts = [texts] if isinstance(texts, str) else texts
        if not isinstance(texts, list) or not all(isinstance(text, str) for text in typing.cast("list[object]", texts)):
            return _error(HTTPStatus.BAD_REQUEST, "input must be a string or a list of strings")
        data = [
            {"object": "embedding", "index": index, "embedding": self._vector(text)}
            for index, text in enumerate(typing.cast("list[str]", texts))
        ]
        tokens = sum(len(words(text)) for text in typing.cast("list[str]", texts))
        usage = {"prompt_tokens": tokens, "total_tokens": tokens}
        return JSONResponse({"object": "list", "model": self.model, "data": data, "usage": usage})

    async def _models(self, _request: Request) -> Response:
        return JSONResponse({"object": "list", "data": [{"id": self.model, "object": "model", "owned_by": "fake"}]})

    def _vector(self, text: str) -> list[float]:
        """Return a unit vector that is a function of the text alone: the same text, the same vector."""
        raw = [byte / 127.5 - 1.0 for byte in hashlib.shake_256(text.encode()).digest(self.dims)]
        norm = math.sqrt(sum(value * value for value in raw)) or 1.0
        return [value / norm for value in raw]

    def _completion(self, kind: str, choices: list[Body], usage: Body | None = None) -> Body:
        completion: Body = {
            "id": f"fake-{len(self.received)}",
            "object": kind,
            "created": int(time.time()),
            "model": self.model,
            "choices": choices,
        }
        if usage is not None:
            completion["usage"] = usage
        return completion


def _content(reply: Reply) -> tuple[str, str]:
    """Return the answer's text and its finish reason, with the reply's fault put on."""
    match reply.fault:
        case Fault.REFUSAL:
            return REFUSAL, "stop"
        case Fault.TRUNCATION:
            return reply.content[: len(reply.content) // 2], "length"
        case Fault.BROKEN_JSON:
            return reply.content[:-1], "stop"
        case _:
            return reply.content, "stop"


def words(text: str) -> list[str]:
    """Split text into the fake's tokens: words, each with the space before it, so that they join back."""
    words = text.split(" ")
    return [words[0], *(f" {word}" for word in words[1:])] if text else []


def _logprob(token: Token, body: Body) -> Body:
    top = int(body.get("top_logprobs") or 0)
    alternatives = [{"token": text, "logprob": logprob} for text, logprob in token.alternatives[:top]]
    return {"token": token.text, "logprob": token.logprob, "top_logprobs": alternatives}


def _event(data: Body) -> str:
    return f"data: {json.dumps(data)}\n\n"


def _error(status: HTTPStatus, message: str) -> Response:
    kind = "server_error" if status >= HTTPStatus.INTERNAL_SERVER_ERROR else "invalid_request_error"
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status)


app = FakeEngine().app
