"""The gateway on real sockets: what an in-process test cannot show.

httpx's ASGI transport buffers a whole response before handing it over, so
no in-process test can hang up mid-stream. Here the fake engine and the
gateway are served by uvicorn on 127.0.0.1, each on a port of its own, and a
caller hangs up halfway through an answer, as a barge-in does: the engine's
stream must be cut off too, and the call logged as cancelled.
"""

from __future__ import annotations

import contextlib
import threading
import time
import typing
import uuid

import httpx
import pytest
import sqlalchemy as sa
import uvicorn

from alfred.gateway import app as gateway_app
from alfred.gateway.app import Gateway, create_app
from alfred.gateway.engines import Upstream
from alfred.gateway.fake import FakeEngine, Reply
from alfred.store import database, schema
from alfred.store.vocabulary import CallOutcome, Engine

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from starlette.types import ASGIApp

    from alfred.core.settings import DatabaseSettings

pytestmark = pytest.mark.postgres

LONG = " ".join(f"word{i}" for i in range(200))  # at 50 ms a token, ten seconds of answer


@contextlib.contextmanager
def served(app: ASGIApp) -> Generator[str]:
    """Serve ``app`` on a free port of 127.0.0.1, on a thread, and return its address until the block ends."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started, "the server never started")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def wait_for(condition: Callable[[], object], failure: str, *, seconds: float = 10.0) -> float:
    """Wait until ``condition`` holds; return how long that took."""
    started = time.monotonic()
    while not condition():
        if time.monotonic() - started > seconds:
            pytest.fail(failure)
        time.sleep(0.01)
    return time.monotonic() - started


def test_a_caller_who_hangs_up_mid_stream_stops_the_engine(server: DatabaseSettings, db: sa.Engine) -> None:
    engine = FakeEngine.scripted({"talk": Reply(content=LONG, pace=0.05)})
    with served(engine.app) as engine_url:
        local = Upstream(Engine.LOCAL, f"{engine_url}/v1", "qwen-fake")
        gateway = Gateway(
            database=database.async_engine(server, database=db.url.database), local=local, run_tokens=10**6
        )
        with served(create_app(gateway)) as gateway_url, httpx.Client(base_url=gateway_url, trust_env=False) as client:
            body = {"model": "m", "stream": True, "messages": [{"role": "user", "content": "talk"}]}
            with client.stream(
                "POST", "/v1/chat/completions", json=body, headers={"x-alfred-budget": "reflex"}
            ) as response:
                call = uuid.UUID(response.headers[gateway_app.CALL])
                heard = 0
                for line in response.iter_lines():
                    heard += line.startswith("data: ")
                    if heard == 5:
                        break
            # Leaving the block closed the connection: the barge-in.
            took = wait_for(lambda: engine.aborted == 1, "the engine was never told to stop")
            assert took < 1.0, f"the engine heard of the barge-in after {took:.2f} s"

            def logged() -> sa.Row[typing.Any] | None:
                with db.connect() as connection:
                    query = sa.select(schema.model_call).where(schema.model_call.c.id == call)
                    return connection.execute(query).one_or_none()

            wait_for(logged, "the cancelled call was never logged")
            row = logged()
            assert row is not None
            assert (row.outcome, row.error, row.streamed) == (CallOutcome.CANCELLED, "the caller hung up", True)
            assert row.first_token_ms is not None
