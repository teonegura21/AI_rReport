"""The fake engine: answers from a script, puts on faults, and remembers every request.

The gateway's tests stand on it, so it is tested as a component: it must speak
enough of the OpenAI wire format that the gateway cannot tell it from vLLM, and
each fault must look exactly as a real engine's would.
"""

from __future__ import annotations

import json
import math
import typing

import anyio
import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from alfred.gateway import fake
from alfred.gateway.fake import FakeEngine, Fault, Reply, Token

if typing.TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.anyio

type Json = dict[str, typing.Any]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def engine() -> FakeEngine:
    script = {
        "refuse": Reply(content="a fine answer", fault=Fault.REFUSAL),
        "truncate": Reply(content="one two three four", fault=Fault.TRUNCATION),
        "break": Reply(content='{"verdict": "supported"}', fault=Fault.BROKEN_JSON),
        "fail": Reply(content="never seen", fault=Fault.ERROR),
        "stall": Reply(content="too late", fault=Fault.STALL),
        "slow": Reply(content="late but here", delay=0.05),
        "weigh": Reply(
            content="yes",
            tokens=(Token(text="yes", logprob=-0.1, alternatives=(("yes", -0.1), ("no", -2.4), ("unsure", -3.0))),),
        ),
    }
    return FakeEngine.scripted(script, model="qwen-fake")


@pytest.fixture
async def client(engine: FakeEngine) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=engine.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://engine") as client:
        yield client


def chat(text: str, **extra: object) -> Json:
    return {"model": "qwen-fake", "messages": [{"role": "user", "content": text}], **extra}


async def answer(client: httpx.AsyncClient, text: str, **extra: object) -> Json:
    response = await client.post("/v1/chat/completions", json=chat(text, **extra))
    assert response.status_code == httpx.codes.OK, response.text
    return typing.cast("Json", response.json())


def events(response: httpx.Response) -> list[str]:
    """Return the data of each server-sent event, in order."""
    return [line.removeprefix("data: ") for line in response.text.split("\n\n") if line]


# What an answer looks like.


async def test_by_default_it_echoes_the_last_user_message(client: httpx.AsyncClient) -> None:
    body = chat("ignored")
    body["messages"] = [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "what did I say?"},
    ]
    completion = (await client.post("/v1/chat/completions", json=body)).json()
    assert completion["object"] == "chat.completion"
    assert completion["model"] == "qwen-fake"
    [choice] = completion["choices"]
    assert choice == {
        "index": 0,
        "message": {"role": "assistant", "content": "echo: what did I say?"},
        "finish_reason": "stop",
    }


async def test_usage_counts_the_fakes_tokens(client: httpx.AsyncClient) -> None:
    completion = await answer(client, "three short words")
    # The fake's tokens are words: "echo: three short words" is four of them.
    assert completion["usage"] == {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}


async def test_a_scripted_message_gets_its_scripted_answer(client: httpx.AsyncClient) -> None:
    completion = await answer(client, "slow")
    assert completion["choices"][0]["message"]["content"] == "late but here"


async def test_a_script_can_be_any_function_of_the_request() -> None:
    def by_seed(body: Json) -> Reply:
        return Reply(content=f"seed {body.get('seed')}")

    engine = FakeEngine(script=by_seed)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=engine.app), base_url="http://engine") as client:
        completion = await answer(client, "anything", seed=7)
    assert completion["choices"][0]["message"]["content"] == "seed 7"


# The faults, each as a real engine shows it.


async def test_a_refusal_is_a_polite_answer_not_an_error(client: httpx.AsyncClient) -> None:
    [choice] = (await answer(client, "refuse"))["choices"]
    assert choice["message"]["content"] == fake.REFUSAL
    assert choice["finish_reason"] == "stop"


async def test_a_truncation_stops_halfway_with_finish_reason_length(client: httpx.AsyncClient) -> None:
    [choice] = (await answer(client, "truncate"))["choices"]
    assert choice["message"]["content"] == "one two t"  # 9 of its 18 characters
    assert choice["finish_reason"] == "length"


async def test_broken_json_no_longer_parses(client: httpx.AsyncClient) -> None:
    [choice] = (await answer(client, "break"))["choices"]
    with pytest.raises(json.JSONDecodeError):
        json.loads(choice["message"]["content"])
    assert choice["finish_reason"] == "stop"  # nothing tells the caller: it must check


async def test_an_error_is_an_http_500_in_openais_shape(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json=chat("fail"))
    assert response.status_code == httpx.codes.INTERNAL_SERVER_ERROR
    assert response.json()["error"]["type"] == "server_error"


async def test_a_stall_outlasts_any_deadline(client: httpx.AsyncClient) -> None:
    with anyio.move_on_after(0.2) as deadline:
        await client.post("/v1/chat/completions", json=chat("stall"))
    assert deadline.cancelled_caught


async def test_a_delay_slows_the_answer_without_changing_it(client: httpx.AsyncClient) -> None:
    started = anyio.current_time()
    completion = await answer(client, "slow")
    assert anyio.current_time() - started >= 0.05
    assert completion["choices"][0]["finish_reason"] == "stop"


# Streaming.


async def test_a_stream_is_the_same_answer_in_pieces(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json=chat("a b c", stream=True))
    assert response.headers["content-type"].startswith("text/event-stream")
    *chunks, done = events(response)
    assert done == "[DONE]"
    parsed = [json.loads(chunk) for chunk in chunks]
    assert all(chunk["object"] == "chat.completion.chunk" for chunk in parsed)
    assert parsed[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in parsed)
    assert text == "echo: a b c"
    assert [chunk["choices"][0]["finish_reason"] for chunk in parsed][-1] == "stop"
    assert "usage" not in parsed[-1]  # only when asked for


async def test_a_stream_ends_with_usage_when_asked(client: httpx.AsyncClient) -> None:
    body = chat("a b c", stream=True, stream_options={"include_usage": True})
    *chunks, _ = events(await client.post("/v1/chat/completions", json=body))
    last = json.loads(chunks[-1])
    assert last["choices"] == []
    assert last["usage"]["completion_tokens"] == 4


async def test_a_truncated_stream_says_so_in_its_last_chunk(client: httpx.AsyncClient) -> None:
    *chunks, _ = events(await client.post("/v1/chat/completions", json=chat("truncate", stream=True)))
    assert json.loads(chunks[-1])["choices"][0]["finish_reason"] == "length"


# Log-probabilities.


async def test_logprobs_come_only_when_asked(client: httpx.AsyncClient) -> None:
    assert "logprobs" not in (await answer(client, "weigh"))["choices"][0]


async def test_scripted_logprobs_with_as_many_alternatives_as_asked(client: httpx.AsyncClient) -> None:
    [choice] = (await answer(client, "weigh", logprobs=True, top_logprobs=2))["choices"]
    assert choice["logprobs"] == {
        "content": [
            {
                "token": "yes",
                "logprob": -0.1,
                "top_logprobs": [{"token": "yes", "logprob": -0.1}, {"token": "no", "logprob": -2.4}],
            }
        ]
    }


async def test_unscripted_logprobs_are_certain(client: httpx.AsyncClient) -> None:
    [choice] = (await answer(client, "x", logprobs=True))["choices"]
    tokens = choice["logprobs"]["content"]
    assert "".join(token["token"] for token in tokens) == "echo: x"
    assert all(token["logprob"] == 0.0 and token["top_logprobs"] == [] for token in tokens)


# Embeddings and models.


async def test_embeddings_are_unit_vectors_of_the_text_alone(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "e", "input": ["alpha", "beta", "alpha"]})
    data = response.json()["data"]
    vectors = [item["embedding"] for item in data]
    assert [item["index"] for item in data] == [0, 1, 2]
    assert vectors[0] == vectors[2]
    assert vectors[0] != vectors[1]
    assert all(len(vector) == FakeEngine().dims for vector in vectors)
    assert all(math.isclose(math.fsum(value * value for value in vector), 1.0) for vector in vectors)


async def test_one_string_is_one_embedding(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "e", "input": "alpha"})
    assert len(response.json()["data"]) == 1


async def test_embeddings_refuse_anything_but_strings(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "e", "input": [1, 2]})
    assert response.status_code == httpx.codes.BAD_REQUEST


async def test_it_serves_one_model(client: httpx.AsyncClient) -> None:
    models = (await client.get("/v1/models")).json()
    assert [model["id"] for model in models["data"]] == ["qwen-fake"]


# Bad requests.


@pytest.mark.parametrize(
    ("content", "reason"),
    [(b"{not json", "not JSON"), (b"[1, 2]", "not a JSON object"), (b'{"model": "m"}', "messages must be a list")],
)
async def test_a_bad_request_is_a_400(client: httpx.AsyncClient, content: bytes, reason: str) -> None:
    response = await client.post("/v1/chat/completions", content=content)
    assert response.status_code == httpx.codes.BAD_REQUEST
    assert reason in response.json()["error"]["message"]
    assert response.json()["error"]["type"] == "invalid_request_error"


# What it remembers.


async def test_it_remembers_every_request_exactly(engine: FakeEngine, client: httpx.AsyncClient) -> None:
    await answer(client, "one")
    await client.post("/v1/embeddings", json={"model": "e", "input": "two"}, headers={"X-Alfred-Task": "embed"})
    await client.post("/v1/chat/completions", json=chat("fail"))  # failed answers are still received
    assert [request.path for request in engine.received] == [
        "/v1/chat/completions",
        "/v1/embeddings",
        "/v1/chat/completions",
    ]
    assert engine.bodies() == [chat("one"), chat("fail")]
    assert engine.received[1].headers["x-alfred-task"] == "embed"  # names are lowercase


# Properties.


@given(st.text(alphabet=st.characters(codec="utf-8"), max_size=80))
def test_the_fakes_tokens_join_back_into_the_text(text: str) -> None:
    assert "".join(fake.words(text)) == text


@given(st.lists(st.text(max_size=30), max_size=4))
def test_the_last_user_message_is_found_wherever_it_is(texts: list[str]) -> None:
    messages: list[Json] = []
    for text in texts:
        messages += [{"role": "user", "content": text}, {"role": "assistant", "content": "ok"}]
    assert fake.last_user_message({"messages": messages}) == (texts[-1] if texts else "")
