"""What a request to the gateway says: the OpenAI body, and Alfred's headers about it.

The gateway speaks OpenAI's chat-completions protocol, so that any client
works through it unchanged (PydanticAI, DSPy, Pipecat, an external agent).
What Alfred adds rides in headers, which a client sets once:

  X-Alfred-Task    the kind of task ("chat", "extract.public"): what routing,
                   logs and the hosted allowlist go by. Default "chat".
  X-Alfred-Budget  reflex, normal, deep or max (docs/plan.md, §6.3): the
                   engine's priority and the call's deadline. Default normal.
  X-Alfred-Run     the workflow run the call belongs to: its memo, and its
                   token ceiling. None for a call outside any run.

None of them is sent on to an engine. Every error is answered in OpenAI's
shape, {"error": {"message", "type"}}, with the gateway's own words.
"""

from __future__ import annotations

import json
import re
import typing
from dataclasses import dataclass

from starlette.responses import JSONResponse

from alfred.store.vocabulary import BudgetClass

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from http import HTTPStatus

__all__ = [
    "BUDGET",
    "RUN",
    "TASK",
    "Ask",
    "BadRequestError",
    "Body",
    "encode",
    "error",
    "read_ask",
]

type Body = dict[str, typing.Any]

TASK = "x-alfred-task"
BUDGET = "x-alfred-budget"
RUN = "x-alfred-run"

_TASK = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")  # as m0002's model_call.task
_RUN = re.compile(r"[\x21-\x7e]{1,200}")  # printable ASCII, no spaces: a DBOS workflow id, a UUID


class BadRequestError(Exception):
    """The request cannot be answered as it is: the caller's to fix."""


@dataclass(frozen=True)
class Ask:
    """A request to the gateway, read and checked."""

    task: str
    budget: BudgetClass
    run_id: str | None
    body: Body  # the caller's body, as it came
    stream: bool
    usage_asked: bool  # whether the caller asked for a stream's usage chunk


def read_ask(headers: Mapping[str, str], body: object) -> Ask:
    """Read a chat-completions request; raise BadRequestError, saying why, if it cannot be answered."""
    task = headers.get(TASK, "chat")
    if not _TASK.fullmatch(task):
        raise BadRequestError(f"{TASK} must be a task kind such as 'chat' or 'extract.public': got {task!r}")
    try:
        budget = BudgetClass(headers.get(BUDGET, BudgetClass.NORMAL))
    except ValueError:
        names = ", ".join(budget.value for budget in BudgetClass)
        raise BadRequestError(f"{BUDGET} must be one of {names}") from None
    run_id = headers.get(RUN)
    if run_id is not None and not _RUN.fullmatch(run_id):
        raise BadRequestError(f"{RUN} must be 1 to 200 printable characters without spaces")
    if not isinstance(body, dict):
        raise BadRequestError("the body must be a JSON object")
    body = typing.cast("Body", body)
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BadRequestError("messages must be a list of at least one message")
    if not all(isinstance(message, dict) and "role" in message for message in typing.cast("list[object]", messages)):
        raise BadRequestError("each message must be an object with a role")
    if body.get("n", 1) != 1:
        raise BadRequestError("n must be 1: ask k times, with k seeds, for k samples (each is memoised alone)")
    stream = body.get("stream", False)
    if not isinstance(stream, bool):
        raise BadRequestError("stream must be true or false")
    options: object = body.get("stream_options") or {}
    usage_asked = isinstance(options, dict) and bool(typing.cast("Body", options).get("include_usage"))
    return Ask(task=task, budget=budget, run_id=run_id, body=body, stream=stream, usage_asked=usage_asked)


def encode(body: Body) -> bytes:
    """Return the bytes a body is sent as: compact UTF-8 JSON, the same bytes for the same body, every time."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def error(status: HTTPStatus, kind: str, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """Return an error in OpenAI's shape."""
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status, headers=headers)
