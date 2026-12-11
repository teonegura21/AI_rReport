"""The call memo's key: what makes two calls the same call (ADR-0020, kept; docs/plan.md, §4.2).

A run's memo replays the answer to a call it has seen, so the key must name
everything that decides the answer, and nothing else:

* in: the engine, the model, its weights, and the whole request: messages,
  sampling parameters, the seed, tools, the response format;
* out: ``stream`` and ``stream_options``, since an answer is the same streamed
  or whole; and what the gateway adds for scheduling (vLLM's ``priority``),
  which decides when the engine answers, never what it says.

The key is BLAKE3 of canonical JSON (sorted keys, no spaces, UTF-8): the same
request, however its keys were ordered, has the same key.
"""

from __future__ import annotations

import json
import typing

from alfred_native.hashing import Blake3

if typing.TYPE_CHECKING:
    from alfred.gateway.engines import Upstream
    from alfred.gateway.protocol import Body

__all__ = ["UNKEYED", "memo_key"]

UNKEYED = frozenset({"stream", "stream_options", "priority"})


def memo_key(upstream: Upstream, body: Body) -> str:
    """Return the key of ``body`` sent to ``upstream``: 64 hex digits."""
    request = {key: value for key, value in body.items() if key not in UNKEYED}
    material = {
        "engine": upstream.engine.value,
        "model": upstream.model,
        "weights": upstream.weights,
        "request": request,
    }
    hasher = Blake3()
    hasher.update(json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    return hasher.hexdigest()
