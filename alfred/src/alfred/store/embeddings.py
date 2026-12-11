"""Embeddings: the models, their indexes, and the vectors kept per model.

Vectors are kept per model, so that a new model is filled beside the old one
and replaces it only once an eval says so (docs/plan.md, §5.1). The vector
column has no fixed dimension; each model gets its own HNSW index on each kind
of thing embedded, over its rows alone and at its own dimension:

    CREATE INDEX segment_embedding_hnsw_7 ON segment_embedding
        USING hnsw ((vec::halfvec(2560)) halfvec_cosine_ops) WHERE model_id = 7

A query uses it only when it repeats that expression and the planner can prove
``model_id = 7``: alfred.store.search writes both into the SQL as literals.
"""

from __future__ import annotations

import enum
import typing
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alfred.store import schema

if typing.TYPE_CHECKING:
    import uuid
    from collections.abc import Mapping, Sequence

__all__ = ["Embedded", "Model", "index", "put", "register"]


class Embedded(enum.StrEnum):
    """The kinds of thing embedded: each has its table of vectors."""

    SEGMENT = "segment"
    PROPOSITION = "proposition"
    ENTITY = "entity"

    @property
    def table(self) -> sa.Table:
        return _TABLES[self]

    @property
    def key(self) -> sa.Column[typing.Any]:
        """The column naming what a vector is of."""
        return self.table.c[f"{self.value}_id"]


_TABLES = {
    Embedded.SEGMENT: schema.segment_embedding,
    Embedded.PROPOSITION: schema.proposition_embedding,
    Embedded.ENTITY: schema.entity_embedding,
}


@dataclass(frozen=True)
class Model:
    """An embedding model, at one dimension: the weights that were actually run."""

    id: int
    name: str
    revision: str
    dims: int

    def index_name(self, embedded: Embedded) -> str:
        return f"{embedded.table.name}_hnsw_{self.id}"


def register(connection: sa.Connection, *, name: str, revision: str, dims: int) -> Model:
    """Return the model with this name, revision and dimension, registering it the first time."""
    model = schema.embedding_model
    connection.execute(
        postgresql.insert(model)
        .values(name=name, revision=revision, dims=dims)
        .on_conflict_do_nothing(constraint="embedding_model_once")
    )
    row = connection.execute(
        sa.select(model.c.id, model.c.name, model.c.revision, model.c.dims).where(
            model.c.name == name, model.c.revision == revision, model.c.dims == dims
        )
    ).one()
    return Model(id=row.id, name=row.name, revision=row.revision, dims=row.dims)


def index(engine: sa.Engine, model: Model) -> None:
    """Build the model's HNSW index on each kind of thing embedded, without locking writes out.

    CONCURRENTLY cannot run in a transaction, so this takes an engine, not a
    connection. A build that failed leaves an invalid index behind, which
    IF NOT EXISTS would keep for ever: such an index is dropped and built again.
    """
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        for embedded in Embedded:
            name = model.index_name(embedded)
            valid = connection.execute(
                sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"), {"name": name}
            ).scalar_one_or_none()
            if valid:
                continue
            if valid is False:
                connection.exec_driver_sql(f"DROP INDEX CONCURRENTLY {name}")
            connection.exec_driver_sql(
                f"CREATE INDEX CONCURRENTLY {name} ON {embedded.table.name} "
                f"USING hnsw ((vec::halfvec({model.dims:d})) halfvec_cosine_ops) WHERE model_id = {model.id:d}"
            )


def put(
    connection: sa.Connection, model: Model, embedded: Embedded, vectors: Mapping[uuid.UUID, Sequence[float]]
) -> None:
    """Keep each item's vector under ``model``, replacing one kept before."""
    for item, vector in vectors.items():
        if len(vector) != model.dims:
            raise ValueError(f"{model.name} makes vectors of {model.dims}, not {len(vector)} (for {item})")
    if not vectors:
        return
    table = embedded.table
    insert = postgresql.insert(table)
    connection.execute(
        insert.on_conflict_do_update(
            index_elements=[embedded.key, table.c.model_id], set_={"vec": insert.excluded.vec}
        ),
        [{embedded.key.name: item, "model_id": model.id, "vec": list(vector)} for item, vector in vectors.items()],
    )
