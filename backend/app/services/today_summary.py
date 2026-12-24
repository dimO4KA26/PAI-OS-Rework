"""Today screen service: facts, cached AI day summary and forced refresh.

The AI day summary is cached in ``daily_summaries`` and keyed by a
``data_version`` hash of today's facts. When the facts change, the cached
text is reported as stale instead of being shown as if it were fresh.
Refresh never invents facts: without configured AI keys it returns an
``ai_available=False`` payload instead of raising.
"""

import hashlib
import json
import logging
from datetime import date, datetime, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import AIConfigurationError, AIProviderError
from app.core.logging import mask_secrets
from app.core.time import DEFAULT_TIMEZONE, local_today, start_of_local_day, to_utc, utc_now
from app.db.models import DailySummary, HabitCheckin, ScreenTimeReport
from app.db.repositories import HabitRepository, TaskRepository

logger = logging.getLogger(__name__)

DAY_SUMMARY_SYSTEM_PROMPT = (
    "Ты составляешь короткую сводку дня для личного приложения владельца. "
    "Используй только факты из запроса, ничего не выдумывай и не добавляй дела, "
    "которых нет в списке. Если данных мало или нет, честно скажи, что данных пока нет. "
    "Пиши кратко по-русски: сначала что сделано, затем что осталось на сегодня, "
    "и в конце один фокус дня, если он следует из фактов."
)


class TextRouter(Protocol):
    async def text(self, prompt: str, **kwargs: object): ...


def _iso(value: object) -> str | None:
    if isinstance(value, datetime):
        return to_utc(value).isoformat()
    return None


def _report_device_key(report: ScreenTimeReport) -> tuple[str, object]:
    """Group key for one physical device/source of a screen-time report."""
    if report.device_id is not None:
        return ("device", report.device_id)
    platform = (report.platform or "").strip().lower()
    if platform:
        return ("platform", platform)
    return ("unknown", None)


def _latest_reports_by_device(reports: list[ScreenTimeReport]) -> list[ScreenTimeReport]:
    """Keep only the freshest report per device (collected_at DESC, id DESC).

    Devices send cumulative snapshots during the day, so summing every
    report would count the same screen time several times. When the same
    device also has ``device_id`` set, that id wins over ``platform``.
    """
    ordered = sorted(
        reports,
        key=lambda report: (to_utc(report.collected_at), report.id),
        reverse=True,
    )
    latest: dict[tuple[str, object], ScreenTimeReport] = {}
    for report in ordered:
        latest.setdefault(_report_device_key(report), report)
    return sorted(latest.values(), key=lambda report: report.id)


class TodaySummaryService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        timezone: str = DEFAULT_TIMEZONE,
        ai_router: TextRouter | None = None,
        clock=None,
    ) -> None:
        self.session = session
        self.timezone = timezone
        self.ai_router = ai_router
        self.clock = clock or utc_now

    def _now(self, now: datetime | None) -> datetime:
        return to_utc(now) if now is not None else to_utc(self.clock())

    async def _snapshot(self, user_id: int, now: datetime | None = None) -> dict:
        moment = self._now(now)
        today: date = local_today(self.timezone, moment)
        day_start = start_of_local_day(today, self.timezone)
        day_end = start_of_local_day(today + timedelta(days=1), self.timezone)

        tasks = await TaskRepository(self.session).list_today(user_id, day_start, day_end)
        tasks_done = sum(1 for task in tasks if task.status == "done")
        tasks_total = len(tasks)
        percent_done = round(tasks_done * 100 / tasks_total, 2) if tasks_total else 0.0

        all_reports = list(
            (
                await self.session.scalars(
                    select(ScreenTimeReport)
                    .where(
                        ScreenTimeReport.user_id == user_id,
                        ScreenTimeReport.local_date == today,
                    )
                    .order_by(
                        ScreenTimeReport.collected_at.desc(),
                        ScreenTimeReport.id.desc(),
                    )
                )
            ).all()
        )
        # Only the latest snapshot per device counts towards today's total.
        reports = _latest_reports_by_device(all_reports)
        screen_total = sum(int(report.reported_total_seconds) for report in reports)

        habit_repository = HabitRepository(self.session)
        active_habits = await habit_repository.list_for_user(user_id, active_only=True)
        done_ids = await habit_repository.done_habit_ids_on(user_id, today)
        checkin_rows = list(
            (
                await self.session.scalars(
                    select(HabitCheckin).where(
                        HabitCheckin.user_id == user_id, HabitCheckin.date == today
                    )
                )
            ).all()
        )
        habits_today = [
            {
                "id": habit.id,
                "name": habit.name,
                "description": habit.description,
                "is_active": habit.is_active,
                "done_today": habit.id in done_ids,
                "created_at": habit.created_at,
                "updated_at": habit.updated_at,
            }
            for habit in active_habits
        ]
        habits_done = sum(1 for item in habits_today if item["done_today"])

        version_payload = {
            "date": today.isoformat(),
            "tasks": [
                {
                    "id": task.id,
                    "title": task.title,
                    "status": task.status,
                    "due_at": _iso(task.due_at),
                    "completed_at": _iso(task.completed_at),
                    "updated_at": _iso(task.updated_at),
                }
                for task in sorted(tasks, key=lambda item: item.id)
            ],
            "habits": [
                {
                    "id": habit.id,
                    "name": habit.name,
                    "is_active": habit.is_active,
                    "updated_at": _iso(habit.updated_at),
                }
                for habit in sorted(active_habits, key=lambda item: item.id)
            ],
            "checkins": sorted(
                (
                    {"habit_id": row.habit_id, "completed": bool(row.completed)}
                    for row in checkin_rows
                ),
                key=lambda item: item["habit_id"],
            ),
            # Only the counted (latest per device) reports feed the version:
            # a superseded snapshot must not invalidate the cached summary.
            "screen_time": [
                {
                    "id": report.id,
                    "device_id": report.device_id,
                    "platform": report.platform,
                    "collected_at": _iso(report.collected_at),
                    "reported_total_seconds": int(report.reported_total_seconds),
                    "updated_at": _iso(report.updated_at),
                }
                for report in sorted(reports, key=lambda item: item.id)
            ],
        }
        digest = hashlib.sha256(
            json.dumps(version_payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()[:32]
        data_version = f"v1:{digest}"

        cached = await self.session.scalar(
            select(DailySummary).where(
                DailySummary.user_id == user_id, DailySummary.date == today
            )
        )

        return {
            "date": today.isoformat(),
            "timezone": self.timezone,
            "today_date": today,
            "moment": moment,
            "tasks": tasks,
            "tasks_total": tasks_total,
            "tasks_done": tasks_done,
            "percent_done": percent_done,
            "screen_time": {
                "total_seconds": screen_total,
                "reports_count": len(reports),
                "has_data": len(reports) > 0,
            },
            "habits": habits_today,
            "habits_total": len(habits_today),
            "habits_done": habits_done,
            "data_version": data_version,
            "cached": cached,
        }

    @staticmethod
    def _prompt(snapshot: dict) -> str:
        pending_tasks = [t.title for t in snapshot["tasks"] if t.status != "done"]
        done_tasks = [t.title for t in snapshot["tasks"] if t.status == "done"]
        done_habits = [h["name"] for h in snapshot["habits"] if h["done_today"]]
        pending_habits = [h["name"] for h in snapshot["habits"] if not h["done_today"]]
        total_seconds = snapshot["screen_time"]["total_seconds"]
        facts = {
            "date": snapshot["date"],
            "tasks_done_titles": done_tasks,
            "tasks_pending_titles": pending_tasks,
            "habits_done": done_habits,
            "habits_pending": pending_habits,
            "screen_time_today_seconds": total_seconds,
            "screen_time_reports": snapshot["screen_time"]["reports_count"],
        }
        return (
            "Составь сводку дня только по этим фактам (ничего не добавляй от себя):\n"
            + json.dumps(facts, ensure_ascii=False, indent=2)
        )

    def _public(self, snapshot: dict, *, ai_available: bool | None) -> dict:
        cached: DailySummary | None = snapshot["cached"]
        version_matches = cached is not None and cached.data_version == snapshot["data_version"]
        return {
            "date": snapshot["date"],
            "timezone": snapshot["timezone"],
            "tasks": snapshot["tasks"],
            "tasks_total": snapshot["tasks_total"],
            "total_today": snapshot["tasks_total"],
            "tasks_done": snapshot["tasks_done"],
            "done_today": snapshot["tasks_done"],
            "percent_done": snapshot["percent_done"],
            "screen_time": snapshot["screen_time"],
            "habits": snapshot["habits"],
            "habits_total": snapshot["habits_total"],
            "habits_done": snapshot["habits_done"],
            "data_version": snapshot["data_version"],
            "ai_summary": cached.summary if version_matches else None,
            "ai_generated_at": cached.generated_at if version_matches else None,
            "ai_data_version": cached.data_version if cached is not None else None,
            "ai_cached": version_matches,
            "ai_stale": cached is not None and not version_matches,
            "ai_available": ai_available,
        }

    async def get_summary(self, user_id: int, *, now: datetime | None = None) -> dict:
        snapshot = await self._snapshot(user_id, now)
        return self._public(snapshot, ai_available=None)

    async def refresh_summary(self, user_id: int, *, now: datetime | None = None) -> dict:
        snapshot = await self._snapshot(user_id, now)
        if self.ai_router is None:
            public = self._public(snapshot, ai_available=False)
            public["ai_error"] = "AI router is not configured"
            return public
        try:
            response = await self.ai_router.text(
                self._prompt(snapshot), system_prompt=DAY_SUMMARY_SYSTEM_PROMPT
            )
        except (AIConfigurationError, AIProviderError) as exc:
            logger.info("Today AI summary unavailable: %s", mask_secrets(str(exc)))
            public = self._public(snapshot, ai_available=False)
            public["ai_error"] = mask_secrets(str(exc))
            return public

        summary_text = (getattr(response, "text", "") or "").strip()
        if not summary_text:
            public = self._public(snapshot, ai_available=False)
            public["ai_error"] = "AI returned an empty summary"
            return public

        moment = snapshot["moment"]
        cached: DailySummary | None = snapshot["cached"]
        if cached is None:
            cached = DailySummary(
                user_id=user_id,
                date=snapshot["today_date"],
                summary=summary_text,
                data_version=snapshot["data_version"],
                generated_at=moment,
            )
            self.session.add(cached)
        else:
            cached.summary = summary_text
            cached.data_version = snapshot["data_version"]
            cached.generated_at = moment
        await self.session.flush()
        snapshot["cached"] = cached
        public = self._public(snapshot, ai_available=True)
        public["ai_error"] = None
        return public
