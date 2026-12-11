"""The gateway's parts, without a database: requests read, memo keys, streams, and the engine client's errors."""

from __future__ import annotations

import json
import typing
from http import HTTPStatus

import anyio
import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred.gateway import protocol
from alfred.gateway.engines import USER_AGENT, EngineError, Upstream
from alfred.gateway.memo import memo_key
from alfred.gateway.protocol import BadRequestError, read_ask
from alfred.gateway.streams import Assembler, is_usage_only, replay
from alfred.store.vocabulary import BudgetClass, CallOutcome, Engine

if typing.TYPE_CHECKING:
    from collections.abc import Callable

type Json = dict[str, typing.Any]

MESSAGES = [{"role": "user", "content": "hello"}]


def engine(transport: httpx.AsyncBaseTransport | None = None, *, weights: str = "w1", model: str = "m") -> Upstream:
    return Upstream(Engine.LOCAL, "http://engine/v1", model, weights=weights, transport=transport)


# ---- reading a request -----------------------------------------------------------------------------


def test_a_request_without_alfreds_headers_is_a_normal_chat() -> None:
    ask = read_ask({}, {"messages": MESSAGES})
    assert (ask.task, ask.budget, ask.run_id, ask.stream, ask.usage_asked) == (
        "chat",
        BudgetClass.NORMAL,
        None,
        False,
        False,
    )


def test_alfreds_headers_are_read() -> None:
    headers = {protocol.TASK: "extract.public", protocol.BUDGET: "max", protocol.RUN: "run-7"}
    body = {"messages": MESSAGES, "stream": True, "stream_options": {"include_usage": True}}
    ask = read_ask(headers, body)
    assert (ask.task, ask.budget, ask.run_id, ask.stream, ask.usage_asked) == (
        "extract.public",
        BudgetClass.MAX,
        "run-7",
        True,
        True,
    )


@pytest.mark.parametrize(
    ("headers", "body", "reason"),
    [
        ({protocol.TASK: "Chat!"}, {"messages": MESSAGES}, "task kind"),
        ({protocol.BUDGET: "huge"}, {"messages": MESSAGES}, "reflex, normal, deep, max"),
        ({protocol.RUN: "a run"}, {"messages": MESSAGES}, "without spaces"),
        ({protocol.RUN: "r" * 201}, {"messages": MESSAGES}, "1 to 200"),
        ({}, [], "JSON object"),
        ({}, {"messages": []}, "at least one message"),
        ({}, {"messages": ["hello"]}, "with a role"),
        ({}, {"messages": MESSAGES, "n": 2}, "k seeds"),
        ({}, {"messages": MESSAGES, "stream": "yes"}, "true or false"),
    ],
)
def test_a_request_that_cannot_be_answered_is_refused_saying_why(
    headers: dict[str, str], body: object, reason: str
) -> None:
    with pytest.raises(BadRequestError, match=reason):
        read_ask(headers, body)


def test_a_body_is_always_sent_as_the_same_bytes() -> None:
    assert protocol.encode({"b": "é", "a": [1, 2]}) == '{"b":"é","a":[1,2]}'.encode()
    with pytest.raises(ValueError, match="JSON compliant"):
        protocol.encode({"x": float("nan")})


# ---- the memo key -------------------------------------------------------------------------------


def test_the_same_request_has_the_same_key_however_its_keys_are_ordered() -> None:
    one = {"model": "m", "messages": MESSAGES, "temperature": 0.0, "seed": 1}
    other = {"seed": 1, "temperature": 0.0, "messages": MESSAGES, "model": "m"}
    assert memo_key(engine(), one) == memo_key(engine(), other)


def test_streaming_and_scheduling_do_not_change_the_answer_so_not_the_key() -> None:
    plain = {"model": "m", "messages": MESSAGES}
    streamed = {**plain, "stream": True, "stream_options": {"include_usage": True}, "priority": 3}
    assert memo_key(engine(), plain) == memo_key(engine(), streamed)


CHANGES: list[Callable[[Json], Json]] = [
    lambda body: {**body, "seed": 2},
    lambda body: {**body, "temperature": 0.7},
    lambda body: {**body, "messages": [{"role": "user", "content": "hello!"}]},
    lambda body: {**body, "tools": [{"type": "function", "function": {"name": "f"}}]},
]


@pytest.mark.parametrize("change", CHANGES)
def test_anything_that_may_change_the_answer_changes_the_key(change: Callable[[Json], Json]) -> None:
    body = {"model": "m", "messages": MESSAGES, "seed": 1}
    assert memo_key(engine(), body) != memo_key(engine(), change(body))


def test_other_weights_or_another_model_are_another_call() -> None:
    body = {"model": "m", "messages": MESSAGES}
    assert memo_key(engine(), body) != memo_key(engine(weights="w2"), body)
    assert memo_key(engine(), body) != memo_key(engine(model="m2"), body)
    assert len(memo_key(engine(), body)) == 64


# ---- streams and whole answers ----------------------------------------------------------------------


def events(lines: typing.Iterable[str]) -> list[Json]:
    """Parse server-sent events into their chunks, up to [DONE]."""
    chunks: list[Json] = []
    for line in lines:
        data = line.removeprefix("data: ").strip()
        if data == "[DONE]":
            break
        chunks.append(json.loads(data))
    return chunks


def test_a_stream_assembles_into_the_answer_it_streamed() -> None:
    assembler = Assembler()
    chunks: list[Json] = [
        {
            "id": "c1",
            "created": 5,
            "model": "m",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}],
        },
        {"id": "c1", "choices": [{"index": 0, "delta": {"reasoning_content": "Think"}}]},
        {"id": "c1", "choices": [{"index": 0, "delta": {"content": "Hel"}}]},
        {"id": "c1", "choices": [{"index": 0, "delta": {"content": "lo", "reasoning_content": "ing."}}]},
        {"id": "c1", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {"id": "c1", "choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}},
    ]
    for chunk in chunks:
        assembler.add(chunk)
    assert assembler.completion() == {
        "id": "c1",
        "created": 5,
        "model": "m",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hello", "reasoning_content": "Thinking."},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }
    assert is_usage_only(chunks[-1])
    assert not is_usage_only(chunks[-2])


def test_tool_calls_assemble_from_their_pieces() -> None:
    assembler = Assembler()
    pieces = [
        [{"index": 0, "id": "call_a", "type": "function", "function": {"name": "search", "arguments": '{"q": '}}],
        [{"index": 1, "id": "call_b", "type": "function", "function": {"name": "fetch", "arguments": ""}}],
        [{"index": 0, "function": {"arguments": '"creatine"}'}}],
        [{"index": 1, "function": {"arguments": '{"url": "x"}'}}],
    ]
    for piece in pieces:
        assembler.add({"choices": [{"index": 0, "delta": {"tool_calls": piece}}]})
    assembler.add({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
    [choice] = assembler.completion()["choices"]
    assert choice["message"]["tool_calls"] == [
        {"id": "call_a", "type": "function", "function": {"name": "search", "arguments": '{"q": "creatine"}'}},
        {"id": "call_b", "type": "function", "function": {"name": "fetch", "arguments": '{"url": "x"}'}},
    ]
    assert choice["message"]["content"] is None
    assert choice["finish_reason"] == "tool_calls"


TOOL_CALLS: st.SearchStrategy[list[Json]] = st.lists(
    st.fixed_dictionaries(
        {
            "id": st.text(alphabet="abc123", min_size=1, max_size=8),
            "type": st.just("function"),
            "function": st.fixed_dictionaries(
                {"name": st.text(min_size=1, max_size=10), "arguments": st.text(max_size=30)}
            ),
        }
    ),
    max_size=3,
)


@given(
    content=st.none() | st.text(max_size=200),
    tool_calls=TOOL_CALLS,
    finish=st.sampled_from(["stop", "length", "tool_calls"]),
    usage_asked=st.booleans(),
)
def test_a_replayed_answer_assembles_back_into_itself(
    *, content: str | None, tool_calls: list[Json], finish: str, usage_asked: bool
) -> None:
    message: Json = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    usage = {"prompt_tokens": 4, "completion_tokens": 9, "total_tokens": 13}
    completion = {
        "id": "c9",
        "created": 7,
        "model": "m",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": usage,
    }
    chunks = events(replay(completion, usage_asked=usage_asked))
    assembler = Assembler()
    for chunk in chunks:
        assembler.add(chunk)
    again = assembler.completion()
    if not usage_asked:
        again["usage"] = usage  # not replayed: not asked for
    assert again == completion
    assert any(is_usage_only(chunk) for chunk in chunks) == usage_asked


# ---- the engine client ---------------------------------------------------------------------------------


def answering(status: int, body: object, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handle)


@pytest.mark.anyio
async def test_the_client_says_alfred_and_nothing_more() -> None:
    seen: list[httpx.Request] = []
    upstream = engine(answering(200, {"choices": []}, seen))
    await upstream.complete({"model": "m", "messages": MESSAGES}, deadline=5)
    [request] = seen
    assert request.url == "http://engine/v1/chat/completions"
    assert request.headers["user-agent"] == USER_AGENT
    assert "authorization" not in request.headers
    await upstream.aclose()


@pytest.mark.anyio
async def test_the_client_takes_no_proxy_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # On its own transport: httpx reads the environment's proxies only when it makes the transport itself.
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:9")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:9")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:9")
    upstream = engine()
    # The routes httpx would send through a proxy: none.
    assert not upstream.client._mounts  # noqa: SLF001  # pyright: ignore[reportPrivateUsage]
    await upstream.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "body", "outcome", "answered", "kind"),
    [
        (500, {"error": "boom"}, CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_error"),
        (503, None, CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_error"),
        (422, {"error": "too long"}, CallOutcome.FAILED, HTTPStatus.UNPROCESSABLE_ENTITY, "engine_refused"),
        (499, None, CallOutcome.FAILED, HTTPStatus.BAD_REQUEST, "engine_refused"),
        (200, [1, 2], CallOutcome.FAILED, HTTPStatus.BAD_GATEWAY, "engine_error"),
    ],
)
async def test_an_engine_that_does_not_answer_is_an_engine_error(
    status: int, body: object, outcome: CallOutcome, answered: HTTPStatus, kind: str
) -> None:
    upstream = engine(answering(status, body))
    with pytest.raises(EngineError) as caught:
        await upstream.complete({"model": "m", "messages": MESSAGES}, deadline=5)
    assert (caught.value.outcome, caught.value.status, caught.value.kind) == (outcome, answered, kind)
    assert "engine" in caught.value.message
    await upstream.aclose()


@pytest.mark.anyio
async def test_an_unreachable_engine_is_said_so() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    upstream = engine(httpx.MockTransport(refuse))
    with pytest.raises(EngineError, match="unreachable") as caught:
        await upstream.complete({"model": "m", "messages": MESSAGES}, deadline=5)
    assert caught.value.kind == "engine_unreachable"
    await upstream.aclose()


@pytest.mark.anyio
async def test_a_stream_that_is_not_json_is_garbled() -> None:
    def garble(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"data: {not json\n\ndata: [DONE]\n\n")

    upstream = engine(httpx.MockTransport(garble))
    deadline_at = anyio.current_time() + 5
    async with upstream.streaming({"model": "m", "messages": MESSAGES}, deadline_at=deadline_at) as stream:
        with pytest.raises(EngineError, match="garbled"):
            await upstream.next_event(stream, deadline_at=deadline_at)
    await upstream.aclose()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
