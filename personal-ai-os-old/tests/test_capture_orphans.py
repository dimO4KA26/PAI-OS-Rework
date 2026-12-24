"""Regression tests for orphaned capture child rows and reused SQLite ids."""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import Capture, CaptureEntityLink, CaptureProcessingRun
from app.db.repositories.captures import (
    CaptureEntityLinkRepository,
    CaptureProcessingRunRepository,
    cleanup_orphaned_capture_children,
)
from app.db.repositories.users import UserRepository


@pytest.fixture
async def db_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_capture_dir = settings.CAPTURE_STORAGE_DIR
    original_backup = settings.BACKUP_DIR
    original_temp = settings.TEMP_ASSET_DIR

    settings.DATABASE_PATH = tmp_path / "orphans.db"
    settings.CAPTURE_STORAGE_DIR = tmp_path / "captures"
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.TEMP_ASSET_DIR = tmp_path / "tmp"

    await init_db()
    yield settings

    await close_db()
    settings.DATABASE_PATH = original_db
    settings.CAPTURE_STORAGE_DIR = original_capture_dir
    settings.BACKUP_DIR = original_backup
    settings.TEMP_ASSET_DIR = original_temp


async def _make_capture(session: AsyncSession, user_id: int, uuid: str) -> Capture:
    capture = Capture(
        user_id=user_id,
        uuid=uuid,
        source="text",
        status="pending",
        captured_at=utcnow(),
    )
    session.add(capture)
    await session.flush()
    return capture


async def _seed_children(session: AsyncSession, capture_id: int) -> None:
    session.add(
        CaptureEntityLink(
            capture_id=capture_id,
            entity_type="task",
            entity_id=1,
            confidence=0.9,
        )
    )
    session.add(
        CaptureProcessingRun(
            capture_id=capture_id,
            run_number=1,
            stage="extract",
            status="completed",
        )
    )
    await session.flush()


class TestForeignKeysPerConnection:
    async def test_foreign_keys_enabled_on_every_connection(self, db_env):
        factory = get_session_factory()
        for _ in range(2):  # NullPool opens a fresh connection each time
            async with factory() as session:
                value = (await session.execute(text("PRAGMA foreign_keys"))).scalar()
                assert value == 1

    async def test_bulk_capture_delete_cascades_children(self, db_env):
        factory = get_session_factory()
        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(101, timezone="Europe/Chisinau")
            capture = await _make_capture(session, user.id, "cascade-uuid")
            capture_id = capture.id
            await _seed_children(session, capture_id)
            # Bulk delete bypasses ORM relationship cascade: only DB FK does the work.
            await session.execute(delete(Capture).where(Capture.id == capture_id))

        async with factory() as session:
            links = (
                await session.execute(
                    select(func.count()).select_from(CaptureEntityLink).where(
                        CaptureEntityLink.capture_id == capture_id
                    )
                )
            ).scalar_one()
            runs = (
                await session.execute(
                    select(func.count()).select_from(CaptureProcessingRun).where(
                        CaptureProcessingRun.capture_id == capture_id
                    )
                )
            ).scalar_one()
            assert links == 0
            assert runs == 0


class TestOrphanCleanup:
    async def test_cleanup_removes_only_orphaned_children(self, db_env):
        db_path = str(db_env.DATABASE_PATH)
        factory = get_session_factory()
        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(102, timezone="Europe/Chisinau")
            orphan_capture = await _make_capture(session, user.id, "orphan-capture")
            live_capture = await _make_capture(session, user.id, "live-capture")
            orphan_id = orphan_capture.id
            live_id = live_capture.id
            await _seed_children(session, orphan_id)
            await _seed_children(session, live_id)

        # Simulate a raw external SQL delete (foreign_keys OFF by default in sqlite3)
        # which leaves orphaned child rows behind right before id 1 is reused.
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM captures WHERE id = ?", (orphan_id,))
            conn.commit()
        finally:
            conn.close()

        async with factory() as session:
            removed_links, removed_runs = await cleanup_orphaned_capture_children(session)
            assert (removed_links, removed_runs) == (1, 1)

        async with factory() as session:
            assert (
                await session.execute(select(func.count()).select_from(CaptureEntityLink))
            ).scalar_one() == 1
            assert (
                await session.execute(select(func.count()).select_from(CaptureProcessingRun))
            ).scalar_one() == 1
            remaining = (
                await session.execute(select(CaptureEntityLink.capture_id))
            ).scalars().all()
            assert remaining == [live_id]

        # Running cleanup again is a no-op.
        async with factory() as session:
            assert (await cleanup_orphaned_capture_children(session)) == (0, 0)

    async def test_reused_capture_id_after_orphan_cleanup_processes_children(self, db_env):
        """A new capture reusing an id works once orphans are removed."""
        db_path = str(db_env.DATABASE_PATH)
        factory = get_session_factory()
        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(103, timezone="Europe/Chisinau")
            old_capture = await _make_capture(session, user.id, "old-uuid")
            old_id = old_capture.id
            await _seed_children(session, old_id)

        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM captures WHERE id = ?", (old_id,))
            conn.commit()
        finally:
            conn.close()

        async with factory() as session:
            await cleanup_orphaned_capture_children(session)

        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(103, timezone="Europe/Chisinau")
            new_capture = await _make_capture(session, user.id, "new-uuid")
            assert new_capture.id == old_id  # SQLite reused max(id)+1
            links = CaptureEntityLinkRepository(session)
            link = await links.create_link(new_capture.id, "task", 2, 0.95)
            assert link.id is not None
            runs = CaptureProcessingRunRepository(session)
            run = await runs.create_run(new_capture.id, 1, "extract")
            assert run.id is not None


class TestIdempotentChildren:
    async def test_create_link_is_idempotent(self, db_env):
        factory = get_session_factory()
        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(104, timezone="Europe/Chisinau")
            capture = await _make_capture(session, user.id, "link-idem-uuid")
            repo = CaptureEntityLinkRepository(session)
            first = await repo.create_link(capture.id, "task", 5, 0.9)
            second = await repo.create_link(capture.id, "task", 5, 0.8)
            assert first.id == second.id
            count = (
                await session.execute(
                    select(func.count()).select_from(CaptureEntityLink).where(
                        CaptureEntityLink.capture_id == capture.id
                    )
                )
            ).scalar_one()
            assert count == 1

    async def test_create_run_reuses_existing_same_number(self, db_env):
        factory = get_session_factory()
        async with factory() as session:
            user = await UserRepository(session).get_or_create_user(105, timezone="Europe/Chisinau")
            capture = await _make_capture(session, user.id, "run-idem-uuid")
            repo = CaptureProcessingRunRepository(session)
            first = await repo.create_run(capture.id, 1, "extract", "completed")
            second = await repo.create_run(capture.id, 1, "validate", "started")
            assert first.id == second.id
            assert second.stage == "validate"
            assert second.status == "started"
            count = (
                await session.execute(
                    select(func.count()).select_from(CaptureProcessingRun).where(
                        CaptureProcessingRun.capture_id == capture.id
                    )
                )
            ).scalar_one()
            assert count == 1
            assert await repo.get_next_run_number(capture.id) == 2
