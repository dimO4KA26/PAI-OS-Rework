"""Weekly review facts, fallback, persistent send marker and due reminders."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.ai.types import AIConfigurationError
from app.bot.app import TelegramBotApp
from app.bot.jobs import WEEKLY_REVIEW_MARKER_PREFIX, BotScheduledJobs
from app.bot.state import PendingStateStore
from app.core.config import Settings
from app.core.time import UTC
from app.db import (
    Capture,
    Entry,
    Habit,
    HabitCheckin,
    PendingState,
    Reminder,
    ScreenTimeReport,
    Setting,
    Task,
    WeeklyReview,
    WorkoutSession,
    session_scope,
)
from app.db.repositories import UserRepository
from app.main import create_app
from app.services.weekly_review import WeeklyReviewService
from tests.test_bot_webhook import OWNER_ID, FakeGateway, post

ZONE = ZoneInfo("Europe/Chisinau")
SUNDAY_EVENING = datetime(2026, 12, 27, 20, 0, tzinfo=ZONE).astimezone(UTC)
WEEK_START = "2026-12-21"


def make_settings() -> Settings:
    return Settings(
        telegram_bot_token="123456:TESTTOKEN",
        owner_telegram_id=OWNER_ID,
        webhook_secret="secret",
        timezone="Europe/Chisinau",
    )


class FakeAIRouter:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    async def text(self, prompt: str, **kwargs) -> SimpleNamespace:
        self.calls += 1
        if self.fail:
            raise AIConfigurationError("Gemini API key is not configured")
        return SimpleNamespace(text="AI: выполнено 2 задачи, Screen Time 50 мин.")


async def seed_week(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        other = await UserRepository(session).get_or_create(888, is_owner=False)
        sunday = SUNDAY_EVENING.astimezone(ZONE).date()
        monday = sunday - timedelta(days=sunday.weekday())

        session.add_all(
            [
                Task(
                    user_id=owner.id,
                    title="Сделать отчёт",
                    status="done",
                    completed_at=SUNDAY_EVENING - timedelta(hours=2),
                ),
                Task(
                    user_id=owner.id,
                    title="Сдать документы",
                    status="done",
                    completed_at=SUNDAY_EVENING - timedelta(days=1),
                ),
                Task(
                    user_id=owner.id,
                    title="Просроченный звонок",
                    status="active",
                    due_at=SUNDAY_EVENING - timedelta(days=2),
                ),
                Task(user_id=owner.id, title="Почитать позже", status="active", due_at=None),
                Task(
                    user_id=other.id,
                    title="Чужое дело",
                    status="done",
                    completed_at=SUNDAY_EVENING,
                ),
            ]
        )
        habit = Habit(user_id=owner.id, name="Зарядка", is_active=True)
        session.add(habit)
        await session.flush()
        session.add_all(
            [
                HabitCheckin(
                    user_id=owner.id,
                    habit_id=habit.id,
                    date=monday + timedelta(days=i),
                    completed=True,
                )
                for i in range(3)
            ]
        )
        session.add(
            WorkoutSession(
                user_id=owner.id,
                date=monday + timedelta(days=2),
                duration_seconds=3600,
                sets=[],
            )
        )
        # Cumulative snapshots on the same day/device must NOT be summed twice.
        session.add_all(
            [
                ScreenTimeReport(
                    user_id=owner.id,
                    platform="windows",
                    collected_at=SUNDAY_EVENING - timedelta(days=5, hours=6),
                    local_date=monday + timedelta(days=1),
                    reported_total_seconds=1000,
                    computed_apps_total_seconds=1000,
                    discrepancy_seconds=0,
                    apps=[{"name": "Chrome", "duration_seconds": 1000}],
                ),
                ScreenTimeReport(
                    user_id=owner.id,
                    platform="windows",
                    collected_at=SUNDAY_EVENING - timedelta(days=5, hours=1),
                    local_date=monday + timedelta(days=1),
                    reported_total_seconds=1500,
                    computed_apps_total_seconds=1500,
                    discrepancy_seconds=0,
                    apps=[{"name": "Chrome", "duration_seconds": 1500}],
                ),
                ScreenTimeReport(
                    user_id=owner.id,
                    platform="iphone",
                    collected_at=SUNDAY_EVENING - timedelta(days=5, hours=1),
                    local_date=monday + timedelta(days=1),
                    reported_total_seconds=600,
                    computed_apps_total_seconds=600,
                    discrepancy_seconds=0,
                    apps=[{"name": "Telegram", "duration_seconds": 600}],
                ),
                ScreenTimeReport(
                    user_id=owner.id,
                    platform="iphone",
                    collected_at=SUNDAY_EVENING - timedelta(days=4, hours=1),
                    local_date=monday + timedelta(days=2),
                    reported_total_seconds=900,
                    computed_apps_total_seconds=900,
                    discrepancy_seconds=0,
                    apps=[{"name": "Telegram", "duration_seconds": 900}],
                ),
            ]
        )
        session.add_all(
            [
                Entry(user_id=owner.id, title="Статья про SQLite", content="...", source="text"),
                Entry(user_id=owner.id, title="Удалённая заметка", deleted_at=SUNDAY_EVENING),
                Entry(user_id=other.id, title="Чужая база", content="...", source="text"),
            ]
        )
        await session.flush()
        return owner.id, other.id


@pytest.mark.asyncio
async def test_weekly_review_facts_no_double_count_and_saved_to_db(database):
    owner_id, _ = await seed_week(database)
    async with session_scope(database) as session:
        review = await WeeklyReviewService(
            session,
            timezone="Europe/Chisinau",
            ai_router=None,
            clock=lambda: SUNDAY_EVENING,
        ).build_review(owner_id, now=SUNDAY_EVENING)
    facts = review["facts"]
    assert facts["week_start"].isoformat() == WEEK_START
    assert facts["tasks_done"]["count"] == 2
    assert facts["tasks_overdue"]["count"] == 1
    assert facts["tasks_someday"]["count"] == 1
    assert facts["habits"]["checkins_count"] == 3
    assert facts["workouts"]["count"] == 1
    assert facts["screen_time"]["total_seconds"] == 3000  # 1500 + 600 + 900, not 4000
    assert facts["screen_time"]["days_with_data"] == 2
    assert facts["entries"]["count"] == 1
    assert review["ai_generated"] is False
    assert "50 мин" in review["summary"]
    assert "Screen Time" in review["summary"]
    async with session_scope(database) as session:
        saved = await session.scalar(select(WeeklyReview).where(WeeklyReview.user_id == owner_id))
        assert saved is not None
        assert saved.week_start.isoformat() == WEEK_START
        assert saved.summary == review["summary"]


@pytest.mark.asyncio
async def test_weekly_review_fallback_without_ai_and_with_ai_router(database):
    owner_id, _ = await seed_week(database)
    failing = FakeAIRouter(fail=True)
    async with session_scope(database) as session:
        fallback = await WeeklyReviewService(
            session, timezone="Europe/Chisinau", ai_router=failing, clock=lambda: SUNDAY_EVENING
        ).build_review(owner_id, now=SUNDAY_EVENING)
    assert failing.calls == 1
    assert fallback["ai_generated"] is False
    assert "Сделать отчёт" in fallback["summary"]
    assert "Сдать документы" in fallback["summary"]
    assert "Просрочено: Просроченный звонок" in fallback["summary"]

    working = FakeAIRouter()
    async with session_scope(database) as session:
        generated = await WeeklyReviewService(
            session, timezone="Europe/Chisinau", ai_router=working, clock=lambda: SUNDAY_EVENING
        ).build_review(owner_id, now=SUNDAY_EVENING)
    assert generated["ai_generated"] is True
    assert generated["summary"] == "AI: выполнено 2 задачи, Screen Time 50 мин."
    async with session_scope(database) as session:
        rows = list((await session.scalars(select(WeeklyReview))).all())
        assert len(rows) == 1 and rows[0].summary == generated["summary"]


@pytest.mark.asyncio
async def test_scheduled_weekly_review_marker_prevents_duplicate_after_restart(database):
    owner_id, _ = await seed_week(database)
    settings = make_settings()
    gateway1 = FakeGateway()
    gateway2 = FakeGateway()
    def clock1():
        return SUNDAY_EVENING
    first = TelegramBotApp(settings, database, gateway=gateway1, clock=clock1)
    jobs1 = BotScheduledJobs(first, database, clock=clock1)
    # Before Sunday evening and on other weekdays nothing is sent.
    assert await BotScheduledJobs(
        first, database, clock=lambda: SUNDAY_EVENING - timedelta(hours=3)
    ).send_weekly_review() is False
    assert await BotScheduledJobs(
        first, database, clock=lambda: SUNDAY_EVENING - timedelta(days=1)
    ).send_weekly_review() is False
    assert gateway1.messages == []

    assert await jobs1.send_weekly_review() is True
    assert len(gateway1.messages) == 1 and "&lt;" not in gateway1.messages[0]["text"]
    assert "Еженедельный обзор" in gateway1.messages[0]["text"]

    second = TelegramBotApp(settings, database, gateway=gateway2, clock=clock1)
    jobs2 = BotScheduledJobs(second, database, clock=clock1)
    assert await jobs2.send_weekly_review() is False
    assert gateway2.messages == []
    async with session_scope(database) as session:
        marker = await session.get(Setting, f"{WEEKLY_REVIEW_MARKER_PREFIX}{WEEK_START}")
        assert marker is not None
        review = await session.scalar(select(WeeklyReview).where(WeeklyReview.user_id == owner_id))
        assert review is not None


@pytest.mark.asyncio
async def test_due_reminders_sent_once_and_cancelled_ignored(database):
    owner_id, other_id = await seed_week(database)
    gateway = FakeGateway()
    settings = make_settings()
    bot = TelegramBotApp(settings, database, gateway=gateway)
    jobs = BotScheduledJobs(bot, database, clock=lambda: SUNDAY_EVENING)
    async with session_scope(database) as session:
        due = Task(user_id=owner_id, title="<b>Позвонить & маме</b>", status="active")
        cancelled = Task(user_id=owner_id, title="Отменённое", status="active")
        future = Task(user_id=owner_id, title="Будущее", status="active")
        sent = Task(user_id=owner_id, title="Уже отправлено", status="active")
        foreign = Task(user_id=other_id, title="Чужое напоминание", status="active")
        session.add_all([due, cancelled, future, sent, foreign])
        await session.flush()
        past = SUNDAY_EVENING - timedelta(minutes=5)
        due_reminder = Reminder(task_id=due.id, remind_at=past, status="pending")
        cancelled_reminder = Reminder(task_id=cancelled.id, remind_at=past, status="cancelled")
        session.add_all(
            [
                due_reminder,
                cancelled_reminder,
                Reminder(
                    task_id=future.id,
                    remind_at=SUNDAY_EVENING + timedelta(hours=1),
                    status="pending",
                ),
                Reminder(task_id=sent.id, remind_at=past, status="sent", sent_at=past),
                Reminder(task_id=foreign.id, remind_at=past, status="pending"),
            ]
        )
        await session.flush()
        due_id = due_reminder.id
        cancelled_id = cancelled_reminder.id

    assert await jobs.send_due_reminders() == 1
    assert len(gateway.messages) == 1
    assert "&lt;b&gt;Позвонить &amp; маме&lt;/b&gt;" in gateway.messages[0]["text"]
    assert "<b>Позвонить" not in gateway.messages[0]["text"]
    assert await jobs.send_due_reminders() == 0
    assert len(gateway.messages) == 1

    async with session_scope(database) as session:
        assert (await session.get(Reminder, due_id)).status == "sent"
        assert (await session.get(Reminder, due_id)).sent_at == SUNDAY_EVENING
        assert (await session.get(Reminder, cancelled_id)).status == "cancelled"
        assert (await session.get(Reminder, cancelled_id)).sent_at is None
        statuses = [
            (row.status, row.sent_at)
            for row in (await session.scalars(select(Reminder))).all()
        ]
        assert statuses.count(("sent", SUNDAY_EVENING)) == 1
        assert statuses.count(("pending", None)) == 2  # future + other user's reminder


@pytest.mark.asyncio
async def test_cleanup_pending_states_finalizes_albums_and_prunes(database):
    owner_id, _ = await seed_week(database)
    gateway = FakeGateway()
    bot = TelegramBotApp(make_settings(), database, gateway=gateway)
    jobs = BotScheduledJobs(bot, database, clock=lambda: SUNDAY_EVENING)
    store = PendingStateStore(database)
    now = SUNDAY_EVENING
    await store.append_album_item(
        owner_id,
        "ready",
        {"path": "/tmp/ready.jpg", "mime_type": "image/jpeg"},
        settle_seconds=0,
        now=now,
    )
    await store.append_album_item(
        owner_id,
        "expired",
        {"path": "/tmp/old.jpg", "mime_type": "image/jpeg"},
        settle_seconds=0,
        now=now - timedelta(hours=2),
    )
    async with session_scope(database) as session:
        state = await session.scalar(
            select(PendingState).where(PendingState.key == "album:expired")
        )
        state.expires_at = now - timedelta(minutes=1)
    assert await jobs.cleanup_pending_states() == 1
    async with session_scope(database) as session:
        captures = list((await session.scalars(select(Capture))).all())
        assert len(captures) == 1 and len(captures[0].payload["images"]) == 1
        assert await session.scalar(select(PendingState)) is None


@pytest.mark.asyncio
async def test_due_reminders_ignore_deleted_and_done_tasks(database):
    owner_id, _ = await seed_week(database)
    gateway = FakeGateway()
    bot = TelegramBotApp(make_settings(), database, gateway=gateway)
    jobs = BotScheduledJobs(bot, database, clock=lambda: SUNDAY_EVENING)
    past = SUNDAY_EVENING - timedelta(minutes=5)
    async with session_scope(database) as session:
        deleted = Task(
            user_id=owner_id, title="Удалённая задача", status="active", deleted_at=past
        )
        done = Task(user_id=owner_id, title="Выполненная задача", status="done", completed_at=past)
        session.add_all([deleted, done])
        await session.flush()
        session.add_all(
            [
                Reminder(task_id=deleted.id, remind_at=past, status="pending"),
                Reminder(task_id=done.id, remind_at=past, status="pending"),
            ]
        )
        await session.flush()
        reminder_ids = [row.id for row in (await session.scalars(select(Reminder))).all()]
    assert await jobs.send_due_reminders() == 0
    assert gateway.messages == []
    async with session_scope(database) as session:
        rows = list((await session.scalars(select(Reminder))).all())
        assert [row.id for row in rows] == reminder_ids
        assert all(row.status == "pending" for row in rows)


@pytest.mark.asyncio
async def test_weekly_review_ignores_archived_habit_checkins(database):
    owner_id, _ = await seed_week(database)
    async with session_scope(database) as session:
        archived = Habit(user_id=owner_id, name="Старая привычка", is_active=False)
        session.add(archived)
        await session.flush()
        for offset in (3, 4):
            session.add(
                HabitCheckin(
                    user_id=owner_id,
                    habit_id=archived.id,
                    date=datetime.strptime(WEEK_START, "%Y-%m-%d").date()
                    + timedelta(days=offset),
                    completed=True,
                )
            )
    async with session_scope(database) as session:
        review = await WeeklyReviewService(
            session, timezone="Europe/Chisinau", clock=lambda: SUNDAY_EVENING
        ).build_review(owner_id, now=SUNDAY_EVENING)
    habits = review["facts"]["habits"]
    assert habits["checkins_count"] == 3
    assert habits["days_with_checkin"] == 3
    assert [item["name"] for item in habits["by_habit"]] == ["Зарядка"]


@pytest.mark.asyncio
async def test_review_command_sends_escaped_summary(database):
    owner_id, _ = await seed_week(database)
    gateway = FakeGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await post(
            client,
            {
                "update_id": 1,
                "message": {
                    "message_id": 1,
                    "date": 1700000000,
                    "chat": {"id": OWNER_ID, "type": "private"},
                    "from": {"id": OWNER_ID, "is_bot": False, "first_name": "Owner"},
                    "text": "/review",
                },
            },
            secret="secret",
        )
    assert response.status_code == 200
    assert len(gateway.messages) == 1
    assert "Еженедельный обзор" in gateway.messages[0]["text"]
    assert "Screen Time" in gateway.messages[0]["text"]
    async with session_scope(database) as session:
        review = await session.scalar(select(WeeklyReview).where(WeeklyReview.user_id == owner_id))
        assert review is not None


@pytest.mark.asyncio
async def test_stuck_sending_reminder_is_recovered_and_fresh_claim_is_left_alone(database):
    owner_id, _ = await seed_week(database)
    gateway = FakeGateway()
    bot = TelegramBotApp(make_settings(), database, gateway=gateway)
    jobs = BotScheduledJobs(bot, database, clock=lambda: SUNDAY_EVENING)
    past = SUNDAY_EVENING - timedelta(hours=2)
    async with session_scope(database) as session:
        task = Task(user_id=owner_id, title="Зависшее напоминание", status="active")
        session.add(task)
        await session.flush()
        stuck = Reminder(
            task_id=task.id,
            remind_at=past,
            status="sending",
            claimed_at=SUNDAY_EVENING - timedelta(hours=1),
        )
        session.add(stuck)
        await session.flush()
        stuck_id = stuck.id

    assert await jobs.send_due_reminders() == 1
    assert len(gateway.messages) == 1
    async with session_scope(database) as session:
        reminder = await session.get(Reminder, stuck_id)
        assert reminder.status == "sent"
        assert reminder.sent_at == SUNDAY_EVENING

    # A fresh "sending" claim (another live instance) is not touched.
    async with session_scope(database) as session:
        task2 = Task(user_id=owner_id, title="Свежий claim", status="active")
        session.add(task2)
        await session.flush()
        fresh = Reminder(
            task_id=task2.id,
            remind_at=past,
            status="sending",
            claimed_at=SUNDAY_EVENING - timedelta(seconds=10),
        )
        session.add(fresh)
        await session.flush()
        fresh_id = fresh.id
    assert await jobs.send_due_reminders() == 0
    assert len(gateway.messages) == 1
    async with session_scope(database) as session:
        reminder = await session.get(Reminder, fresh_id)
        assert reminder.status == "sending"
        assert reminder.sent_at is None


@pytest.mark.asyncio
async def test_weekly_review_stale_sending_marker_reclaimed_and_failure_releases(database):
    await seed_week(database)
    settings = make_settings()
    marker_key = f"{WEEKLY_REVIEW_MARKER_PREFIX}{WEEK_START}"
    # Fresh sending claim by someone else: nothing is sent.
    async with session_scope(database) as session:
        session.add(
            Setting(
                key=marker_key,
                value={"status": "sending", "claimed_at": SUNDAY_EVENING.isoformat()},
            )
        )
    gateway = FakeGateway()
    bot = TelegramBotApp(settings, database, gateway=gateway, clock=lambda: SUNDAY_EVENING)
    jobs = BotScheduledJobs(bot, database, clock=lambda: SUNDAY_EVENING)
    assert await jobs.send_weekly_review() is False
    assert gateway.messages == []

    # Stale sending claim (crashed sender): reclaimed and sent exactly once.
    async with session_scope(database) as session:
        marker = await session.get(Setting, marker_key)
        marker.value = {
            "status": "sending",
            "claimed_at": (SUNDAY_EVENING - timedelta(hours=1)).isoformat(),
        }
    assert await jobs.send_weekly_review() is True
    assert len(gateway.messages) == 1
    async with session_scope(database) as session:
        marker = await session.get(Setting, marker_key)
        assert marker.value["status"] == "sent"

    # A failed send releases the claim so the next tick can retry.
    async with session_scope(database) as session:
        await session.delete(marker)
    class FlakyGateway(FakeGateway):
        async def send_message(self, chat_id, text, *, reply_markup=None):
            raise RuntimeError("telegram unavailable")

    flaky_bot = TelegramBotApp(
        settings, database, gateway=FlakyGateway(), clock=lambda: SUNDAY_EVENING
    )
    flaky_jobs = BotScheduledJobs(flaky_bot, database, clock=lambda: SUNDAY_EVENING)
    assert await flaky_jobs.send_weekly_review() is False
    async with session_scope(database) as session:
        assert await session.get(Setting, marker_key) is None
    assert await jobs.send_weekly_review() is True
    assert len(gateway.messages) == 2
