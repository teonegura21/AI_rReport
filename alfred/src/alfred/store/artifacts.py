"""Artifacts: the files made from a source and kept in the vault, recorded in Postgres."""

from __future__ import annotations

import typing

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema

if typing.TYPE_CHECKING:
    import uuid

    from alfred.store.vault import Stored
    from alfred.store.vocabulary import ArtifactKind

__all__ = ["add_artifact"]


def add_artifact(
    connection: sa.Connection,
    *,
    source_id: uuid.UUID,
    kind: ArtifactKind,
    stored: Stored,
    mime: str,
    produced_by: str,
    label: Label = Label.PUBLIC,
) -> uuid.UUID:
    """Record a file the vault keeps as an artifact of a source, and return its id.

    The same file, as the same kind of artifact of the same source, is
    recorded once: adding it again returns the first record, raised to
    ``label`` if that is higher. Its label is never below its source's.
    """
    artifact = schema.artifact
    insert = postgresql.insert(artifact).values(
        id=uuid7(),
        source_id=source_id,
        kind=kind,
        vault_key=stored.key,
        mime=mime,
        size=stored.size,
        produced_by=produced_by,
        label=label,
    )
    upsert = insert.on_conflict_do_update(
        constraint="artifact_once_per_source",
        # EXCLUDED holds the row as its BEFORE trigger left it: raised to its source's label already.
        set_={"label": sa.func.greatest(artifact.c.label, insert.excluded.label)},
    )
    return connection.execute(upsert.returning(artifact.c.id)).scalar_one()
