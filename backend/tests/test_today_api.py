"""Today summary: percent, screen-time empty state, AI cache and refresh."""

from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.ai import AIConfigurationError, AIProviderError, AIResponse, AIRole
from app.core.config import Settings
from app.core.time import UTC, local_today, start_of_local_day
from app.db import DailySummary, Device, ScreenTimeReport, session_scope
from app.db.repositories import UserRepository
from app.main import create_app
from app.services.habits import HabitService
from app.services.tasks import TaskService
from app.services.today_summary import TodaySummaryService

NOW = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)  # 10:00 Europe/Chisinau
TODAY = date(2026, 12, 24)
DUE_TODAY = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)  # 12:00 local


class FakeRouter:
    def __init__(self, text="Сводка дня готова", error=None):
        self.text_value = text
        self.error = error
        self.prompts = []

    async def text(self, prompt, system_prompt=None, **kwargs):
        self.prompts.append((prompt, system_prompt))
        if self.error is not None:
            raise self.error
        return AIResponse(self.text_value, "gemini-test", "text-test", AIRole.text)


async def seed_today(database, *, with_screen_time=True):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        tasks = TaskService(session)
        pending = await tasks.create_task(owner.id, "Сделать дело", due_at=DUE_TODAY)
        done = await tasks.create_task(owner.id, "Сделанное дело", due_at=DUE_TODAY)
        await tasks.complete_task(done.id, owner.id, now=NOW)
        await tasks.create_task(owner.id, "На завтра", due_at=DUE_TODAY + timedelta(days=1))
        await tasks.create_task(owner.id, "Когда-нибудь")
        habits = HabitService(session)
        read = await habits.create_habit(owner.id, "Читать")
        sport = await habits.create_habit(owner.id, "Спорт")
        await habits.set_checkin(read.id, owner.id, TODAY, True)
        if with_screen_time:
            for seconds in (4091, 909):
                session.add(
                    ScreenTimeReport(
                        user_id=owner.id,
                        platform="ios",
                        collected_at=NOW,
                        local_date=TODAY,
                        reported_total_seconds=seconds,
                        computed_apps_total_seconds=seconds,
                        discrepancy_seconds=0,
                        apps=[],
                    )
                )
            await session.flush()
        return {
            "owner_id": owner.id,
            "pending_id": pending.id,
            "done_id": done.id,
            "sport_id": sport.id,
            "read_id": read.id,
        }


@pytest.mark.asyncio
async def test_today_percent_screen_time_and_habits(database):
    seeded = await seed_today(database)
    async with session_scope(database) as session:
        service = TodaySummaryService(session)
        summary = await service.get_summary(seeded["owner_id"], now=NOW)
        assert summary["date"] == "2026-12-24"
        assert summary["tasks_total"] == 2
        assert summary["tasks_done"] == 1
        assert summary["percent_done"] == 50.0
        # seed_today sends two iOS snapshots for the same device (4091 at an
        # earlier insert, 909 later with the same collected_at): only the
        # freshest one (collected_at DESC, id DESC) counts towards today.
        assert summary["screen_time"] == {
            "total_seconds": 909,
            "reports_count": 1,
            "has_data": True,
        }
        assert summary["habits_total"] == 2
        assert summary["habits_done"] == 1
        assert summary["ai_summary"] is None
        assert summary["ai_cached"] is False
        assert summary["ai_stale"] is False


@pytest.mark.asyncio
async def test_today_screen_time_latest_per_device_only(database):
    """2 iPhone snapshots + 1 Windows snapshot: only the latest iPhone counts."""
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        iphone = Device(user_id=owner.id, name="iPhone", platform="ios")
        session.add(iphone)
        await session.flush()
        iphone_id = iphone.id
        early = datetime(2026, 12, 24, 6, 0, tzinfo=UTC)
        same_moment = datetime(2026, 12, 24, 7, 0, tzinfo=UTC)
        for collected_at, seconds in ((early, 1000), (same_moment, 2500), (same_moment, 3000)):
            # The last iPhone row wins: same collected_at, higher id.
            session.add(
                ScreenTimeReport(
                    user_id=owner.id,
                    device_id=iphone_id,
                    platform="ios",
                    collected_at=collected_at,
                    local_date=TODAY,
                    reported_total_seconds=seconds,
                    computed_apps_total_seconds=seconds,
                    discrepancy_seconds=0,
                    apps=[],
                )
            )
        session.add(
            ScreenTimeReport(
                user_id=owner.id,
                device_id=None,
                platform="windows",
                collected_at=datetime(2026, 12, 24, 6, 30, tzinfo=UTC),
                local_date=TODAY,
                reported_total_seconds=2000,
                computed_apps_total_seconds=2000,
                discrepancy_seconds=0,
                apps=[],
            )
        )
        await session.flush()

        summary = await TodaySummaryService(session).get_summary(owner.id, now=NOW)
        assert summary["screen_time"] == {
            "total_seconds": 5000,  # latest iPhone 3000 + Windows 2000
            "reports_count": 2,
            "has_data": True,
        }
        first_version = summary["data_version"]

        # An older superseded snapshot must not change the total or version.
        session.add(
            ScreenTimeReport(
                user_id=owner.id,
                device_id=iphone_id,
                platform="ios",
                collected_at=datetime(2026, 12, 24, 5, 0, tzinfo=UTC),
                local_date=TODAY,
                reported_total_seconds=7777,
                computed_apps_total_seconds=7777,
                discrepancy_seconds=0,
                apps=[],
            )
        )
        await session.flush()
        summary = await TodaySummaryService(session).get_summary(owner.id, now=NOW)
        assert summary["screen_time"]["total_seconds"] == 5000
        assert summary["data_version"] == first_version

        # A fresher iPhone snapshot replaces the previous one and bumps version.
        session.add(
            ScreenTimeReport(
                user_id=owner.id,
                device_id=iphone_id,
                platform="ios",
                collected_at=datetime(2026, 12, 24, 7, 45, tzinfo=UTC),
                local_date=TODAY,
                reported_total_seconds=4000,
                computed_apps_total_seconds=4000,
                discrepancy_seconds=0,
                apps=[],
            )
        )
        await session.flush()
        summary = await TodaySummaryService(session).get_summary(owner.id, now=NOW)
        assert summary["screen_time"]["total_seconds"] == 6000
        assert summary["screen_time"]["reports_count"] == 2
        assert summary["data_version"] != first_version


@pytest.mark.asyncio
async def test_today_empty_state_percent_zero_and_no_screen_time(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        service = TodaySummaryService(session)
        summary = await service.get_summary(owner.id, now=NOW)
        assert summary["tasks_total"] == 0
        assert summary["percent_done"] == 0
        assert summary["screen_time"]["total_seconds"] == 0
        assert summary["screen_time"]["has_data"] is False
        assert summary["habits"] == []


@pytest.mark.asyncio
async def test_today_ai_cache_keyed_by_data_version_and_refresh(database):
    seeded = await seed_today(database)
    router = FakeRouter("Готово одно дело, осталось одно.")
    async with session_scope(database) as session:
        service = TodaySummaryService(session, ai_router=router)
        refreshed = await service.refresh_summary(seeded["owner_id"], now=NOW)
        assert refreshed["ai_available"] is True
        assert refreshed["ai_summary"] == "Готово одно дело, осталось одно."
        assert refreshed["ai_cached"] is True
        assert refreshed["ai_data_version"] == refreshed["data_version"]
        assert router.prompts and "Сделанное дело" in router.prompts[0][0]

        cached = await TodaySummaryService(session).get_summary(seeded["owner_id"], now=NOW)
        assert cached["ai_summary"] == "Готово одно дело, осталось одно."
        assert cached["data_version"] == refreshed["data_version"]

        # Facts change -> cached summary becomes stale instead of fresh.
        await TaskService(session).complete_task(seeded["pending_id"], seeded["owner_id"], now=NOW)
        stale = await TodaySummaryService(session).get_summary(seeded["owner_id"], now=NOW)
        assert stale["percent_done"] == 100.0
        assert stale["ai_summary"] is None
        assert stale["ai_stale"] is True
        assert stale["data_version"] != refreshed["data_version"]

        router2 = FakeRouter("Все дела на сегодня закрыты.")
        refreshed2 = await TodaySummaryService(session, ai_router=router2).refresh_summary(
            seeded["owner_id"], now=NOW
        )
        assert refreshed2["ai_summary"] == "Все дела на сегодня закрыты."
        assert refreshed2["ai_data_version"] == stale["data_version"]
        rows = list((await session.scalars(select(DailySummary))).all())
        assert len(rows) == 1 and rows[0].summary == "Все дела на сегодня закрыты."


@pytest.mark.asyncio
async def test_today_refresh_without_ai_key_is_graceful(database):
    seeded = await seed_today(database)
    for router in (
        None,
        FakeRouter(error=AIConfigurationError("Gemini API key is not configured")),
        FakeRouter(error=AIProviderError("gemini", "transport failed", retryable=True)),
    ):
        async with session_scope(database) as session:
            service = TodaySummaryService(session, ai_router=router)
            refreshed = await service.refresh_summary(seeded["owner_id"], now=NOW)
            assert refreshed["ai_available"] is False
            assert refreshed["ai_summary"] is None
            assert refreshed["percent_done"] == 50.0  # facts still returned
        async with session_scope(database) as session:
            assert await session.scalar(select(DailySummary)) is None


def make_app(database):
    return create_app(Settings(telegram_bot_token="bot-token", owner_telegram_id=123), database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


@pytest.mark.asyncio
async def test_today_api_empty_and_refresh_without_key(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/today/summary")).status_code == 401
        summary = await client.get("/api/v1/today/summary", headers=headers)
        assert summary.status_code == 200
        body = summary.json()
        assert body["percent_done"] == 0
        assert body["tasks_total"] == 0
        assert body["screen_time"]["has_data"] is False
        assert body["ai_summary"] is None

        refreshed = await client.post("/api/v1/today/summary/refresh", headers=headers)
        assert refreshed.status_code == 200
        assert refreshed.json()["ai_available"] is False
        assert refreshed.json()["ai_summary"] is None


@pytest.mark.asyncio
async def test_today_api_percent_and_fake_ai_refresh_roundtrip(database, sign_init_data):
    app = make_app(database)
    app.state.ai_router = FakeRouter("Итог дня из фейкового ИИ.")
    headers = owner_headers(sign_init_data)
    today = local_today()
    start = start_of_local_day(today)
    due = (start + timedelta(hours=6)).isoformat()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        payload = {"due_at": due}
        first = await client.post(
            "/api/v1/tasks", json={"title": "A", **payload}, headers=headers
        )
        second = await client.post(
            "/api/v1/tasks", json={"title": "B", **payload}, headers=headers
        )
        assert first.status_code == second.status_code == 201
        done_path = f"/api/v1/tasks/{first.json()['id']}/complete"
        done_resp = await client.post(done_path, headers=headers)
        assert done_resp.status_code == 200

        summary = await client.get("/api/v1/today/summary", headers=headers)
        body = summary.json()
        assert body["tasks_total"] == 2 and body["tasks_done"] == 1
        assert body["percent_done"] == 50.0
        assert body["ai_summary"] is None

        refreshed = await client.post("/api/v1/today/summary/refresh", headers=headers)
        assert refreshed.status_code == 200
        assert refreshed.json()["ai_available"] is True
        assert refreshed.json()["ai_summary"] == "Итог дня из фейкового ИИ."

        cached = await client.get("/api/v1/today/summary", headers=headers)
        assert cached.json()["ai_summary"] == "Итог дня из фейкового ИИ."
        assert cached.json()["ai_cached"] is True
