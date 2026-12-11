"""Row ids (alfred.core.ids): UUIDv7 as RFC 9562 lays it out, increasing within a process."""

from __future__ import annotations

import datetime as dt
import itertools
import threading
import time
import uuid

import pytest

from alfred.core.ids import created_at, uuid7


def test_an_id_is_a_uuid_of_version_7_and_the_rfc_variant() -> None:
    made = [uuid7() for _ in range(1000)]  # many: a random bit in the wrong place shows in some, not in one
    assert {id_.version for id_ in made} == {7}
    assert {id_.variant for id_ in made} == {uuid.RFC_4122}


def test_an_id_holds_the_moment_it_was_made() -> None:
    before = dt.datetime.now(dt.UTC) - dt.timedelta(milliseconds=1)
    id_ = uuid7()
    after = dt.datetime.now(dt.UTC) + dt.timedelta(milliseconds=1)
    assert before <= created_at(id_) <= after


def test_ids_increase_in_the_order_they_are_made() -> None:
    made = [uuid7() for _ in range(20_000)]
    assert made == sorted(made)
    assert len(set(made)) == len(made)


def test_ids_increase_even_when_the_clock_steps_back(monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time_ns()
    readings = [now, now, now - 5_000_000_000, now - 5_000_000_000, now + 1]
    ticks = itertools.chain(readings, itertools.repeat(readings[-1]))  # never runs dry
    monkeypatch.setattr(time, "time_ns", lambda: next(ticks))  # ids reads time.time_ns at each call
    made = [uuid7() for _ in range(5)]
    assert made == sorted(made)
    assert len(set(made)) == 5


def test_threads_share_one_increasing_sequence() -> None:
    made: list[list[uuid.UUID]] = [[] for _ in range(8)]

    def make(into: list[uuid.UUID]) -> None:
        into.extend(uuid7() for _ in range(2_000))

    threads = [threading.Thread(target=make, args=(batch,)) for batch in made]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    everything = [id_ for batch in made for id_ in batch]
    assert len(set(everything)) == len(everything), "no id is made twice"
    assert all(batch == sorted(batch) for batch in made), "each thread sees them increase"


def test_only_a_uuidv7_has_a_creation_time() -> None:
    with pytest.raises(ValueError, match="is not a UUIDv7"):
        created_at(uuid.uuid4())
