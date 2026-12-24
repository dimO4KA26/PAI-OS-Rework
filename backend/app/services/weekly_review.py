"""Weekly review built strictly from stored facts for one owner."""

import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIRouter
from app.bot.formatting import format_duration
from app.core.logging import mask_secrets
from app.core.time import DEFAULT_TIMEZONE, start_of_local_day, to_utc, utc_now
from app.db.models import Entry, Habit, ScreenTimeReport, Task, WeeklyReview, WorkoutSession
from app.db.repositories import HabitRepository
from app.services.screen_time import apps_totals, latest_reports_by_day

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Ты составляешь краткий еженедельный обзор на русском языке строго по переданным фактам. "
    "Не выдумывай цифры, события и выводы, которых нет в фактах. "
    "Не используй HTML-разметку. Пиши коротко, списками, без воды."
)


def _titles(items: list[str], limit: int = 8) -> list[str]:
    return [item[:160] for item in items[:limit]]


class WeeklyReviewService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        timezone: str = DEFAULT_TIMEZONE,
        ai_router: AIRouter | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.session = session
        self.timezone = timezone
        self.ai_router = ai_router
        self.clock = clock

    def week_bounds(self, *, now: datetime | None = None) -> tuple[date, date, datetime, datetime]:
        """Return (week_start, week_end, window_start_utc, window_end_utc) in local zone."""
        moment = to_utc(now) if now is not None else to_utc(self.clock())
        today = moment.astimezone(ZoneInfo(self.timezone)).date()
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        window_start = start_of_local_day(week_start, self.timezone)
        window_end = start_of_local_day(week_end + timedelta(days=1), self.timezone)
        return week_start, week_end, window_start, window_end

    async def collect_facts(self, user_id: int, *, now: datetime | None = None) -> dict:
        moment = to_utc(now) if now is not None else to_utc(self.clock())
        week_start, week_end, window_start, window_end = self.week_bounds(now=moment)
        today = moment.astimezone(ZoneInfo(self.timezone)).date()
        today_start = start_of_local_day(today, self.timezone)

        tasks = list(
            (
                await self.session.scalars(
                    select(Task)
                    .where(
                        Task.user_id == user_id,
                        Task.deleted_at.is_(None),
                    )
                    .order_by(Task.created_at.desc(), Task.id.desc())
                )
            ).all()
        )
        done = [
            task
            for task in tasks
            if task.status == "done"
            and (task.completed_at is not None or task.updated_at)
            and to_utc(task.completed_at or task.updated_at) >= window_start
            and to_utc(task.completed_at or task.updated_at) < window_end
        ]
        overdue = [
            task
            for task in tasks
            if task.status != "done"
            and task.due_at is not None
            and to_utc(task.due_at) < today_start
        ]
        someday = [
            task for task in tasks if task.status != "done" and task.due_at is None
        ]

        habit_repo = HabitRepository(self.session)
        active_habits: list[Habit] = await habit_repo.list_for_user(user_id, active_only=True)
        checkins = await habit_repo.list_checkins_between(user_id, week_start, week_end)
        active_habit_ids = {habit.id for habit in active_habits}
        done_checkins = [
            row for row in checkins if row.completed and row.habit_id in active_habit_ids
        ]
        per_habit = Counter(row.habit_id for row in done_checkins)

        workouts = list(
            (
                await self.session.scalars(
                    select(WorkoutSession)
                    .where(
                        WorkoutSession.user_id == user_id,
                        WorkoutSession.date >= week_start,
                        WorkoutSession.date <= week_end,
                    )
                    .order_by(WorkoutSession.date, WorkoutSession.id)
                )
            ).all()
        )

        # Screen Time snapshots are cumulative per day/device: strictly use the
        # freshest snapshot per day AND device, never sum raw rows.
        reports = list(
            (
                await self.session.scalars(
                    select(ScreenTimeReport).where(
                        ScreenTimeReport.user_id == user_id,
                        ScreenTimeReport.local_date >= week_start,
                        ScreenTimeReport.local_date <= week_end,
                    )
                )
            ).all()
        )
        by_day = latest_reports_by_day(reports)
        counted_reports = [report for day_reports in by_day.values() for report in day_reports]
        screen_seconds = sum(int(report.reported_total_seconds) for report in counted_reports)

        entries = list(
            (
                await self.session.scalars(
                    select(Entry)
                    .where(
                        Entry.user_id == user_id,
                        Entry.deleted_at.is_(None),
                        Entry.created_at >= window_start,
                        Entry.created_at < window_end,
                    )
                    .order_by(Entry.created_at, Entry.id)
                )
            ).all()
        )

        return {
            "week_start": week_start,
            "week_end": week_end,
            "timezone": self.timezone,
            "tasks_done": {"count": len(done), "titles": _titles([t.title for t in done])},
            "tasks_overdue": {
                "count": len(overdue),
                "titles": _titles([t.title for t in overdue]),
            },
            "tasks_someday": {
                "count": len(someday),
                "titles": _titles([t.title for t in someday]),
            },
            "habits": {
                "active_count": len(active_habits),
                "checkins_count": len(done_checkins),
                "days_with_checkin": len({row.date for row in done_checkins}),
                "by_habit": [
                    {"name": habit.name, "completed_days": per_habit.get(habit.id, 0)}
                    for habit in active_habits
                ],
            },
            "workouts": {
                "count": len(workouts),
                "total_duration_seconds": sum(int(w.duration_seconds or 0) for w in workouts),
                "dates": [w.date.isoformat() for w in workouts],
            },
            "screen_time": {
                "total_seconds": screen_seconds,
                "days_with_data": len(by_day),
                "top_apps": apps_totals(counted_reports)[:5],
            },
            "entries": {"count": len(entries), "titles": _titles([e.title for e in entries])},
        }

    @staticmethod
    def deterministic_summary(facts: dict) -> str:
        tasks = (
            f"Задачи: выполнено {facts['tasks_done']['count']}, "
            f"просрочено {facts['tasks_overdue']['count']}, "
            f"«Чем заняться» {facts['tasks_someday']['count']}."
        )
        habits = facts["habits"]
        habit_line = (
            f"Привычки: {habits['checkins_count']} отметок за неделю "
            f"({habits['days_with_checkin']} дней, активных привычек: {habits['active_count']})."
        )
        workouts = facts["workouts"]
        workout_line = (
            f"Тренировки: {workouts['count']}, суммарно "
            f"{format_duration(workouts['total_duration_seconds'])}."
        )
        screen = facts["screen_time"]
        screen_line = (
            f"Screen Time: {format_duration(screen['total_seconds'])} "
            f"по свежим снимкам ({screen['days_with_data']} дней)."
        )
        entries_line = f"Новые записи в «Базе»: {facts['entries']['count']}."
        lines = [
            f"Неделя {facts['week_start'].isoformat()} — {facts['week_end'].isoformat()} "
            f"({facts['timezone']})",
            tasks,
            habit_line,
            workout_line,
            screen_line,
            entries_line,
        ]
        if facts["tasks_done"]["titles"]:
            lines.append("Выполнено: " + ", ".join(facts["tasks_done"]["titles"][:5]))
        if facts["tasks_overdue"]["titles"]:
            lines.append("Просрочено: " + ", ".join(facts["tasks_overdue"]["titles"][:5]))
        return "\n".join(lines)

    @staticmethod
    def _prompt(facts: dict) -> str:
        return (
            "Составь обзор недели только по этим фактам (ничего не придумывай):\n"
            + json.dumps(facts, ensure_ascii=False, indent=2, default=str)
        )

    async def build_review(self, user_id: int, *, now: datetime | None = None) -> dict:
        moment = to_utc(now) if now is not None else to_utc(self.clock())
        facts = await self.collect_facts(user_id, now=moment)
        summary: str | None = None
        ai_generated = False
        if self.ai_router is not None:
            try:
                response = await self.ai_router.text(
                    self._prompt(facts), system_prompt=SYSTEM_PROMPT
                )
                text = (getattr(response, "text", "") or "").strip()
                if text:
                    summary = text
                    ai_generated = True
            except Exception as exc:
                logger.info("Weekly review AI unavailable: %s", mask_secrets(str(exc)))
        if summary is None:
            summary = self.deterministic_summary(facts)

        existing = await self.session.scalar(
            select(WeeklyReview).where(
                WeeklyReview.user_id == user_id,
                WeeklyReview.week_start == facts["week_start"],
            )
        )
        if existing is None:
            existing = WeeklyReview(
                user_id=user_id,
                week_start=facts["week_start"],
                summary=summary,
                generated_at=moment,
            )
            self.session.add(existing)
        else:
            existing.summary = summary
            existing.generated_at = moment
        await self.session.flush()
        return {
            "week_start": facts["week_start"],
            "week_end": facts["week_end"],
            "facts": facts,
            "summary": summary,
            "ai_generated": ai_generated,
            "generated_at": moment,
        }
