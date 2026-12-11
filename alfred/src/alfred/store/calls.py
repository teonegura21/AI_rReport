"""Model calls and the call memo: what the gateway keeps of each call (m0002).

* ``record_call`` logs a call: what it was, how it ended, what it took and
  cost; never what it said.
* ``run_tokens`` sums what a workflow run has spent, for its ceiling.
* ``remembered``, ``remember`` and ``forget_run`` keep a run's answers: a
  resumed step replays the calls it made before, instead of making them again
  (ADR-0020). The memo is deleted when its run completes.

Repositories are synchronous functions of a SQLAlchemy Connection, run in the
caller's transaction (alfred.store.nodes).
"""

from __future__ import annotations

import typing
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema

if typing.TYPE_CHECKING:
    import datetime as dt
    import uuid
    from decimal import Decimal

    from alfred.store.vocabulary import BudgetClass, CallOutcome, Engine

__all__ = ["Call", "forget_run", "record_call", "remember", "remembered", "run_tokens"]

type Json = dict[str, typing.Any]


@dataclass(frozen=True)
class Call:
    """One model call, as the gateway saw it end. ``error`` is the gateway's own words, never an engine's."""

    task: str
    budget: BudgetClass
    engine: Engine
    model: str
    outcome: CallOutcome
    started_at: dt.datetime
    total_ms: int
    run_id: str | None = None
    weights: str = ""
    audit_id: uuid.UUID | None = None
    memo_hit: bool = False
    streamed: bool = False
    finish_reason: str | None = None
    error: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int | None = None
    dollars: Decimal | None = None
    first_token_ms: int | None = None


def record_call(connection: sa.Connection, call: Call, *, id_: uuid.UUID | None = None) -> uuid.UUID:
    """Log ``call``, and return its id: ``id_``, when the caller had to name it before the call ended."""
    id_ = id_ or uuid7()
    connection.execute(
        sa.insert(schema.model_call).values(
            id=id_,
            run_id=call.run_id,
            task=call.task,
            budget=call.budget,
            engine=call.engine,
            model=call.model,
            weights=call.weights,
            audit_id=call.audit_id,
            memo_hit=call.memo_hit,
            streamed=call.streamed,
            outcome=call.outcome,
            finish_reason=call.finish_reason,
            error=call.error,
            prompt_tokens=call.prompt_tokens,
            completion_tokens=call.completion_tokens,
            cached_tokens=call.cached_tokens,
            dollars=call.dollars,
            first_token_ms=call.first_token_ms,
            total_ms=call.total_ms,
            started_at=call.started_at,
        )
    )
    return id_


def run_tokens(connection: sa.Connection, run_id: str) -> int:
    """Return the tokens a run's calls have taken so far, read and written."""
    call = schema.model_call
    spent = sa.func.coalesce(sa.func.sum(call.c.prompt_tokens + call.c.completion_tokens), 0)
    return int(connection.execute(sa.select(spent).where(call.c.run_id == run_id)).scalar_one())


def remembered(connection: sa.Connection, run_id: str, key: str) -> Json | None:
    """Return the answer a run's memo holds for the call keyed ``key``, if it holds one."""
    memo = schema.call_memo
    query = sa.select(memo.c.response).where(memo.c.run_id == run_id, memo.c.key == key)
    return connection.execute(query).scalar_one_or_none()


def remember(connection: sa.Connection, run_id: str, key: str, response: Json, *, label: Label = Label.SECRET) -> None:
    """Keep ``response`` as the answer to the call keyed ``key`` in this run.

    The first answer kept stays: a call made twice at once, by a step that was
    resumed while still running, keeps one answer, and both get it from now on.
    The label is the answer's: secret, unless the caller knows what was asked.
    """
    connection.execute(
        postgresql.insert(schema.call_memo)
        .values(run_id=run_id, key=key, response=response, label=label)
        .on_conflict_do_nothing()
    )


def forget_run(connection: sa.Connection, run_id: str) -> int:
    """Delete a completed run's memo, and return how many answers it held."""
    memo = schema.call_memo
    return connection.execute(sa.delete(memo).where(memo.c.run_id == run_id)).rowcount
