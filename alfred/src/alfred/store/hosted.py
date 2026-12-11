"""The record of what leaves the box (m0002; docs/plan.md, §11.1): declassifications, the switch, admissions.

* ``declassify`` writes a spec, the one bridge from personal to public (lock 2).
* ``stop``, ``resume`` and ``stopped`` work the switch that stops every hosted
  call at once (lock 4).
* ``admit`` asks the database to admit a request to the hosted audit (locks
  3 and 4). The database re-reads every label under locks, and refuses with
  an SQLSTATE of its own, which ``admit`` raises as HostedRefusalError: the
  request then stays on the box. The caller commits the admission before the
  request leaves: a request without its row is never sent.
"""

from __future__ import annotations

import enum
import typing
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from alfred.core.ids import uuid7
from alfred.store import schema

if typing.TYPE_CHECKING:
    import uuid
    from decimal import Decimal

    from alfred.core.labels import Label

__all__ = ["Admission", "HostedRefusalError", "Lock", "admit", "declassify", "resume", "stop", "stopped"]


class Lock(enum.StrEnum):
    """Why the database refused a request: each lock's SQLSTATE (m0002's hosted_audit_admits)."""

    STOPPED = "AH001"  # the switch is stopped
    NOT_PUBLIC = "AH002"  # the pack, or one of its items, is not public
    UNCONSENTED = "AH003"  # a sensitive spec, without the user's yes
    SPENT = "AH004"  # the 24 hours' ceiling would be passed


class HostedRefusalError(Exception):
    """The database would not admit a request: it stays on the box."""

    def __init__(self, lock: Lock, message: str) -> None:
        super().__init__(f"{lock.value}: {message}")
        self.lock = lock


@dataclass(frozen=True)
class Admission:
    """A request that would leave the box: what it is, what it was made from, and the most it may cost."""

    task: str
    template: str
    pack_id: uuid.UUID
    url: str
    model: str
    body: bytes  # exactly what is sent: compact UTF-8 JSON
    body_hash: str  # BLAKE3 of ``body``
    reserved_dollars: Decimal
    ceiling_dollars: Decimal
    run_id: str | None = None


def declassify(
    connection: sa.Connection,
    *,
    input_id: uuid.UUID,
    input_label: Label,
    spec: str,
    model: str,
    template: str,
    sensitive: bool,
    user_allowed: bool = False,
) -> uuid.UUID:
    """Record a spec written from public material alone for a personal request; return its id."""
    id_ = uuid7()
    connection.execute(
        sa.insert(schema.declassification).values(
            id=id_,
            input_id=input_id,
            input_label=input_label,
            spec=spec,
            model=model,
            template=template,
            sensitive=sensitive,
            user_allowed=user_allowed,
        )
    )
    return id_


def stop(connection: sa.Connection, *, actor: str, reason: str = "") -> None:
    """Stop every hosted call, from now until the switch is resumed."""
    connection.execute(sa.insert(schema.hosted_switch).values(id=uuid7(), stopped=True, actor=actor, reason=reason))


def resume(connection: sa.Connection, *, actor: str, reason: str = "") -> None:
    """Let hosted calls go out again, as the settings have them."""
    connection.execute(sa.insert(schema.hosted_switch).values(id=uuid7(), stopped=False, actor=actor, reason=reason))


def stopped(connection: sa.Connection) -> bool:
    """Whether the switch is stopped: its latest flip, or not stopped if it was never flipped."""
    switch = schema.hosted_switch
    latest = sa.select(switch.c.stopped).order_by(switch.c.recorded_at.desc(), switch.c.id.desc()).limit(1)
    return bool(connection.execute(latest).scalar_one_or_none())


def admit(connection: sa.Connection, admission: Admission) -> uuid.UUID:
    """Ask the database to admit a request to the hosted audit; return its row's id, or raise HostedRefusalError."""
    id_ = uuid7()
    try:
        connection.execute(
            sa.insert(schema.hosted_audit).values(
                id=id_,
                run_id=admission.run_id,
                task=admission.task,
                template=admission.template,
                pack_id=admission.pack_id,
                url=admission.url,
                model=admission.model,
                body=admission.body.decode(),
                body_hash=admission.body_hash,
                reserved_dollars=admission.reserved_dollars,
                ceiling_dollars=admission.ceiling_dollars,
            )
        )
    except DBAPIError as error:
        sqlstate = getattr(error.orig, "sqlstate", None)
        if sqlstate not in {lock.value for lock in Lock}:
            raise
        message = str(getattr(getattr(error.orig, "diag", None), "message_primary", None) or error.orig)
        raise HostedRefusalError(Lock(sqlstate), message) from None
    return id_
