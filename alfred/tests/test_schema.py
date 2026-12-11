"""The schema (alfred.store): the migrations go up and down, and the Python tables mirror the SQL."""

from __future__ import annotations

import typing

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alfred.store import migrate, schema

pytestmark = pytest.mark.postgres

DIALECT = postgresql.dialect()  # pyright: ignore[reportUnknownMemberType]


def contents(engine: sa.Engine) -> dict[str, set[str]]:
    """Return what the public schema holds, besides Alembic's own table: tables, enum types, functions, triggers.

    Triggers are named with their table: a revision may put one on an older
    revision's table, and undoing it must take that trigger away too.
    """
    queries = {
        "tables": "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
        "types": "SELECT typname FROM pg_type JOIN pg_namespace n ON n.oid = typnamespace "
        "WHERE nspname = 'public' AND typtype = 'e'",
        "functions": "SELECT proname FROM pg_proc JOIN pg_namespace n ON n.oid = pronamespace "
        "JOIN pg_language l ON l.oid = prolang WHERE nspname = 'public' AND lanname = 'plpgsql'",
        "triggers": "SELECT relname || '.' || tgname FROM pg_trigger JOIN pg_class c ON c.oid = tgrelid "
        "JOIN pg_namespace n ON n.oid = relnamespace WHERE nspname = 'public' AND NOT tgisinternal",
    }
    with engine.connect() as connection:
        return {kind: set(connection.execute(sa.text(query)).scalars()) for kind, query in queries.items()}


def test_the_schema_goes_up_down_and_up_again(empty_db: sa.Engine) -> None:
    assert migrate.current(empty_db) is None
    migrate.upgrade(empty_db)
    assert migrate.current(empty_db) == migrate.head()
    assert contents(empty_db)["tables"] == set(schema.metadata.tables)

    migrate.downgrade(empty_db, migrate.BASE)
    assert migrate.current(empty_db) is None
    assert contents(empty_db) == {"tables": set(), "types": set(), "functions": set(), "triggers": set()}

    migrate.upgrade(empty_db)
    assert migrate.current(empty_db) == migrate.head()


@pytest.mark.parametrize("revision", ["m0001"])
def test_undoing_a_revision_leaves_exactly_what_the_one_before_made(empty_db: sa.Engine, revision: str) -> None:
    migrate.upgrade(empty_db, revision)
    before = contents(empty_db)
    migrate.upgrade(empty_db)
    assert contents(empty_db) != before
    migrate.downgrade(empty_db, revision)
    assert migrate.current(empty_db) == revision
    assert contents(empty_db) == before


def compiled(type_: sa.types.TypeEngine[typing.Any]) -> str:
    return str(type_.compile(dialect=DIALECT))


def test_the_python_tables_are_the_migrations_tables(db: sa.Engine) -> None:
    reflected = sa.MetaData()
    reflected.reflect(db)
    assert set(reflected.tables) - {"alembic_version"} == set(schema.metadata.tables)
    for name, table in schema.metadata.tables.items():
        actual = reflected.tables[name]
        assert [c.name for c in actual.columns] == [c.name for c in table.columns], f"{name}: columns, in order"
        for column in table.columns:
            other = actual.columns[column.name]
            where = f"{name}.{column.name}"
            assert compiled(other.type) == compiled(column.type), where
            assert other.nullable == column.nullable, f"{where}: nullable"
        assert [c.name for c in actual.primary_key] == [c.name for c in table.primary_key], f"{name}: primary key"


def test_each_python_enum_holds_its_types_values_in_order(db: sa.Engine) -> None:
    in_python = {
        column.type.name: list(column.type.enums)
        for table in schema.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, postgresql.ENUM) and column.type.name is not None
    }
    query = (
        "SELECT typname, array_agg(enumlabel ORDER BY enumsortorder) FROM pg_enum "
        "JOIN pg_type t ON t.oid = enumtypid GROUP BY typname"
    )
    with db.connect() as connection:
        in_database = {name: list(values) for name, values in connection.execute(sa.text(query))}
    assert in_python == in_database


def test_the_command_moves_the_database_the_settings_name(
    empty_db: sa.Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ALFRED_DATABASE__NAME", empty_db.url.database or "")
    assert migrate.main(["upgrade"]) == 0
    assert capsys.readouterr().out.endswith(f"is at {migrate.head()} (the newest is {migrate.head()})\n")
    assert migrate.main(["downgrade", migrate.BASE]) == 0
    assert f"is at {migrate.BASE}" in capsys.readouterr().out
    assert migrate.current(empty_db) is None
