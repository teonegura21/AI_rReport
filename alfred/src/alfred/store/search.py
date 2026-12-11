"""Search: the two ways of finding segments that retrieval fuses (A5), each under a label ceiling.

Every search takes ``ceiling``, the most sensitive label it may return, and
no default: a context pack bound for the hosted model searches with
``ceiling=Label.PUBLIC``, and so never ranks, let alone returns, anything
else (docs/plan.md, §6.2: filter by label first). The filter is in the WHERE
clause, applied while the index is read; pgvector's iterative scans (on by
default since 1.0) keep reading until enough rows pass it.
"""

from __future__ import annotations

import typing
from dataclasses import dataclass

import sqlalchemy as sa
from pgvector.sqlalchemy import HALFVEC

from alfred.store import schema

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

    from alfred.core.labels import Label
    from alfred.store.embeddings import Embedded, Model

__all__ = ["Hit", "nearest", "text_search"]


@dataclass(frozen=True)
class Hit:
    """An item found, and its score: a rank for text (higher is better), a distance for vectors (lower is)."""

    id: uuid.UUID
    score: float


def text_search(connection: sa.Connection, query: str, *, ceiling: Label, limit: int = 20) -> list[Hit]:
    """Find the current segments that match a web-style query ("exact phrase" -not or), best first.

    Ranked by ts_rank_cd, which rewards terms found close together; ties
    are broken by id, so that a search is repeatable.
    """
    segment = schema.segment
    terms = sa.func.websearch_to_tsquery(sa.literal_column("'english'::regconfig"), query)
    rank = sa.func.ts_rank_cd(segment.c.tsv, terms)
    rows = connection.execute(
        sa.select(segment.c.id, rank.label("rank"))
        .where(
            segment.c.tsv.bool_op("@@")(terms),
            segment.c.expired_at.is_(None),
            segment.c.label <= sa.literal(ceiling, schema.LABEL),
        )
        .order_by(sa.desc("rank"), segment.c.id)
        .limit(limit)
    )
    return [Hit(id=row.id, score=float(row.rank)) for row in rows]


def nearest(
    connection: sa.Connection,
    model: Model,
    embedded: Embedded,
    query: Sequence[float],
    *,
    ceiling: Label,
    limit: int = 20,
) -> list[Hit]:
    """Find the items whose vectors under ``model`` are nearest ``query``, by cosine distance, nearest first."""
    if len(query) != model.dims:
        raise ValueError(f"{model.name} makes vectors of {model.dims}, not {len(query)}")
    table = embedded.table
    # The index's own expression, at the model's dimension, and its model as a literal: else no index.
    distance = sa.cast(table.c.vec, HALFVEC(model.dims)).cosine_distance(list(query))
    rows = connection.execute(
        sa.select(embedded.key.label("id"), distance.label("distance"))
        .where(
            table.c.model_id == sa.literal(model.id, literal_execute=True),
            table.c.label <= sa.literal(ceiling, schema.LABEL),
        )
        .order_by(distance)
        .limit(limit)
    )
    return [Hit(id=row.id, score=float(row.distance)) for row in rows]
