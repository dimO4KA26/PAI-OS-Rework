"""Async SQLite engine and explicit transaction scope."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import PROJECT_ROOT, get_settings


def resolve_database_url(url: str | URL) -> URL:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        raise ValueError("Only SQLite is supported")
    if parsed.drivername == "sqlite":
        parsed = parsed.set(drivername="sqlite+aiosqlite")
    if parsed.drivername != "sqlite+aiosqlite":
        raise ValueError("SQLite must use the aiosqlite async driver")
    database = parsed.database
    if database and database not in {":memory:"} and not database.startswith("file:"):
        path = Path(database)
        if not path.is_absolute():
            parsed = parsed.set(database=str(PROJECT_ROOT / path))
    return parsed


def database_path(url: str | URL) -> Path | None:
    parsed = resolve_database_url(url)
    if not parsed.database or parsed.database == ":memory:" or parsed.database.startswith("file:"):
        return None
    return Path(parsed.database)


async def ensure_database_directory(url: str | URL) -> None:
    path = database_path(url)
    if path:
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)


def create_engine(url: str | URL, *, echo: bool = False) -> AsyncEngine:
    parsed = resolve_database_url(url)
    engine = create_async_engine(
        parsed,
        echo=echo,
        pool_pre_ping=True,
        connect_args={"timeout": 30, "check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def configure_sqlite(dbapi_connection: object, connection_record: object) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
        finally:
            cursor.close()

    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@lru_cache(maxsize=1)
def get_default_engine() -> AsyncEngine:
    return create_engine(get_settings().database_url)


@asynccontextmanager
async def session_scope(
    factory: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncIterator[AsyncSession]:
    if factory is None:
        await ensure_database_directory(get_settings().database_url)
        factory = create_session_factory(get_default_engine())
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
