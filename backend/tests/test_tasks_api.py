"""Tasks: Plan tabs, Chisinau day boundaries, reminders, API and isolation."""

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.ai import AIResponse, AIRole
from app.core.config import Settings
from app.core.time import UTC, local_today, start_of_local_day
from app.db import Reminder, Task, session_scope
from app.db.repositories import CaptureRepository, UserRepository
from app.main import create_app
from app.services.captures import CLASSIFICATION_PROMPT, CaptureProcessor
from app.services.tasks import TaskNotFoundError, TaskService

WINTER_NOW = datetime(2026, 12, 23, 23, 0, tzinfo=UTC)  # 2026-12-24 01:00 Europe/Chisinau
WINTER_START = datetime(2026, 12, 23, 22, 0, tzinfo=UTC)  # midnight local, UTC+2
SUMMER_NOW = datetime(2026, 6, 30, 22, 0, tzinfo=UTC)  # 2026-07-01 01:00 local, UTC+3
SUMMER_START = datetime(2026, 6, 30, 21, 0, tzinfo=UTC)  # midnight local, UTC+3


def make_app(database, **overrides):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123, **overrides)
    return create_app(settings, database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


async def two_users(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        return owner.id, other.id


async def reminders_for(session, task_id):
    rows = await session.scalars(
        select(Reminder).where(Reminder.task_id == task_id).order_by(Reminder.id)
    )
    return list(rows.all())


@pytest.mark.asyncio
async def test_chisinau_day_boundaries_winter_and_summer(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        before_start = WINTER_START - timedelta(seconds=1)
        at_start = WINTER_START
        just_after_start = WINTER_START + timedelta(minutes=30)
        await service.create_task(owner.id, "before", due_at=before_start)
        await service.create_task(owner.id, "at start", due_at=at_start)
        await service.create_task(owner.id, "after start", due_at=just_after_start)
        await service.create_task(owner.id, "someday task")
        summer_before = SUMMER_START - timedelta(seconds=1)
        summer_at = SUMMER_START
        await service.create_task(owner.id, "summer before", due_at=summer_before)
        await service.create_task(owner.id, "summer at", due_at=summer_at)

        winter_overdue = await service.list_by_tab(owner.id, "overdue", now=WINTER_NOW)
        # By December both summer tasks are long overdue too.
        assert {t.title for t in winter_overdue} == {"before", "summer before", "summer at"}
        assert [t.title for t in winter_overdue] == ["summer before", "summer at", "before"]

        summer_overdue = await service.list_by_tab(owner.id, "overdue", now=SUMMER_NOW)
        assert [t.title for t in summer_overdue] == ["summer before"]

        someday = await service.list_by_tab(owner.id, "someday", now=WINTER_NOW)
        assert [t.title for t in someday] == ["someday task"]
        assert "someday task" not in [t.title for t in winter_overdue + summer_overdue]

        active = await service.list_by_tab(owner.id, "active", now=WINTER_NOW)
        active_titles = [t.title for t in active]
        assert "someday task" not in active_titles
        assert "at start" in active_titles


@pytest.mark.asyncio
async def test_active_sorted_by_created_at_desc_then_id_desc(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        first = await service.create_task(owner.id, "first", due_at=WINTER_START)
        second = await service.create_task(owner.id, "second", due_at=WINTER_START)
        third = await service.create_task(owner.id, "third", due_at=WINTER_START)
        base = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
        for task, minutes in ((first, 1), (second, 3), (third, 2)):
            row = await session.get(Task, task.id)
            row.created_at = base + timedelta(minutes=minutes)
        await session.flush()
        active = await service.list_by_tab(owner.id, "active", now=WINTER_NOW)
        assert [t.title for t in active] == ["second", "third", "first"]


@pytest.mark.asyncio
async def test_done_and_reopen_and_someday_never_overdue(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        task = await service.create_task(
            owner.id, "old", due_at=WINTER_START - timedelta(days=2)
        )
        someday = await service.create_task(owner.id, "later")
        assert [t.id for t in await service.list_by_tab(owner.id, "overdue", now=WINTER_NOW)] == [
            task.id
        ]
        await service.complete_task(task.id, owner.id, now=WINTER_NOW)
        assert await service.list_by_tab(owner.id, "overdue", now=WINTER_NOW) == []
        assert [t.id for t in await service.list_by_tab(owner.id, "done", now=WINTER_NOW)] == [
            task.id
        ]
        reopened = await service.reopen_task(task.id, owner.id, now=WINTER_NOW)
        assert reopened.status != "done" and reopened.completed_at is None
        assert [t.id for t in await service.list_by_tab(owner.id, "overdue", now=WINTER_NOW)] == [
            task.id
        ]
        assert [t.id for t in await service.list_by_tab(owner.id, "someday", now=WINTER_NOW)] == [
            someday.id
        ]


@pytest.mark.asyncio
async def test_reopen_past_due_creates_no_pending_reminder(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        past_due = WINTER_START - timedelta(hours=2)
        future_due = WINTER_START + timedelta(days=2)
        overdue_task = await service.create_task(owner.id, "overdue", due_at=past_due)
        future_task = await service.create_task(owner.id, "future", due_at=future_due)

        for task in (overdue_task, future_task):
            await service.complete_task(task.id, owner.id, now=WINTER_NOW)
            assert [r for r in await reminders_for(session, task.id) if r.status == "pending"] == []

        reopened = await service.reopen_task(overdue_task.id, owner.id, now=WINTER_NOW)
        assert reopened.due_at == past_due
        reminders = await reminders_for(session, overdue_task.id)
        assert [r for r in reminders if r.status == "pending"] == []

        await service.reopen_task(future_task.id, owner.id, now=WINTER_NOW)
        pending = [r for r in await reminders_for(session, future_task.id) if r.status == "pending"]
        assert len(pending) == 1 and pending[0].remind_at == future_due


@pytest.mark.asyncio
async def test_reschedule_cancels_old_pending_reminders(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        new_due = WINTER_START + timedelta(days=3)
        task = await service.create_task(owner.id, "task", due_at=WINTER_START)
        sent = await service.session.scalar(
            select(Reminder).where(Reminder.task_id == task.id)
        )
        sent.status = "sent"
        extra = Reminder(task_id=task.id, remind_at=WINTER_START, status="pending")
        service.session.add(extra)
        await service.session.flush()
        sent_id, extra_id = sent.id, extra.id

        updated = await service.reschedule_task(
            task.id, owner.id, due_at=new_due, now=WINTER_NOW
        )
        assert updated.due_at == new_due
        assert updated.due_source == "manual"

        reminders = await reminders_for(service.session, task.id)
        by_id = {r.id: r for r in reminders}
        assert by_id[extra_id].status == "cancelled"
        assert by_id[extra_id].cancelled_at is not None
        assert by_id[sent_id].status == "sent"  # already sent stays untouched
        pending = [r for r in reminders if r.status == "pending"]
        assert len(pending) == 1 and pending[0].remind_at == new_due

        # Reschedule to null -> someday, old pending cancelled, no new reminder.
        moved = await service.reschedule_task(task.id, owner.id, due_at=None, now=WINTER_NOW)
        assert moved.due_at is None
        reminders = await reminders_for(service.session, task.id)
        assert [r for r in reminders if r.status == "pending"] == []
        assert [t.id for t in await service.list_by_tab(owner.id, "someday", now=WINTER_NOW)] == [
            task.id
        ]


@pytest.mark.asyncio
async def test_patch_due_at_to_null_and_complete_cancels_reminders(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TaskService(session)
        task = await service.create_task(owner.id, "task", due_at=WINTER_START)
        await service.update_task(
            task.id,
            owner.id,
            fields={"due_at": None},
            provided={"due_at"},
            now=WINTER_NOW,
        )
        reminders = await reminders_for(service.session, task.id)
        assert reminders and all(r.status == "cancelled" for r in reminders)

        second = await service.create_task(owner.id, "task2", due_at=WINTER_START)
        await service.complete_task(second.id, owner.id, now=WINTER_NOW)
        reminders = await reminders_for(service.session, second.id)
        assert reminders and all(r.status == "cancelled" for r in reminders)


@pytest.mark.asyncio
async def test_task_isolation_by_user_id(database):
    owner_id, other_id = await two_users(database)
    async with session_scope(database) as session:
        service = TaskService(session)
        task = await service.create_task(owner_id, "mine", due_at=WINTER_START)
        task_id = task.id
        for tab in ("active", "someday", "done", "overdue"):
            assert await service.list_by_tab(other_id, tab, now=WINTER_NOW) == []
        with pytest.raises(TaskNotFoundError):
            await service.get_task(task_id, other_id)
        with pytest.raises(TaskNotFoundError):
            await service.reschedule_task(task_id, other_id, due_at=None, now=WINTER_NOW)
        with pytest.raises(TaskNotFoundError):
            await service.complete_task(task_id, other_id)
        unchanged = await service.get_task(task_id, owner_id)
        assert unchanged.due_at == WINTER_START and unchanged.status != "done"


@pytest.mark.asyncio
async def test_tasks_api_crud_tabs_and_auth(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    today = local_today()
    day_start = start_of_local_day(today)
    overdue_due = (day_start - timedelta(hours=1)).isoformat()
    today_due = (day_start + timedelta(hours=5)).isoformat()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/tasks")).status_code == 401

        created = await client.post(
            "/api/v1/tasks",
            json={"title": "Old task", "due_at": overdue_due},
            headers=headers,
        )
        assert created.status_code == 201
        old_id = created.json()["id"]
        assert created.json()["due_source"] == "manual"

        someday = await client.post("/api/v1/tasks", json={"title": "Read later"}, headers=headers)
        assert someday.status_code == 201
        someday_id = someday.json()["id"]
        assert someday.json()["due_at"] is None

        active = await client.get("/api/v1/tasks?tab=active", headers=headers)
        overdue = await client.get("/api/v1/tasks?tab=overdue", headers=headers)
        someday_list = await client.get("/api/v1/tasks?tab=someday", headers=headers)
        assert [t["id"] for t in overdue.json()] == [old_id]
        assert [t["id"] for t in someday_list.json()] == [someday_id]
        assert old_id in [t["id"] for t in active.json()]
        assert someday_id not in [t["id"] for t in active.json()]

        completed = await client.post(f"/api/v1/tasks/{old_id}/complete", headers=headers)
        assert completed.status_code == 200 and completed.json()["status"] == "done"
        done = await client.get("/api/v1/tasks?tab=done", headers=headers)
        assert [t["id"] for t in done.json()] == [old_id]

        reopened = await client.post(f"/api/v1/tasks/{old_id}/reopen", headers=headers)
        assert reopened.status_code == 200 and reopened.json()["status"] != "done"

        patched = await client.patch(
            f"/api/v1/tasks/{old_id}", json={"due_at": None}, headers=headers
        )
        assert patched.status_code == 200 and patched.json()["due_at"] is None
        someday_after = await client.get("/api/v1/tasks?tab=someday", headers=headers)
        assert old_id in [t["id"] for t in someday_after.json()]

        rescheduled = await client.post(
            f"/api/v1/tasks/{someday_id}/reschedule",
            json={"due_at": today_due, "due_source": "manual"},
            headers=headers,
        )
        assert rescheduled.status_code == 200
        assert rescheduled.json()["due_at"] is not None
        assert rescheduled.json()["due_source"] == "manual"

        deleted = await client.delete(f"/api/v1/tasks/{someday_id}", headers=headers)
        assert deleted.status_code == 204
        assert (await client.get(f"/api/v1/tasks/{someday_id}", headers=headers)).status_code == 404
        assert (await client.get("/api/v1/tasks?tab=bogus", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_tasks_api_rejects_blank_titles(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for blank in ("   ", "\t\n "):
            response = await client.post("/api/v1/tasks", json={"title": blank}, headers=headers)
            assert response.status_code == 422
        assert (await client.get("/api/v1/tasks?tab=active", headers=headers)).json() == []

        created = await client.post(
            "/api/v1/tasks", json={"title": "  Нормальная задача  "}, headers=headers
        )
        assert created.status_code == 201
        assert created.json()["title"] == "Нормальная задача"
        task_id = created.json()["id"]

        blank_patch = await client.patch(
            f"/api/v1/tasks/{task_id}", json={"title": "   "}, headers=headers
        )
        assert blank_patch.status_code == 422
        unchanged = await client.get(f"/api/v1/tasks/{task_id}", headers=headers)
        assert unchanged.json()["title"] == "Нормальная задача"

        trimmed_patch = await client.patch(
            f"/api/v1/tasks/{task_id}", json={"title": "  Новое название "}, headers=headers
        )
        assert trimmed_patch.status_code == 200
        assert trimmed_patch.json()["title"] == "Новое название"


class TaskClassificationRouter:
    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    async def text(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return AIResponse(json.dumps(self.payload), "gemini-test", "text-test", AIRole.text)


@pytest.mark.asyncio
async def test_classification_prompt_and_ai_due_source(database):
    assert "почитать позже" in CLASSIFICATION_PROMPT
    assert "Чем заняться" in CLASSIFICATION_PROMPT
    assert "due_source" in CLASSIFICATION_PROMPT

    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        capture = await CaptureRepository(session).create(
            owner.id, "text", {"text": "Срочно отправь отчёт завтра утром"}
        )
        capture_id = capture.id
    router = TaskClassificationRouter(
        {
            "kind": "task",
            "title": "Отчёт",
            "summary": "",
            "due_at": "2026-12-25T09:00:00+02:00",
            "due_source": "ai",
        }
    )
    async with session_scope(database) as session:
        capture = await session.get(type(capture), capture_id)
        result = await CaptureProcessor(router).process(capture, session)
        task = await session.get(Task, result["task_id"])
        assert task.due_source == "ai"
        assert task.due_at == datetime(2026, 12, 25, 7, 0, tzinfo=UTC)
    assert "Europe/Chisinau" in router.prompts[0]


class AutoDueRouter:
    """Fake text router returning a classification-shaped JSON payload."""

    def __init__(self, payload, *, unavailable=False):
        self.payload = payload
        self.unavailable = unavailable
        self.prompts = []

    async def text(self, prompt, **kwargs):
        from app.ai import AIConfigurationError

        if self.unavailable:
            raise AIConfigurationError("No AI provider configured")
        self.prompts.append(prompt)
        return AIResponse(json.dumps(self.payload), "gemini-test", "text-test", AIRole.text)


async def reminders_for_task(database, task_id):
    async with session_scope(database) as session:
        rows = await session.scalars(
            select(Reminder).where(Reminder.task_id == task_id)
        )
        return list(rows.all())


@pytest.mark.asyncio
async def test_create_task_auto_parse_due_sets_ai_source_and_reminder(
    database, sign_init_data
):
    app = make_app(database)
    router = AutoDueRouter(
        {
            "kind": "task",
            "title": "Позвонить маме",
            "summary": "",
            "due_at": "2026-12-25T09:00:00+02:00",
            "due_source": "ai",
        }
    )
    app.state.ai_router = router
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/tasks",
            json={"title": "позвонить маме через минуту", "auto_parse_due": True},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["due_at"] is not None
        assert created["due_source"] == "ai"
        assert created["due_at"] == "2026-12-25T07:00:00Z"
    reminders = await reminders_for_task(database, created["id"])
    assert len(reminders) == 1
    assert reminders[0].status == "pending"
    assert router.prompts, "AI was consulted for the deadline"


@pytest.mark.asyncio
async def test_create_task_explicit_due_wins_over_auto_parse(database, sign_init_data):
    app = make_app(database)

    class ExplodingRouter:
        async def text(self, prompt, **kwargs):
            raise RuntimeError("AI must not be consulted for an explicit deadline")

    app.state.ai_router = ExplodingRouter()
    headers = owner_headers(sign_init_data)
    explicit = "2026-12-26T10:00:00+02:00"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/tasks",
            json={"title": "позвонить маме", "due_at": explicit, "auto_parse_due": True},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["due_at"] == "2026-12-26T08:00:00Z"
        assert created["due_source"] == "manual"


@pytest.mark.asyncio
async def test_create_task_auto_parse_ai_unavailable_saves_without_due(
    database, sign_init_data
):
    app = make_app(database)
    app.state.ai_router = AutoDueRouter({}, unavailable=True)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/tasks",
            json={"title": "позвонить маме через минуту", "auto_parse_due": True},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["due_at"] is None
        assert created["due_source"] == "manual"
    assert await reminders_for_task(database, created["id"]) == []


@pytest.mark.asyncio
async def test_create_task_auto_parse_without_date_in_text_saves_without_due(
    database, sign_init_data
):
    app = make_app(database)
    app.state.ai_router = AutoDueRouter(
        {"kind": "task", "title": "почитать", "summary": "", "due_at": None, "due_source": None}
    )
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/tasks",
            json={"title": "почитать позже", "auto_parse_due": True},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["due_at"] is None
        assert created["due_source"] == "manual"
    assert await reminders_for_task(database, created["id"]) == []


def test_parse_due_at_from_text_handles_empty_input():
    import asyncio

    from app.services.captures import parse_due_at_from_text

    assert asyncio.run(parse_due_at_from_text(None, "  ")) is None
