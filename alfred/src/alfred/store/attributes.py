"""Attributes: facts about a node, each over the time it is true (docs/plan.md, §5.2).

Two times, kept apart. ``valid`` is when a fact holds in the world: "the
user's employer was Acme from 2021 to 2024". ``recorded_at`` and
``expired_at`` are when Alfred held it: a row is never edited, but expired
and written again, so "what did Alfred believe in March?" has an answer.

A functional predicate has one value at a time. Stating a value over a range
expires every value it overlaps and writes those back over what remains of
them outside the range (SQL:2011's FOR PORTION OF, by hand): the history is
cut, never overlapped. The database's EXCLUDE constraint refuses anything
else.
"""

from __future__ import annotations

import datetime as dt
import typing
import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import Range

from alfred.core.ids import uuid7
from alfred.store import schema
from alfred.store.vocabulary import ValueType

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

    from alfred.core.labels import Label

__all__ = ["Held", "Value", "state", "values"]

type Value = str | float | dt.datetime | uuid.UUID

_COLUMNS = {
    ValueType.TEXT: "value_text",
    ValueType.NUMBER: "value_number",
    ValueType.TIME: "value_time",
    ValueType.NODE: "value_node_id",
}
_PYTHON_TYPES: dict[ValueType, tuple[type, ...]] = {
    ValueType.TEXT: (str,),
    ValueType.NUMBER: (int, float),
    ValueType.TIME: (dt.datetime,),
    ValueType.NODE: (uuid.UUID,),
}


@dataclass(frozen=True)
class Held:
    """A value of a predicate, and when it holds."""

    id: uuid.UUID
    value: Value
    valid: Range[dt.datetime]


def state(
    connection: sa.Connection,
    *,
    subject_id: uuid.UUID,
    predicate: str,
    value: Value,
    valid: Range[dt.datetime],
    evidence: Sequence[uuid.UUID] = (),
) -> uuid.UUID:
    """Record that ``predicate`` of ``subject_id`` is ``value`` over ``valid``, on the assertions ``evidence``.

    For a functional predicate, any value held over part of ``valid`` is cut
    back to the time outside it. Returns the new row's id.
    """
    value_type, functional = _shape(connection, predicate)
    column = _column(predicate, value_type, value)
    if _empty(valid):
        raise ValueError("a fact holds over some time: valid is empty")
    if functional:
        _cut_back(connection, subject_id, predicate, valid)
    return _insert(connection, subject_id, predicate, value={column: value}, valid=valid, evidence=evidence)


def values(
    connection: sa.Connection,
    *,
    subject_id: uuid.UUID,
    predicate: str,
    at: dt.datetime,
    believed_at: dt.datetime | None = None,
) -> list[Held]:
    """Return the values of a predicate that hold at ``at``, as Alfred held them at ``believed_at`` (now, if None)."""
    value_type, _ = _shape(connection, predicate)
    attribute = schema.attribute
    held_then = (
        attribute.c.expired_at.is_(None)
        if believed_at is None
        else sa.and_(
            attribute.c.recorded_at <= believed_at,
            sa.or_(attribute.c.expired_at.is_(None), attribute.c.expired_at > believed_at),
        )
    )
    value = attribute.c[_COLUMNS[value_type]]
    rows = connection.execute(
        sa.select(attribute.c.id, value.label("value"), attribute.c.valid)
        .where(
            attribute.c.subject_id == subject_id,
            attribute.c.predicate == predicate,
            attribute.c.valid.contains(at),
            held_then,
        )
        .order_by(attribute.c.valid, attribute.c.id)
    )
    return [Held(id=row.id, value=row.value, valid=row.valid) for row in rows]


def _shape(connection: sa.Connection, predicate: str) -> tuple[ValueType, bool]:
    registry = schema.predicate
    row = connection.execute(
        sa.select(registry.c.value_type, registry.c.functional).where(registry.c.name == predicate)
    ).one_or_none()
    if row is None:
        raise LookupError(f"no predicate is called {predicate!r}: register it first")
    return row.value_type, row.functional


def _column(predicate: str, value_type: ValueType, value: Value) -> str:
    if isinstance(value, bool) or not isinstance(value, _PYTHON_TYPES[value_type]):
        raise TypeError(f"{predicate} takes a {value_type} value, not {type(value).__name__}")
    return _COLUMNS[value_type]


def _cut_back(connection: sa.Connection, subject_id: uuid.UUID, predicate: str, valid: Range[dt.datetime]) -> None:
    """Expire the values ``valid`` overlaps, and write each back over the time it keeps outside ``valid``."""
    attribute, links = schema.attribute, schema.attribute_evidence
    overlapped = connection.execute(
        sa.update(attribute)
        .where(
            attribute.c.subject_id == subject_id,
            attribute.c.predicate == predicate,
            attribute.c.expired_at.is_(None),
            attribute.c.valid.overlaps(valid),
        )
        .values(expired_at=sa.func.now())
        .returning(attribute)
    ).all()
    outside: list[Range[dt.datetime]] = []  # the time outside ``valid``: before it, after it, or both
    if not valid.lower_inf:  # up to its start: excluding the start if ``valid`` includes it
        outside.append(Range(None, valid.lower, bounds="()" if valid.lower_inc else "(]"))
    if not valid.upper_inf:  # from its end: including the end if ``valid`` excludes it
        outside.append(Range(valid.upper, None, bounds="()" if valid.upper_inc else "[)"))
    for old in overlapped:
        cited = list(
            connection.execute(sa.select(links.c.assertion_id).where(links.c.attribute_id == old.id)).scalars()
        )
        kept_value = {name: getattr(old, name) for name in _COLUMNS.values() if getattr(old, name) is not None}
        for time in outside:
            piece = old.valid.intersection(time)
            if not _empty(piece):
                _insert(
                    connection, subject_id, predicate, value=kept_value, valid=piece, evidence=cited, label=old.label
                )


def _empty(time: Range[dt.datetime]) -> bool:
    """Whether a range holds no instant, as Postgres judges it.

    SQLAlchemy's Range.isempty only reports a range made empty=True; Postgres
    also counts [t, t), and any range whose bounds cross.
    """
    if time.isempty:
        return True
    if time.lower is None or time.upper is None:
        return False
    return time.lower > time.upper or (time.lower == time.upper and not (time.lower_inc and time.upper_inc))


def _insert(
    connection: sa.Connection,
    subject_id: uuid.UUID,
    predicate: str,
    *,
    value: dict[str, typing.Any],
    valid: Range[dt.datetime],
    evidence: Sequence[uuid.UUID],
    label: Label | None = None,
) -> uuid.UUID:
    attribute_id = uuid7()
    extra = {} if label is None else {"label": label}  # a row written back keeps the label it had
    connection.execute(
        sa.insert(schema.attribute).values(
            id=attribute_id, subject_id=subject_id, predicate=predicate, valid=valid, **value, **extra
        )
    )
    if evidence:
        connection.execute(
            sa.insert(schema.attribute_evidence),
            [{"attribute_id": attribute_id, "assertion_id": cited} for cited in evidence],
        )
    return attribute_id
