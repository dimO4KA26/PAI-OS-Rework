"""Tests for the scheduler's daily overdue-reminder creation."""
from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.migrations import run_migrations
from app.db.repositories.reminders import ReminderRepository
from app.db.repositories.users import UserRepository
from app.services.tasks import TaskService
from app.workers.scheduler import Scheduler


@pytest.fixture
async def session_and_user():
    """Temp SQLite DB with one owner user (same approach as test_services.py)."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name

    settings = app.config.get_settings()
    original_db_path = settings.DATABASE_PATH
    settings.DATABASE_PATH = Path(db_path)
    try:
        await init_db()
        from app.db.engine import get_engine

        await run_migrations(get_engine())
        async with get_session_factory()() as session:
            user = await UserRepository(session).get_or_create_user(
                telegram_id=12345, timezone="Europe/Chisinau"
            )
            await session.commit()
            yield session, user.id
    finally:
        await close_db()
        if os.path.exists(db_path):
            os.unlink(db_path)
        settings.DATABASE_PATH = original_db_path


async def _overdue_reminders(session, user_id: int) -> list:
    repo = ReminderRepository(session)
    rows = await repo.get_user_reminders(user_id, entity_type="task", limit=100)
    return [r for r in rows if "просрочен" in (r.message_text or "").lower()]


class TestOverdueReminderCadence:
    async def test_created_once_per_day_even_after_sent(self, session_and_user):
        session, user_id = session_and_user
        task = await TaskService(session).create_task(
            user_id=user_id,
            title="Позвонить маме",
            due_at=utcnow() - timedelta(hours=2),
            status="todo",
        )
        await session.flush()
        scheduler = Scheduler()

        assert await scheduler.create_overdue_reminders(session) == 1
        await session.flush()

        # Reminder is delivered within seconds -> status becomes "sent".
        reminders = await _overdue_reminders(session, user_id)
        assert len(reminders) == 1
        await ReminderRepository(session).mark_sent(reminders[0].id)
        await session.flush()

        # Next scheduler tick (and every restart) must not duplicate it.
        assert await scheduler.create_overdue_reminders(session) == 0
        reminders = await _overdue_reminders(session, user_id)
        assert len(reminders) == 1
        assert reminders[0].entity_id == task.id

    async def test_previous_day_reminder_does_not_block_today(self, session_and_user):
        session, user_id = session_and_user
        task = await TaskService(session).create_task(
            user_id=user_id,
            title="Позвонить папе",
            due_at=utcnow() - timedelta(days=2),
            status="todo",
        )
        await session.flush()

        repo = ReminderRepository(session)
        old = await repo.create_reminder(
            user_id=user_id,
            entity_type="task",
            entity_id=task.id,
            message_text="⚠️ Просрочено: Позвонить папе",
            scheduled_at=utcnow() - timedelta(days=2),
        )
        old.created_at = utcnow().replace(tzinfo=None) - timedelta(days=2)
        old.sent_at = utcnow().replace(tzinfo=None) - timedelta(days=2)
        await repo.mark_sent(old.id)
        await session.flush()

        # A new local day -> one fresh overdue reminder is allowed.
        assert await Scheduler().create_overdue_reminders(session) == 1
        assert len(await _overdue_reminders(session, user_id)) == 2

    async def test_completed_task_gets_no_overdue_reminder(self, session_and_user):
        session, user_id = session_and_user
        await TaskService(session).create_task(
            user_id=user_id,
            title="Уже сделано",
            due_at=utcnow() - timedelta(hours=3),
            status="done",
        )
        await session.flush()
        assert await Scheduler().create_overdue_reminders(session) == 0
        assert await _overdue_reminders(session, user_id) == []

    async def test_future_task_gets_no_overdue_reminder(self, session_and_user):
        session, user_id = session_and_user
        await TaskService(session).create_task(
            user_id=user_id,
            title="Ещё не пора",
            due_at=datetime.now(UTC) + timedelta(hours=3),
            status="todo",
        )
        await session.flush()
        assert await Scheduler().create_overdue_reminders(session) == 0
        assert await _overdue_reminders(session, user_id) == []
