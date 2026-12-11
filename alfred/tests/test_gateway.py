"""The gateway's local path, end to end in-process: the fake engine behind it, a fresh database under it.

Each test says what a caller sees, what the engine was sent, and what the
gateway logged; the fake engine (alfred.gateway.fake) answers, puts on its
faults, and keeps every request it received.
"""

from __future__ import annotations

import json
import typing
import uuid

import httpx
import pytest
import sqlalchemy as sa

from alfred.gateway import app as gateway_app
from alfred.gateway.app import Gateway, create_app
from alfred.gateway.engines import USER_AGENT, Upstream
from alfred.gateway.fake import FakeEngine, Fault, Reply
from alfred.store import database, schema
from alfred.store.vocabulary import BudgetClass, CallOutcome, Engine

if typing.TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from alfred.core.settings import DatabaseSettings

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]

type Json = dict[str, typing.Any]

SCRIPT = {
    "fail": Reply(fault=Fault.ERROR),
    "stall": Reply(content="too late", fault=Fault.STALL),
    "truncate": Reply(content="one two three four", fault=Fault.TRUNCATION),
}
SHORT = dict.fromkeys(BudgetClass, 0.5)  # every deadline half a second: the stall outlasts it


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def engine() -> FakeEngine:
    return FakeEngine.scripted(SCRIPT, model="engine-name")


@pytest.fixture
async def gateway(server: DatabaseSettings, db: sa.Engine, engine: FakeEngine) -> AsyncIterator[Gateway]:
    local = Upstream(
        Engine.LOCAL, "http://engine/v1", "qwen-fake", weights="w1", transport=httpx.ASGITransport(engine.app)
    )
    store = database.async_engine(server, database=db.url.database)
    gateway = Gateway(database=store, local=local, run_tokens=1_000, deadlines=SHORT)
    yield gateway
    await gateway.aclose()


@pytest.fixture
async def client(gateway: Gateway) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(gateway))
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        yield client


def chat(text: str, **extra: object) -> Json:
    return {"model": "anything", "messages": [{"role": "user", "content": text}], **extra}


async def ask(
    client: httpx.AsyncClient, text: str, *, headers: dict[str, str] | None = None, **extra: object
) -> httpx.Response:
    return await client.post("/v1/chat/completions", json=chat(text, **extra), headers=headers or {})


def content(response: httpx.Response) -> str:
    return response.json()["choices"][0]["message"]["content"]


def streamed(response: httpx.Response) -> tuple[str, list[Json]]:
    """Return a streamed answer's text, and its chunks; check that it ended as streams end."""
    lines = [line.removeprefix("data: ") for line in response.text.split("\n\n") if line]
    assert lines[-1] == "[DONE]", lines[-1]
    chunks = [json.loads(line) for line in lines[:-1]]
    text = "".join(choice["delta"].get("content") or "" for chunk in chunks for choice in chunk.get("choices", []))
    return text, chunks


def logged(db: sa.Engine, response: httpx.Response) -> sa.Row[typing.Any]:
    """Return the model_call row the gateway's answer names."""
    call = uuid.UUID(response.headers[gateway_app.CALL])
    with db.connect() as connection:
        return connection.execute(sa.select(schema.model_call).where(schema.model_call.c.id == call)).one()


# ---- answering -------------------------------------------------------------------------------------


async def test_a_chat_is_answered_by_the_local_engine_and_logged(db: sa.Engine, client: httpx.AsyncClient) -> None:
    response = await ask(client, "hello there")
    assert response.status_code == httpx.codes.OK
    assert content(response) == "echo: hello there"
    assert response.headers[gateway_app.MEMO] == "off"
    call = logged(db, response)
    assert (call.engine, call.model, call.weights, call.task, call.budget) == (
        Engine.LOCAL, "qwen-fake", "w1", "chat", BudgetClass.NORMAL
    )  # fmt: skip
    assert (call.outcome, call.finish_reason, call.error, call.streamed, call.memo_hit) == (
        CallOutcome.ANSWERED, "stop", None, False, False
    )  # fmt: skip
    assert (call.prompt_tokens, call.completion_tokens) == (2, 3)  # the fake's tokens are words
    assert call.total_ms >= 0
    assert call.run_id is None


async def test_the_engine_gets_alfreds_body_and_none_of_alfreds_headers(
    engine: FakeEngine, client: httpx.AsyncClient
) -> None:
    headers = {"x-alfred-task": "extract.public", "x-alfred-budget": "deep", "x-alfred-run": "run-1"}
    await ask(client, "hello", headers=headers, temperature=0.0)
    [received] = engine.received
    assert received.body == {
        "model": "qwen-fake",  # the gateway's model, whatever the caller named
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0.0,
        "priority": 2,  # deep
    }
    assert received.headers["user-agent"] == USER_AGENT
    assert not [name for name in received.headers if name.startswith("x-alfred")]


@pytest.mark.parametrize(("budget", "priority"), list(gateway_app.PRIORITIES.items()))
async def test_a_voice_turn_goes_before_an_overnight_batch(
    engine: FakeEngine, client: httpx.AsyncClient, budget: BudgetClass, priority: int
) -> None:
    await ask(client, "hello", headers={"x-alfred-budget": budget.value})
    assert engine.bodies()[0]["priority"] == priority
    assert gateway_app.PRIORITIES[BudgetClass.REFLEX] < gateway_app.PRIORITIES[BudgetClass.MAX]


async def test_a_request_that_cannot_be_answered_is_refused_before_anything_is_spent(
    db: sa.Engine, engine: FakeEngine, client: httpx.AsyncClient
) -> None:
    for response in [
        await client.post("/v1/chat/completions", content=b"{not json"),
        await ask(client, "hi", headers={"x-alfred-budget": "huge"}),
        await ask(client, "hi", n=3),
    ]:
        assert response.status_code == httpx.codes.BAD_REQUEST
        assert response.json()["error"]["type"] == "invalid_request_error"
    assert engine.received == []
    with db.connect() as connection:
        assert connection.execute(sa.select(sa.func.count()).select_from(schema.model_call)).scalar() == 0


# ---- the memo -------------------------------------------------------------------------------------


async def test_a_runs_second_asking_is_answered_from_its_memo(
    db: sa.Engine, engine: FakeEngine, client: httpx.AsyncClient
) -> None:
    run = {"x-alfred-run": "run-1"}
    first = await ask(client, "hello", headers=run, seed=7)
    second = await client.post(
        "/v1/chat/completions",
        json={"seed": 7, "messages": [{"role": "user", "content": "hello"}], "model": "other"},  # keys reordered
        headers=run,
    )
    assert (first.headers[gateway_app.MEMO], second.headers[gateway_app.MEMO]) == ("miss", "hit")
    assert second.json() == first.json()
    assert len(engine.received) == 1
    replayed = logged(db, second)
    assert (replayed.memo_hit, replayed.outcome, replayed.prompt_tokens, replayed.completion_tokens) == (
        True, CallOutcome.ANSWERED, 0, 0
    )  # fmt: skip
    third = await ask(client, "hello", headers=run, seed=8)  # another seed: another call
    assert third.headers[gateway_app.MEMO] == "miss"
    other_run = await ask(client, "hello", headers={"x-alfred-run": "run-2"}, seed=7)
    assert other_run.headers[gateway_app.MEMO] == "miss"  # a memo is its run's alone
    assert len(engine.received) == 3


async def test_a_call_outside_any_run_is_never_memoised(engine: FakeEngine, client: httpx.AsyncClient) -> None:
    await ask(client, "hello")
    await ask(client, "hello")
    assert len(engine.received) == 2


async def test_streamed_or_whole_a_call_is_the_same_call(engine: FakeEngine, client: httpx.AsyncClient) -> None:
    run = {"x-alfred-run": "run-1"}
    first = await ask(client, "a b c", headers=run, stream=True)
    text, _ = streamed(first)
    whole = await ask(client, "a b c", headers=run)
    assert whole.headers[gateway_app.MEMO] == "hit"
    assert content(whole) == text == "echo: a b c"
    again = await ask(client, "a b c", headers=run, stream=True, stream_options={"include_usage": True})
    assert again.headers[gateway_app.MEMO] == "hit"
    replayed, chunks = streamed(again)
    assert replayed == text
    assert chunks[-1]["usage"]["completion_tokens"] == 4
    assert len(engine.received) == 1


async def test_a_truncated_answer_is_remembered_as_it_came(client: httpx.AsyncClient) -> None:
    run = {"x-alfred-run": "run-1"}
    first = await ask(client, "truncate", headers=run)
    second = await ask(client, "truncate", headers=run)
    assert first.json()["choices"][0]["finish_reason"] == "length"
    assert second.headers[gateway_app.MEMO] == "hit"
    assert second.json() == first.json()  # a resumed step sees what the first saw, and repairs the same way


@pytest.mark.parametrize("stream", [False, True])
async def test_a_failed_call_is_not_remembered(engine: FakeEngine, client: httpx.AsyncClient, *, stream: bool) -> None:
    run = {"x-alfred-run": "run-1"}
    await ask(client, "fail", headers=run, stream=stream)
    second = await ask(client, "fail", headers=run)
    assert second.headers[gateway_app.MEMO] == "miss"  # a resumed step asks again
    assert len(engine.received) == 2


# ---- the run's ceiling --------------------------------------------------------------------------------


async def test_a_run_that_spent_its_tokens_is_refused(
    db: sa.Engine, engine: FakeEngine, gateway: Gateway, client: httpx.AsyncClient
) -> None:
    gateway.run_tokens = 11
    run = {"x-alfred-run": "run-1"}
    first = await ask(client, "one two three four five", headers=run)  # 5 in, 6 out: 11 tokens, the whole budget
    assert first.status_code == httpx.codes.OK  # measured when it ends: the call that reaches the line finishes
    second = await ask(client, "six", headers=run)
    assert second.status_code == httpx.codes.TOO_MANY_REQUESTS
    assert second.json()["error"]["type"] == "budget_exhausted"
    refused = logged(db, second)
    assert (refused.outcome, refused.error) == (CallOutcome.REFUSED, "the run's token budget is spent: 11 of 11")
    assert len(engine.received) == 1
    elsewhere = await ask(client, "six", headers={"x-alfred-run": "run-2"})
    assert elsewhere.status_code == httpx.codes.OK  # the ceiling is each run's own


# ---- streaming ------------------------------------------------------------------------------------------


async def test_a_stream_is_passed_on_and_logged_whole(
    db: sa.Engine, engine: FakeEngine, client: httpx.AsyncClient
) -> None:
    response = await ask(client, "a b c", stream=True)
    assert response.headers["content-type"].startswith("text/event-stream")
    text, chunks = streamed(response)
    assert text == "echo: a b c"
    assert not any("usage" in chunk for chunk in chunks)  # the gateway asked for it, for its log: not shown
    assert engine.bodies()[0]["stream_options"] == {"include_usage": True}
    call = logged(db, response)
    assert (call.streamed, call.outcome, call.finish_reason) == (True, CallOutcome.ANSWERED, "stop")
    assert (call.prompt_tokens, call.completion_tokens) == (3, 4)
    assert call.first_token_ms is not None


async def test_a_stream_shows_its_usage_when_asked(client: httpx.AsyncClient) -> None:
    _, chunks = streamed(await ask(client, "a b c", stream=True, stream_options={"include_usage": True}))
    assert chunks[-1]["choices"] == []
    assert chunks[-1]["usage"]["completion_tokens"] == 4


# ---- faults ------------------------------------------------------------------------------------------------


async def test_an_engine_error_is_a_502_with_the_engines_words_for_the_caller_alone(
    db: sa.Engine, client: httpx.AsyncClient
) -> None:
    response = await ask(client, "fail")
    assert response.status_code == httpx.codes.BAD_GATEWAY
    failure = response.json()["error"]
    assert (failure["type"], failure["message"]) == ("engine_error", "the local engine answered HTTP 500")
    assert failure["engine"]["error"]["type"] == "server_error"  # the engine's own body, passed back
    call = logged(db, response)
    assert (call.outcome, call.error) == (CallOutcome.FAILED, "the local engine answered HTTP 500")


async def test_a_stalled_engine_times_out_at_its_deadline(db: sa.Engine, client: httpx.AsyncClient) -> None:
    response = await ask(client, "stall")
    assert response.status_code == httpx.codes.GATEWAY_TIMEOUT
    assert response.json()["error"]["type"] == "engine_timeout"
    call = logged(db, response)
    assert call.outcome == CallOutcome.TIMED_OUT
    assert 500 <= call.total_ms < 5_000


async def test_a_stream_that_fails_ends_with_an_error_event(db: sa.Engine, client: httpx.AsyncClient) -> None:
    for text, kind, outcome in [
        ("fail", "engine_error", CallOutcome.FAILED),
        ("stall", "engine_timeout", CallOutcome.TIMED_OUT),
    ]:
        response = await ask(client, text, stream=True)
        assert response.status_code == httpx.codes.OK  # the status went out with the first byte
        last = json.loads(response.text.strip().split("\n\n")[-1].removeprefix("data: "))
        assert last["error"]["type"] == kind
        assert logged(db, response).outcome == outcome


# ---- the other routes -------------------------------------------------------------------------------------


async def test_it_serves_its_model_and_says_when_it_is_well(client: httpx.AsyncClient) -> None:
    models = (await client.get("/v1/models")).json()
    assert [model["id"] for model in models["data"]] == ["qwen-fake"]
    health = await client.get("/health")
    assert (health.status_code, health.json()) == (httpx.codes.OK, {"status": "ok"})
