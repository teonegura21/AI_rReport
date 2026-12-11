"""Row ids: UUIDv7 (RFC 9562), made here, before the row is written.

A UUIDv7 holds the moment it was made and then random bits:

    48 bits    milliseconds since the Unix epoch
     4 bits    the version, 7
    12 bits    the fraction of that millisecond, in 4096ths (RFC 9562, §6.2, method 3)
     2 bits    the variant, 0b10
    62 bits    random

So ids sort by the time they were made, which keeps B-tree indexes compact
and tells when a row was born. They are standard ``uuid`` values in Postgres,
and the code knows an id before it inserts the row, so one transaction can
link rows that do not exist yet. Postgres 18's ``uuidv7()`` makes the same
ids; Python makes them here because 3.13 has no ``uuid.uuid7``.

Within a process, ids only ever increase. The 60-bit stamp (milliseconds and
fraction) never repeats or falls back, even when two ids share a clock tick or
the clock steps backwards, so the next id takes the last stamp plus one. Across
processes, the 62 random bits keep ids apart.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
import time
import uuid

__all__ = ["created_at", "uuid7"]

_NS_PER_MS = 1_000_000
_FRACTIONS = 4096  # 12 bits
_RANDOM_BITS = 62
_VERSION = 0x7
_VARIANT = 0b10
_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


class _Stamps:
    """The 60-bit stamps of one process's ids: increasing, whatever the clock does."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last = 0

    def next(self) -> int:
        now = time.time_ns()
        stamp = ((now // _NS_PER_MS) << 12) | ((now % _NS_PER_MS) * _FRACTIONS // _NS_PER_MS)
        with self._lock:
            stamp = max(stamp, self._last + 1)
            self._last = stamp
        return stamp


_STAMPS = _Stamps()


def uuid7() -> uuid.UUID:
    """Return a new UUIDv7, greater than every id this process made before."""
    stamp = _STAMPS.next()
    milliseconds, fraction = stamp >> 12, stamp & (_FRACTIONS - 1)
    random_bits = int.from_bytes(os.urandom(8)) & ((1 << _RANDOM_BITS) - 1)
    value = (milliseconds << 80) | (_VERSION << 76) | (fraction << 64) | (_VARIANT << 62) | random_bits
    return uuid.UUID(int=value)


def created_at(id_: uuid.UUID) -> dt.datetime:
    """Return when a UUIDv7 was made, to the millisecond, in UTC."""
    if id_.version != _VERSION:
        msg = f"{id_} is not a UUIDv7"
        raise ValueError(msg)
    return _EPOCH + dt.timedelta(milliseconds=id_.int >> 80)  # exact: no float on the way
