"""Habit business logic: CRUD, check-ins, calendar heatmap and notes."""

import calendar as calendar_module
import re
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import DEFAULT_TIMEZONE, local_today, utc_now
from app.db.models import Habit
from app.db.repositories import HabitRepository

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


class HabitNotFoundError(ValueError):
    """Habit does not exist inside the owner's scope."""


class HabitNoteNotFoundError(ValueError):
    """Note does not exist inside the owner's scope."""


def parse_month(value: str) -> tuple[int, int, date, date]:
    """Parse YYYY-MM into (year, month, first_day, last_day)."""
    match = _MONTH_RE.match(value or "")
    if not match:
        raise ValueError("month must be in YYYY-MM format")
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        raise ValueError("month must be between 01 and 12")
    last_day_number = calendar_module.monthrange(year, month)[1]
    return year, month, date(year, month, 1), date(year, month, last_day_number)


class HabitService:
    def __init__(self, session: AsyncSession, *, timezone: str = DEFAULT_TIMEZONE) -> None:
        self.session = session
        self.repository = HabitRepository(session)
        self.timezone = timezone

    def _today(self, now=None) -> date:
        return local_today(self.timezone, now or utc_now())

    async def create_habit(
        self,
        user_id: int,
        name: str,
        *,
        description: str | None = None,
        schedule_json: dict | None = None,
    ) -> Habit:
        return await self.repository.create(
            user_id, name, description, schedule_json=schedule_json or {}
        )

    async def get_habit(self, habit_id: int, user_id: int) -> Habit:
        habit = await self.repository.get(habit_id, user_id)
        if habit is None:
            raise HabitNotFoundError(f"Habit {habit_id} not found")
        return habit

    async def list_habits(self, user_id: int, *, active_only: bool = False) -> list[Habit]:
        return await self.repository.list_for_user(user_id, active_only=active_only)

    async def update_habit(
        self, habit_id: int, user_id: int, *, fields: dict[str, object], provided: set[str]
    ) -> Habit:
        habit = await self.get_habit(habit_id, user_id)
        if "name" in provided and fields.get("name") is not None:
            habit.name = str(fields["name"])
        if "description" in provided:
            habit.description = fields.get("description")  # type: ignore[assignment]
        if "is_active" in provided and fields.get("is_active") is not None:
            habit.is_active = bool(fields["is_active"])
        if "schedule_json" in provided and fields.get("schedule_json") is not None:
            habit.schedule_json = dict(fields["schedule_json"])  # type: ignore[arg-type]
        await self.session.flush()
        return habit

    async def archive_habit(self, habit_id: int, user_id: int) -> Habit:
        """Soft-delete: habit becomes inactive, history and notes are kept."""
        habit = await self.get_habit(habit_id, user_id)
        habit.is_active = False
        await self.session.flush()
        return habit

    async def set_checkin(
        self, habit_id: int, user_id: int, day: date | None = None, completed: bool = True
    ):
        await self.get_habit(habit_id, user_id)
        return await self.repository.set_checkin(habit_id, user_id, day or self._today(), completed)

    async def toggle_checkin(self, habit_id: int, user_id: int, day: date | None = None):
        await self.get_habit(habit_id, user_id)
        return await self.repository.toggle_checkin(habit_id, user_id, day or self._today())

    async def delete_checkin(self, habit_id: int, user_id: int, day: date | None = None) -> bool:
        await self.get_habit(habit_id, user_id)
        return await self.repository.delete_checkin(habit_id, user_id, day or self._today())

    async def done_habit_ids_on(self, user_id: int, day: date | None = None) -> set[int]:
        return await self.repository.done_habit_ids_on(user_id, day or self._today())

    async def calendar(self, user_id: int, month: str | None = None, *, now=None) -> dict:
        if month:
            year, month_number, first, last = parse_month(month)
        else:
            today = self._today(now)
            year, month_number = today.year, today.month
            last_day_number = calendar_module.monthrange(year, month_number)[1]
            first, last = date(year, month_number, 1), date(year, month_number, last_day_number)
        active_habits = await self.repository.list_for_user(user_id, active_only=True)
        active_ids = {habit.id for habit in active_habits}
        total_active = len(active_ids)
        checkins = await self.repository.list_checkins_between(user_id, first, last)
        done_by_day: dict[date, set[int]] = {}
        for checkin in checkins:
            # Archived habits keep their history in the DB, but they must not
            # inflate past days above the current active total (no >100%).
            if checkin.completed and checkin.habit_id in active_ids:
                done_by_day.setdefault(checkin.date, set()).add(checkin.habit_id)
        days = []
        current = first
        while current <= last:
            completed = len(done_by_day.get(current, set()))
            percent = round(completed * 100 / total_active, 2) if total_active else 0.0
            days.append(
                {
                    "date": current.isoformat(),
                    "completed": completed,
                    "total": total_active,
                    "percent": percent,
                }
            )
            current = date.fromordinal(current.toordinal() + 1)
        return {
            "month": f"{year:04d}-{month_number:02d}",
            "total_active": total_active,
            "days": days,
        }

    async def add_note(self, habit_id: int, user_id: int, note: str, day: date | None = None):
        await self.get_habit(habit_id, user_id)
        return await self.repository.add_note(habit_id, user_id, note, day)

    async def list_notes(self, habit_id: int, user_id: int):
        await self.get_habit(habit_id, user_id)
        return await self.repository.list_notes(habit_id, user_id)

    async def update_note(
        self,
        habit_id: int,
        note_id: int,
        user_id: int,
        *,
        fields: dict[str, object],
        provided: set[str],
    ):
        await self.get_habit(habit_id, user_id)
        note = await self.repository.get_note(note_id, habit_id, user_id)
        if note is None:
            raise HabitNoteNotFoundError(f"Habit note {note_id} not found")
        if "note" in provided and fields.get("note") is not None:
            note.note = str(fields["note"])
        if "date" in provided:
            note.date = fields.get("date")  # type: ignore[assignment]
        await self.session.flush()
        return note

    async def delete_note(self, habit_id: int, note_id: int, user_id: int) -> None:
        await self.get_habit(habit_id, user_id)
        note = await self.repository.get_note(note_id, habit_id, user_id)
        if note is None:
            raise HabitNoteNotFoundError(f"Habit note {note_id} not found")
        await self.session.delete(note)
        await self.session.flush()
