"""Connecting to Postgres: URLs and engines, made from the settings.

One driver, psycopg 3, for everything: migrations and scripts, synchronously;
the application, asynchronously; and DBOS, which uses it too. The password is
a Secret until the driver needs it, and a SQLAlchemy URL prints it as ***.
"""

from __future__ import annotations

import typing

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

if typing.TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from alfred.core.settings import DatabaseSettings

__all__ = ["async_engine", "engine", "url"]

_DRIVER = "postgresql+psycopg"


def url(settings: DatabaseSettings, *, database: str | None = None) -> sa.URL:
    """Return the URL of Alfred's database, or of another on the same server."""
    return sa.URL.create(
        _DRIVER,
        username=settings.user,
        password=settings.password.reveal() or None,  # none at all: trust, or ~/.pgpass
        host=settings.host,
        port=settings.port,
        database=settings.name if database is None else database,
    )


def engine(settings: DatabaseSettings, *, database: str | None = None) -> sa.Engine:
    """Return a synchronous engine: for migrations, scripts and tests."""
    return sa.create_engine(url(settings, database=database), pool_pre_ping=True)


def async_engine(settings: DatabaseSettings, *, database: str | None = None) -> AsyncEngine:
    """Return the application's engine."""
    return create_async_engine(url(settings, database=database), pool_pre_ping=True)
