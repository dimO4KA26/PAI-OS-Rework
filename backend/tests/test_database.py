"""Database, repositories, UTC dates and FTS behavior."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.time import UTC
from app.db import Entry, HabitNote, session_scope
from app.db.repositories import (
    DeviceRepository,
    EntryRepository,
    HabitRepository,
    TaskRepository,
    UserRepository,
)


@pytest.mark.asyncio
async def test_session_scope_commits_and_rolls_back(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        user_id = user.id
    async with session_scope(database) as session:
        assert (await UserRepository(session).get(user_id)).telegram_id == 123
    with pytest.raises(RuntimeError):
        async with session_scope(database) as session:
            await UserRepository(session).get_or_create(456)
            raise RuntimeError("rollback")
    async with session_scope(database) as session:
        assert await UserRepository(session).get_by_telegram_id(456) is None


@pytest.mark.asyncio
async def test_devices_allow_multiple_null_hashes_but_not_duplicate_hashes(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        repository = DeviceRepository(session)
        first = await repository.register(user.id, "iPhone")
        second = await repository.register(user.id, "Windows")
        assert first.token_hash is None and second.token_hash is None
        assert first.id != second.id
        token = await repository.issue_token(first)
        assert first.token_hash is not None and first.token_hash != token
        assert await repository.get_by_token(token) is first
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await repository.register(user.id, "Duplicate", token=token)


@pytest.mark.asyncio
async def test_utc_datetime_round_trip(database):
    local = datetime(2026, 12, 24, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        task = await TaskRepository(session).create(user.id, "Task", due_at=local)
        task_id = task.id
    async with session_scope(database) as session:
        task = await session.get(type(task), task_id)
        assert task.due_at == datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
        assert task.due_at.tzinfo is UTC
        assert task.created_at.tzinfo is UTC
        raw = await session.scalar(text("SELECT due_at FROM tasks WHERE id=:id"), {"id": task_id})
        assert raw.endswith("+00:00")


@pytest.mark.asyncio
async def test_fts_filters_owner_and_deleted_before_limit(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        entries = EntryRepository(session)
        for index in range(4):
            await entries.create(other.id, title=f"needle other {index}")
        deleted = await entries.create(owner.id, title="needle deleted")
        await entries.soft_delete(deleted.id, owner.id)
        visible = await entries.create(owner.id, title="needle visible", summary="summary")
        visible_id = visible.id
    async with session_scope(database) as session:
        found = await EntryRepository(session).search(owner.id, "needle", limit=1)
        assert [entry.id for entry in found] == [visible_id]
        assert await EntryRepository(session).get(deleted.id, owner.id) is None
        assert await EntryRepository(session).get(visible_id, other.id) is None
        visible = await session.get(Entry, visible_id)
        visible.title = "updated title"
        await session.flush()
        assert await EntryRepository(session).search(owner.id, "needle") == []
        assert [
            entry.id for entry in await EntryRepository(session).search(owner.id, "updated")
        ] == [visible_id]


@pytest.mark.asyncio
async def test_habit_note_has_real_foreign_key(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        habit = await HabitRepository(session).create(user.id, "Read")
        note = await HabitRepository(session).add_note(habit.id, user.id, "Done")
        assert note.habit_id == habit.id
        assert await session.scalar(select(HabitNote).where(HabitNote.id == note.id)) is note
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(HabitNote(user_id=user.id, habit_id=9999, note="invalid"))
                await session.flush()


@pytest.mark.asyncio
async def test_wal_and_partial_unique_index(database):
    async with session_scope(database) as session:
        mode = await session.scalar(text("PRAGMA journal_mode"))
        assert mode == "wal"
        indexes = (await session.execute(text("PRAGMA index_list(devices)"))).all()
        assert any(
            row[1] == "uq_devices_token_hash" and row[2] == 1 and row[4] == 1 for row in indexes
        )
        fks = (await session.execute(text("PRAGMA foreign_key_list(habit_notes)"))).all()
        assert any(row[2] == "habits" and row[3] == "habit_id" and row[4] == "id" for row in fks)
