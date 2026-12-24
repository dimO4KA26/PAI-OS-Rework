"""Async SQLite engine with WAL mode, PRAGMA tuning, and backup helper."""
from __future__ import annotations

import contextlib
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import get_settings

settings = get_settings()


def _sqlite_path() -> str:
    """Resolve SQLite file path from settings or default."""
    # Build database URL from DATABASE_PATH
    db_path = settings.DATABASE_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return str(db_path.resolve())


def create_engine() -> AsyncEngine:
    """Create async SQLite engine with optimized PRAGMA settings."""
    db_path = _sqlite_path()
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=settings.database_echo,
        future=True,
        poolclass=NullPool,  # SQLite doesn't benefit from pooling
        connect_args={
            "check_same_thread": False,
            "timeout": 30,
        },
    )

    # PRAGMA foreign_keys is per-connection in SQLite and NullPool opens new
    # connections on every checkout, so enforce it on every connection (needed
    # for ON DELETE CASCADE on capture_entity_links / capture_processing_runs).
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON;")
        finally:
            cursor.close()

    return engine


class AutoCommitSession(AsyncSession):
    """AsyncSession that commits on a clean context-manager exit and rolls back on error."""

    async def __aexit__(self, exc_type, exc_value, traceback):  # type: ignore[override]
        try:
            if exc_type is None:
                await self.commit()
            else:
                await self.rollback()
        except Exception:
            await self.rollback()
            raise
        finally:
            await self.close()
        return False


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create session factory with expire_on_commit=False for async patterns."""
    return async_sessionmaker(
        engine,
        class_=AutoCommitSession,
        expire_on_commit=False,
        autoflush=False,
    )


# Global engine/session factory (initialized in main.py lifespan)
_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine | None:
    """Get the global engine instance."""
    return _engine


async def init_db() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Initialize database engine, run PRAGMA optimizations and apply migrations."""
    global _engine, _session_factory
    if _engine is not None and _session_factory is not None:
        return _engine, _session_factory
    _engine = create_engine()
    _session_factory = create_session_factory(_engine)

    # Apply PRAGMA settings on first connection
    async with _engine.begin() as conn:
        await conn.exec_driver_sql("PRAGMA journal_mode = WAL;")
        await conn.exec_driver_sql("PRAGMA foreign_keys = ON;")
        # ~4 MB cache (negative = KB)
        await conn.exec_driver_sql("PRAGMA cache_size = -4000;")
        await conn.exec_driver_sql("PRAGMA busy_timeout = 5000;")
        await conn.exec_driver_sql("PRAGMA synchronous = NORMAL;")
        await conn.exec_driver_sql("PRAGMA temp_store = MEMORY;")

    # Create tables and apply schema migrations (safe to run repeatedly)
    from app.db.migrations import run_migrations

    await run_migrations(_engine)

    return _engine, _session_factory


async def close_db() -> None:
    """Close database engine."""
    global _engine, _session_factory
    if _engine:
        await _engine.dispose()
        _engine = None
        _session_factory = None


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Get the global session factory (must be initialized first)."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _session_factory


@contextlib.asynccontextmanager
async def session_scope() -> AsyncSession:
    """Provide a transactional scope around a series of operations."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def backup_database(backup_path: str | Path) -> None:
    """
    Create a consistent SQLite backup using the online backup API.
    Safe to call while the database is in use (readers/writers continue).
    """
    db_path = _sqlite_path()
    dest = Path(backup_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Use synchronous sqlite3 for backup (aiosqlite doesn't expose backup API directly)
    import sqlite3

    def _backup() -> None:
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()

    # Run in thread pool to not block event loop
    import asyncio

    await asyncio.to_thread(_backup)


async def vacuum_database() -> None:
    """Run VACUUM to reclaim space (call during low-traffic window)."""
    engine = get_session_factory().bind
    if not isinstance(engine, AsyncEngine):
        raise TypeError("Engine not available or not an AsyncEngine")
    async with engine.begin() as conn:
        await conn.exec_driver_sql("VACUUM;")