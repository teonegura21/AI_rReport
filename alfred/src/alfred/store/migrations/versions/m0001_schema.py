"""m0001: Alfred's first schema (A2). The SQL is m0001_schema.up.sql; this only runs it."""

from __future__ import annotations

from alfred.store.migrations import run_sql

revision = "m0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    run_sql("m0001_schema.up.sql")


def downgrade() -> None:
    run_sql("m0001_schema.down.sql")
