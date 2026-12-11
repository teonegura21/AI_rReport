"""The schema's history: Alembic revisions, each running hand-written SQL.

Every revision in versions/ runs one SQL file to go up and one to come down,
named after it (m0001_schema.up.sql, m0001_schema.down.sql). SQL, because the
schema's rules are Postgres's own (triggers, exclusion constraints, NFC
checks), and the SQL is what a reviewer should read. Alembic keeps which
revision a database is at; alfred.store.migrate moves it.
"""

from __future__ import annotations

from pathlib import Path

import psycopg
from alembic import op

__all__ = ["run_sql"]

_VERSIONS = Path(__file__).with_name("versions")


def run_sql(name: str) -> None:
    """Run versions/``name`` in the migration's transaction, as one script.

    psycopg sends a query without parameters by the simple query protocol,
    which runs every statement of a script in turn: dollar-quoted function
    bodies and all, with no splitting on semicolons here.
    """
    script = (_VERSIONS / name).read_text(encoding="utf-8")
    driver = op.get_bind().connection.driver_connection
    if not isinstance(driver, psycopg.Connection):
        raise TypeError(f"migrations run on psycopg, not on {type(driver).__name__}")
    driver.execute(script.encode())  # bytes: a script read from a file is no LiteralString
