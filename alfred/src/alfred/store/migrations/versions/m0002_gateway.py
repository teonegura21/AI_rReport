"""m0002: the model gateway's tables (A3). The SQL is m0002_gateway.up.sql; this only runs it."""

from __future__ import annotations

from alfred.store.migrations import run_sql

revision = "m0002"
down_revision: str | None = "m0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    run_sql("m0002_gateway.up.sql")


def downgrade() -> None:
    run_sql("m0002_gateway.down.sql")
