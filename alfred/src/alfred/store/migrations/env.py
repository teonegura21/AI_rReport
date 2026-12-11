"""Alembic's entry point: runs the revisions on the connection alfred.store.migrate hands it.

Alembic never opens a connection of its own here: the caller's connection,
with its settings and credentials, is the only one used. Each revision runs
in a transaction of its own, so a failed one leaves the ones before it done.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import context


def _run() -> None:
    connection = context.config.attributes.get("connection")
    if not isinstance(connection, sa.Connection):
        raise TypeError("run migrations through alfred.store.migrate, which hands Alembic its connection")
    context.configure(connection=connection, transactional_ddl=True, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


_run()
