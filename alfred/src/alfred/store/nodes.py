"""Nodes: the graph's vertices. Most are made by their facets; the user's is made here.

Repositories are synchronous functions of a SQLAlchemy Connection, run in the
caller's transaction. Asynchronous code calls them through
``AsyncConnection.run_sync``, which runs them on the async connection's
greenlet: one implementation for scripts, tests and the application.
"""

from __future__ import annotations

import typing

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alfred.core.ids import uuid7
from alfred.core.labels import Label
from alfred.store import schema
from alfred.store.vocabulary import NodeKind

if typing.TYPE_CHECKING:
    import uuid

__all__ = ["the_user"]


def the_user(connection: sa.Connection) -> uuid.UUID:
    """Return the id of the user's node, the one person Alfred serves, made the first time it is asked for."""
    # node has no INSERT trigger, so ON CONFLICT is safe: a racing maker's row wins, and is read back.
    connection.execute(
        postgresql.insert(schema.node)
        .values(id=uuid7(), kind=NodeKind.USER, label=Label.PERSONAL)
        .on_conflict_do_nothing()  # node_one_user: there is one
    )
    return connection.execute(sa.select(schema.node.c.id).where(schema.node.c.kind == NodeKind.USER)).scalar_one()
