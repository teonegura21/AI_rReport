"""Streams and whole answers: one made from the other.

A streamed answer is assembled as it passes through the gateway, into the
completion the engine would have sent unstreamed: what the memo keeps, and
what the call's log counts. A remembered completion is replayed as a stream,
for a caller that asked for one. The memo key is the same either way (§4.2,
alfred.gateway.memo), so a call streamed the first time and whole the second
gets the same answer.
"""

from __future__ import annotations

import json
import time
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Iterator

    from alfred.gateway.protocol import Body

__all__ = ["Assembler", "is_usage_only", "replay"]


def is_usage_only(chunk: Body) -> bool:
    """Whether a chunk is the stream's last word on usage, and nothing else (no choices)."""
    return not chunk.get("choices") and chunk.get("usage") is not None


class Assembler:
    """Gathers a stream's chunks into one completion: text, reasoning, tool calls, the finish and the usage."""

    def __init__(self) -> None:
        self._head: Body = {}  # id, created, model: from the first chunk that has them
        self._message: Body = {"role": "assistant"}
        self._tools: dict[int, Body] = {}
        self.finish_reason: str | None = None
        self.usage: Body | None = None

    def add(self, chunk: Body) -> None:
        for key in ("id", "created", "model"):
            if key in chunk:
                self._head.setdefault(key, chunk[key])
        if chunk.get("usage") is not None:
            self.usage = typing.cast("Body", chunk["usage"])
        for choice in typing.cast("list[Body]", chunk.get("choices") or []):
            if choice.get("index", 0) != 0:
                continue  # n is 1 (alfred.gateway.protocol): there is no other choice
            self._add_delta(typing.cast("Body", choice.get("delta") or {}))
            if choice.get("finish_reason"):
                self.finish_reason = typing.cast("str", choice["finish_reason"])

    def _add_delta(self, delta: Body) -> None:
        for key, value in delta.items():
            if key == "tool_calls":
                self._add_tools(typing.cast("list[Body]", value or []))
            elif key == "role":
                self._message["role"] = value or self._message["role"]
            elif isinstance(value, str):  # content, reasoning_content: text, in pieces
                self._message[key] = self._message.get(key, "") + value

    def _add_tools(self, calls: list[Body]) -> None:
        for call in calls:
            tool = self._tools.setdefault(
                int(call.get("index", 0)), {"id": None, "type": "function", "function": {"name": "", "arguments": ""}}
            )
            if call.get("id"):
                tool["id"] = call["id"]
            if call.get("type"):
                tool["type"] = call["type"]
            function = typing.cast("Body", call.get("function") or {})
            for part in ("name", "arguments"):
                if function.get(part):
                    tool["function"][part] += function[part]

    def completion(self) -> Body:
        """Return the completion the stream added up to."""
        message = dict(self._message)
        message.setdefault("content", None)
        if self._tools:
            message["tool_calls"] = [self._tools[index] for index in sorted(self._tools)]
        completion: Body = {
            **self._head,
            "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": self.finish_reason}],
        }
        if self.usage is not None:
            completion["usage"] = self.usage
        return completion


def replay(completion: Body, *, usage_asked: bool) -> Iterator[str]:
    """Return a completion as server-sent events: the whole message in one chunk, then its finish."""
    head = {
        "id": completion.get("id", "memo"),
        "object": "chat.completion.chunk",
        "created": completion.get("created", int(time.time())),
        "model": completion.get("model", ""),
    }
    choice = typing.cast("Body", (completion.get("choices") or [{}])[0])
    message = typing.cast("Body", choice.get("message") or {})
    delta = {key: value for key, value in message.items() if value is not None}
    if "tool_calls" in delta:
        delta["tool_calls"] = [
            {"index": i, **call} for i, call in enumerate(typing.cast("list[Body]", delta["tool_calls"]))
        ]
    yield _event({**head, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
    yield _event({**head, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason")}]})
    if usage_asked and completion.get("usage") is not None:
        yield _event({**head, "choices": [], "usage": completion["usage"]})
    yield "data: [DONE]\n\n"


def _event(data: Body) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
