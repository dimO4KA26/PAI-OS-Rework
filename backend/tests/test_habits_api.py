"""Habits: CRUD, check-ins, calendar heatmap, notes and user isolation."""

from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.time import local_today
from app.db import HabitNote, session_scope
from app.db.repositories import HabitRepository, UserRepository
from app.main import create_app
from app.services.habits import HabitNotFoundError, HabitService


def make_app(database):
    return create_app(Settings(telegram_bot_token="bot-token", owner_telegram_id=123), database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


@pytest.mark.asyncio
async def test_habit_service_checkin_toggle_and_calendar(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = HabitService(session)
        read = await service.create_habit(owner.id, "Читать")
        sport = await service.create_habit(owner.id, "Спорт")
        await service.set_checkin(read.id, owner.id, date(2026, 12, 1), True)
        await service.set_checkin(sport.id, owner.id, date(2026, 12, 1), True)
        await service.set_checkin(read.id, owner.id, date(2026, 12, 2), True)
        await service.set_checkin(sport.id, owner.id, date(2026, 12, 2), False)

        calendar = await service.calendar(owner.id, "2026-12")
        assert calendar["month"] == "2026-12"
        assert calendar["total_active"] == 2
        assert len(calendar["days"]) == 31
        by_date = {day["date"]: day for day in calendar["days"]}
        assert by_date["2026-12-01"] == {
            "date": "2026-12-01",
            "completed": 2,
            "total": 2,
            "percent": 100.0,
        }
        assert by_date["2026-12-02"]["completed"] == 1
        assert by_date["2026-12-02"]["percent"] == 50.0
        assert by_date["2026-12-03"]["completed"] == 0

        toggled = await service.toggle_checkin(read.id, owner.id, date(2026, 12, 2))
        assert toggled.completed is False
        toggled_back = await service.toggle_checkin(read.id, owner.id, date(2026, 12, 2))
        assert toggled_back.completed is True
        assert await service.delete_checkin(read.id, owner.id, date(2026, 12, 2))
        assert (
            await HabitRepository(session).get_checkin(read.id, owner.id, date(2026, 12, 2))
            is None
        )


@pytest.mark.asyncio
async def test_habit_notes_real_fk_and_isolation(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        service = HabitService(session)
        habit = await service.create_habit(owner.id, "Медитация")
        note = await service.add_note(habit.id, owner.id, "Утром легче", date(2026, 12, 24))
        assert note.habit_id == habit.id
        stored = await session.scalar(select(HabitNote).where(HabitNote.id == note.id))
        assert stored is not None and stored.note == "Утром легче"

        with pytest.raises(HabitNotFoundError):
            await service.add_note(habit.id, other.id, "чужая заметка")
        with pytest.raises(HabitNotFoundError):
            await service.list_notes(habit.id, other.id)
        with pytest.raises(HabitNotFoundError):
            await service.set_checkin(habit.id, other.id, date(2026, 12, 24), True)
        assert await HabitRepository(session).get(habit.id, other.id) is None
        assert await HabitRepository(session).get_note(note.id, habit.id, other.id) is None

        updated = await service.update_note(
            habit.id,
            note.id,
            owner.id,
            fields={"note": "Вечером лучше"},
            provided={"note"},
        )
        assert updated.note == "Вечером лучше"
        await service.delete_note(habit.id, note.id, owner.id)
        assert await service.list_notes(habit.id, owner.id) == []


@pytest.mark.asyncio
async def test_archive_habit_keeps_history_but_leaves_active_list(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = HabitService(session)
        habit = await service.create_habit(owner.id, "Старая привычка")
        await service.set_checkin(habit.id, owner.id, date(2026, 12, 5), True)
        archived = await service.archive_habit(habit.id, owner.id)
        assert archived.is_active is False
        assert await service.list_habits(owner.id, active_only=True) == []
        still_there = await service.get_habit(habit.id, owner.id)
        assert still_there.id == habit.id
        calendar = await service.calendar(owner.id, "2026-12")
        assert calendar["total_active"] == 0


@pytest.mark.asyncio
async def test_calendar_ignores_archived_habits_no_percent_over_100(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = HabitService(session)
        keep = await service.create_habit(owner.id, "Активная")
        drop = await service.create_habit(owner.id, "Архивная")
        # Day 1: both done. Day 2: only the soon-to-be-archived one. Day 3: only active.
        for habit in (keep, drop):
            await service.set_checkin(habit.id, owner.id, date(2026, 12, 1), True)
        await service.set_checkin(drop.id, owner.id, date(2026, 12, 2), True)
        await service.set_checkin(keep.id, owner.id, date(2026, 12, 3), True)

        await service.archive_habit(drop.id, owner.id)

        calendar = await service.calendar(owner.id, "2026-12")
        assert calendar["total_active"] == 1
        by_date = {day["date"]: day for day in calendar["days"]}
        assert by_date["2026-12-01"] == {
            "date": "2026-12-01",
            "completed": 1,
            "total": 1,
            "percent": 100.0,
        }
        assert by_date["2026-12-02"]["completed"] == 0
        assert by_date["2026-12-02"]["percent"] == 0.0
        assert by_date["2026-12-03"]["completed"] == 1
        assert all(day["percent"] <= 100 for day in calendar["days"])


@pytest.mark.asyncio
async def test_habits_api_crud_checkin_calendar_notes(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/habits")).status_code == 401
        assert (await client.get("/api/v1/habits/calendar", headers=headers)).status_code == 200

        first = await client.post("/api/v1/habits", json={"name": "Читать"}, headers=headers)
        assert first.status_code == 201
        first_id = first.json()["id"]
        second = await client.post("/api/v1/habits", json={"name": "Спорт"}, headers=headers)
        second_id = second.json()["id"]

        patched = await client.patch(
            f"/api/v1/habits/{first_id}", json={"description": "20 минут"}, headers=headers
        )
        assert patched.status_code == 200 and patched.json()["description"] == "20 минут"

        today = local_today().isoformat()
        toggled_on = await client.post(
            f"/api/v1/habits/{first_id}/checkin", json={"date": today}, headers=headers
        )
        assert toggled_on.status_code == 200 and toggled_on.json()["completed"] is True
        habit_now = await client.get(f"/api/v1/habits/{first_id}", headers=headers)
        assert habit_now.json()["done_today"] is True
        toggled_off = await client.post(
            f"/api/v1/habits/{first_id}/checkin", json={"date": today}, headers=headers
        )
        assert toggled_off.json()["completed"] is False

        explicit = await client.post(
            f"/api/v1/habits/{first_id}/checkins",
            json={"date": "2026-12-05", "completed": True},
            headers=headers,
        )
        assert explicit.status_code == 201 and explicit.json()["completed"] is True
        await client.post(
            f"/api/v1/habits/{second_id}/checkins",
            json={"date": "2026-12-05", "completed": True},
            headers=headers,
        )
        await client.post(
            f"/api/v1/habits/{first_id}/checkins",
            json={"date": "2026-12-06", "completed": True},
            headers=headers,
        )

        calendar = await client.get("/api/v1/habits/calendar?month=2026-12", headers=headers)
        assert calendar.status_code == 200
        payload = calendar.json()
        assert payload["total_active"] == 2
        by_date = {day["date"]: day for day in payload["days"]}
        assert by_date["2026-12-05"]["completed"] == 2
        assert by_date["2026-12-06"]["completed"] == 1
        assert by_date["2026-12-06"]["percent"] == 50.0
        bad_month = await client.get("/api/v1/habits/calendar?month=2026-13", headers=headers)
        assert bad_month.status_code == 422
        wrong_month = await client.get("/api/v1/habits/calendar?month=bad", headers=headers)
        assert wrong_month.status_code == 422

        note = await client.post(
            f"/api/v1/habits/{first_id}/notes",
            json={"content": "Хорошо зашло", "date": "2026-12-06"},
            headers=headers,
        )
        assert note.status_code == 201 and note.json()["note"] == "Хорошо зашло"
        assert note.json()["habit_id"] == first_id
        notes = await client.get(f"/api/v1/habits/{first_id}/notes", headers=headers)
        assert [n["note"] for n in notes.json()] == ["Хорошо зашло"]

        updated_note = await client.patch(
            f"/api/v1/habits/{first_id}/notes/{note.json()['id']}",
            json={"note": "Ещё лучше"},
            headers=headers,
        )
        assert updated_note.status_code == 200 and updated_note.json()["note"] == "Ещё лучше"

        missing = await client.get("/api/v1/habits/999999", headers=headers)
        assert missing.status_code == 404
        missing_note = await client.post(
            "/api/v1/habits/999999/notes", json={"note": "x"}, headers=headers
        )
        assert missing_note.status_code == 404

        deleted = await client.delete(f"/api/v1/habits/{second_id}", headers=headers)
        assert deleted.status_code == 204
        active = await client.get("/api/v1/habits?active_only=true", headers=headers)
        assert [h["id"] for h in active.json()] == [first_id]
        archived = await client.get(f"/api/v1/habits/{second_id}", headers=headers)
        assert archived.json()["is_active"] is False
