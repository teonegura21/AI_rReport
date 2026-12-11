"""Moving a database through the schema's history (alfred.store.migrations).

Alembic keeps the revision a database is at in its alembic_version table.
These functions hand it a connection of Alfred's own and say where to go;
there is no alembic.ini, and nothing reads one. From a shell, with the
settings the layers give (alfred.core.settings):

    python -m alfred.store.migrate upgrade [REVISION]   (the newest, by default)
    python -m alfred.store.migrate downgrade REVISION   ("base" undoes them all)
    python -m alfred.store.migrate current
"""

from __future__ import annotations

import argparse
import sys
import typing
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from alfred.core import settings
from alfred.store import database

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

    import sqlalchemy as sa

__all__ = ["BASE", "current", "downgrade", "head", "main", "upgrade"]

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


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``upgrade``, ``downgrade`` or ``current`` on the database the settings name."""
    parser = argparse.ArgumentParser(
        prog="python -m alfred.store.migrate", description="Move Alfred's database through its schema's history."
    )
    parser.add_argument("command", choices=["upgrade", "downgrade", "current"])
    parser.add_argument("revision", nargs="?", help="where to go: upgrade's default is the newest")
    parser.add_argument("--config", type=Path, help="alfred.toml")
    parser.add_argument("--secrets", type=Path, help="the decrypted secrets file")
    arguments = parser.parse_args(argv)
    if arguments.command == "downgrade" and arguments.revision is None:
        parser.error("downgrade needs the revision to go back to ('base' undoes every one)")
    loaded = settings.load(file=arguments.config, secrets=arguments.secrets).settings
    engine = database.engine(loaded.database)
    try:
        if arguments.command == "upgrade":
            upgrade(engine, arguments.revision or "head")
        elif arguments.command == "downgrade":
            downgrade(engine, arguments.revision)
        sys.stdout.write(f"{loaded.database.name} is at {current(engine) or BASE} (the newest is {head()})\n")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
