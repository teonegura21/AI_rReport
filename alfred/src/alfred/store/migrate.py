"""Moving a database through the schema's history (alfred.store.migrations).

Alembic keeps the revision a database is at in its alembic_version table.
These functions hand it a connection of Alfred's own and say where to go;
there is no alembic.ini, and nothing reads one.
"""

from __future__ import annotations

import typing
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

if typing.TYPE_CHECKING:
    import sqlalchemy as sa

__all__ = ["BASE", "current", "downgrade", "head", "upgrade"]

BASE = "base"  # before the first revision: an empty schema
_SCRIPTS = Path(__file__).with_name("migrations")


def upgrade(engine: sa.Engine, revision: str = "head") -> None:
    """Move the database forward to ``revision``: by default, the newest."""
    with engine.connect() as connection:
        command.upgrade(_config(connection), revision)


def downgrade(engine: sa.Engine, revision: str) -> None:
    """Move the database back to ``revision``; ``BASE`` undoes every one."""
    with engine.connect() as connection:
        command.downgrade(_config(connection), revision)


def current(engine: sa.Engine) -> str | None:
    """Return the revision the database is at, or None before the first."""
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def head() -> str:
    """Return the newest revision."""
    newest = ScriptDirectory(str(_SCRIPTS)).get_current_head()
    if newest is None:
        raise LookupError(f"{_SCRIPTS} holds no revisions")
    return newest


def _config(connection: sa.Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(_SCRIPTS))
    config.attributes["connection"] = connection  # what migrations/env.py runs on
    return config
