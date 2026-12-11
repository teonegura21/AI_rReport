"""Alfred's trust layer: rReport's fuzzed and mutation-tested C++, from Python.

    alfred_native.grounding   a model's cited prose, checked against its evidence
    alfred_native.hashing     BLAKE3, the hash that addresses the vault
    alfred_native.text        text made comparable: normal forms, sentences, numbers, names

Every span is in code points: ``text[span.begin:span.end]`` is the span's text.
Every call releases the GIL while the C++ works.
"""

from __future__ import annotations

from alfred_native import grounding, hashing, text
from alfred_native._errors import Error
from alfred_native._native import Span

__all__ = ["Error", "Span", "grounding", "hashing", "text"]
