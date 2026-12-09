"""The error alfred_native raises when its C++ reports one."""

from __future__ import annotations

__all__ = ["Error"]


class Error(Exception):
    """An error the native code reported: its class, and one line on what happened.

    ``code`` names what the caller should do, as the C++'s error classes do
    (rr/core/error.hpp): "invalid_argument" (fix the input, do not retry),
    "unavailable" (retry later), "internal" (a bug, to report). ``str(error)``
    is the line for logs.
    """

    code: str

    def __init__(self, code: str, description: str) -> None:
        super().__init__(description)
        self.code = code

    def __reduce__(self) -> tuple[type[Error], tuple[str, str]]:
        # Exception pickles its args alone, which would lose the code: an error
        # crossing to another process (a worker pool) must arrive whole.
        return (type(self), (self.code, str(self)))
