"""Fixtures for the tests that need Postgres, which run only with --postgres.

They reach the server the settings name (ALFRED_DATABASE__HOST, __PORT,
__USER, __PASSWORD), use the database ALFRED_DATABASE__NAME as a maintenance
database, and make and drop databases of their own, named alfred_test_*: the
user needs CREATEDB, and a superuser's rights to create the vector extension.
The schema is migrated once per session, into a template; each test gets a
fresh copy of it, which CREATE DATABASE ... TEMPLATE makes in milliseconds.
"""

from __future__ import annotations

import contextlib
import typing

import hypothesis
import pytest
import sqlalchemy as sa

from alfred.core import settings
from alfred.core.ids import uuid7
from alfred.store import database, migrate

if typing.TYPE_CHECKING:
    from collections.abc import Generator, Iterator

# The everyday run takes Hypothesis's 100 examples a property; before a schema
# or label change lands, `pytest --postgres --hypothesis-profile=deep` takes 5000.
hypothesis.settings.register_profile("deep", max_examples=5000)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--postgres", action="store_true", help="also run the tests that need a Postgres server")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--postgres"):
        return
    skip = pytest.mark.skip(reason="needs a Postgres server: run with --postgres")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def server() -> settings.DatabaseSettings:
    return settings.load().settings.database


@contextlib.contextmanager
def created(server: settings.DatabaseSettings, *, template: str | None = None) -> Generator[sa.Engine]:
    """Make a database of the tests' own (a copy of ``template``, if given), and drop it after."""
    admin = database.engine(server).execution_options(isolation_level="AUTOCOMMIT")  # CREATE DATABASE: no transaction
    quote = admin.dialect.identifier_preparer.quote
    name = f"alfred_test_{uuid7().hex}"
    copy = f" TEMPLATE {quote(template)}" if template else ""
    with admin.connect() as connection:
        connection.execute(sa.text(f"CREATE DATABASE {quote(name)}{copy}"))
    engine = database.engine(server, database=name)
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(sa.text(f"DROP DATABASE {quote(name)} WITH (FORCE)"))
        admin.dispose()


@pytest.fixture(scope="session")
def template(server: settings.DatabaseSettings) -> Iterator[str]:
    """Return the name of a database migrated to the newest revision, made once for the session."""
    with created(server) as engine:
        migrate.upgrade(engine)
        engine.dispose()  # a template must have no connections when it is copied
        yield engine.url.database or ""


@pytest.fixture
def db(server: settings.DatabaseSettings, template: str) -> Iterator[sa.Engine]:
    """Return an engine on a fresh database with the whole schema, the test's alone."""
    with created(server, template=template) as engine:
        yield engine


@pytest.fixture
def empty_db(server: settings.DatabaseSettings) -> Iterator[sa.Engine]:
    """Return an engine on a fresh, empty database: for the migrations' own tests."""
    with created(server) as engine:
        yield engine
