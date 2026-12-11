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
  X-Alfred-Render  a template, name@version, for the gateway to render
                   (alfred.gateway.render): the only kind of request that may
                   leave the box. Its body names a context pack, and carries
                   numbers alone; never messages, never text of any kind.

None of them is sent on to an engine. Every error is answered in OpenAI's
shape, {"error": {"message", "type"}}, with the gateway's own words.
"""

from __future__ import annotations

import json
import math
import re
import typing
import uuid
from dataclasses import dataclass

from starlette.responses import JSONResponse

from alfred.store.vocabulary import BudgetClass

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from http import HTTPStatus

__all__ = [
    "BUDGET",
    "RENDER",
    "RENDER_PARAMETERS",
    "RUN",
    "TASK",
    "Ask",
    "BadRequestError",
    "Body",
    "RenderAsk",
    "encode",
    "error",
    "read_ask",
    "read_rendered",
]

type Body = dict[str, typing.Any]

TASK = "x-alfred-task"
BUDGET = "x-alfred-budget"
RUN = "x-alfred-run"
RENDER = "x-alfred-render"

# What a rendered request may carry besides its pack: numbers, which cannot hold text. Anything else
# (messages, tools, a response format, stop words, a user name) could, so is refused.
RENDER_PARAMETERS: dict[str, type] = {"temperature": float, "top_p": float, "max_tokens": int, "seed": int}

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


@dataclass(frozen=True)
class RenderAsk:
    """A request for the gateway to render a template with a pack: what may leave the box."""

    task: str
    budget: BudgetClass
    run_id: str | None
    template: str  # name@version
    pack_id: uuid.UUID
    parameters: Body  # numbers alone (RENDER_PARAMETERS)


def _headers(headers: Mapping[str, str]) -> tuple[str, BudgetClass, str | None]:
    """Read Alfred's headers: the task, the budget class, the run."""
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
    return task, budget, run_id


def read_ask(headers: Mapping[str, str], body: object) -> Ask:
    """Read a chat-completions request; raise BadRequestError, saying why, if it cannot be answered."""
    task, budget, run_id = _headers(headers)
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


def read_rendered(headers: Mapping[str, str], body: object) -> RenderAsk:
    """Read a request for the gateway to render; raise BadRequestError, saying why, if it cannot be answered."""
    task, budget, run_id = _headers(headers)
    template = headers.get(RENDER, "")
    if not isinstance(body, dict):
        raise BadRequestError("the body must be a JSON object")
    body = typing.cast("Body", body)
    try:
        pack_id = uuid.UUID(str(body.get("pack")))
    except ValueError:
        raise BadRequestError('a rendered request names its context pack: {"pack": "<uuid>"}') from None
    parameters = {key: value for key, value in body.items() if key != "pack"}
    if parameters.pop("stream", False) is not False:
        raise BadRequestError("a rendered request is answered whole: stream must be false")
    unknown = sorted(set(parameters) - set(RENDER_PARAMETERS))
    if unknown:
        allowed = ", ".join(sorted(RENDER_PARAMETERS))
        raise BadRequestError(f"a rendered request carries its pack and numbers alone ({allowed}): not {unknown}")
    for key, value in parameters.items():
        kind = RENDER_PARAMETERS[key]
        number = isinstance(value, int | float) and not isinstance(value, bool)
        if not number or (kind is int and not isinstance(value, int)) or not math.isfinite(value):
            raise BadRequestError(f"{key} must be {'a whole number' if kind is int else 'a number'}: got {value!r}")
    return RenderAsk(task=task, budget=budget, run_id=run_id, template=template, pack_id=pack_id, parameters=parameters)


def encode(body: Body) -> bytes:
    """Return the bytes a body is sent as: compact UTF-8 JSON, the same bytes for the same body, every time."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def error(status: HTTPStatus, kind: str, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """Return an error in OpenAI's shape."""
    return JSONResponse({"error": {"message": message, "type": kind}}, status_code=status, headers=headers)
