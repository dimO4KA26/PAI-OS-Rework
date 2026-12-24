"""Habit repository: CRUD, check-ins and notes strictly scoped to one user."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Habit, HabitCheckin, HabitNote


class HabitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        user_id: int,
        name: str,
        description: str | None = None,
        *,
        schedule_json: dict | None = None,
        is_active: bool = True,
    ) -> Habit:
        habit = Habit(
            user_id=user_id,
            name=name,
            description=description,
            schedule_json=schedule_json or {},
            is_active=is_active,
        )
        self.session.add(habit)
        await self.session.flush()
        return habit

    async def get(self, habit_id: int, user_id: int) -> Habit | None:
        return await self.session.scalar(
            select(Habit).where(Habit.id == habit_id, Habit.user_id == user_id)
        )

    async def list_for_user(self, user_id: int, *, active_only: bool = False) -> list[Habit]:
        statement = select(Habit).where(Habit.user_id == user_id)
        if active_only:
            statement = statement.where(Habit.is_active.is_(True))
        ordered = statement.order_by(Habit.created_at.asc(), Habit.id.asc())
        result = await self.session.scalars(ordered)
        return list(result.all())

    async def count_active(self, user_id: int) -> int:
        habits = await self.list_for_user(user_id, active_only=True)
        return len(habits)

    # --- check-ins -------------------------------------------------------

    async def get_checkin(self, habit_id: int, user_id: int, day: date) -> HabitCheckin | None:
        return await self.session.scalar(
            select(HabitCheckin).where(
                HabitCheckin.habit_id == habit_id,
                HabitCheckin.user_id == user_id,
                HabitCheckin.date == day,
            )
        )

    async def set_checkin(
        self, habit_id: int, user_id: int, day: date, completed: bool
    ) -> HabitCheckin:
        existing = await self.get_checkin(habit_id, user_id, day)
        if existing is None:
            existing = HabitCheckin(
                user_id=user_id, habit_id=habit_id, date=day, completed=completed
            )
            self.session.add(existing)
        else:
            existing.completed = completed
        await self.session.flush()
        return existing

    async def toggle_checkin(self, habit_id: int, user_id: int, day: date) -> HabitCheckin:
        existing = await self.get_checkin(habit_id, user_id, day)
        if existing is None:
            return await self.set_checkin(habit_id, user_id, day, True)
        return await self.set_checkin(habit_id, user_id, day, not existing.completed)

    async def list_checkins_between(
        self, user_id: int, start: date, end_inclusive: date
    ) -> list[HabitCheckin]:
        result = await self.session.scalars(
            select(HabitCheckin)
            .where(
                HabitCheckin.user_id == user_id,
                HabitCheckin.date >= start,
                HabitCheckin.date <= end_inclusive,
            )
            .order_by(HabitCheckin.date.asc(), HabitCheckin.habit_id.asc())
        )
        return list(result.all())

    async def done_habit_ids_on(self, user_id: int, day: date) -> set[int]:
        result = await self.session.scalars(
            select(HabitCheckin.habit_id).where(
                HabitCheckin.user_id == user_id,
                HabitCheckin.date == day,
                HabitCheckin.completed.is_(True),
            )
        )
        return set(result.all())

    async def delete_checkin(self, habit_id: int, user_id: int, day: date) -> bool:
        existing = await self.get_checkin(habit_id, user_id, day)
        if existing is None:
            return False
        await self.session.delete(existing)
        await self.session.flush()
        return True

    # --- notes -----------------------------------------------------------

    async def add_note(
        self, habit_id: int, user_id: int, note: str, day: date | None = None
    ) -> HabitNote:
        habit = await self.get(habit_id, user_id)
        if habit is None:
            raise ValueError("Habit not found for user")
        item = HabitNote(user_id=user_id, habit_id=habit.id, date=day, note=note)
        self.session.add(item)
        await self.session.flush()
        return item

    async def list_notes(self, habit_id: int, user_id: int) -> list[HabitNote]:
        result = await self.session.scalars(
            select(HabitNote)
            .where(HabitNote.habit_id == habit_id, HabitNote.user_id == user_id)
            .order_by(HabitNote.created_at.desc(), HabitNote.id.desc())
        )
        return list(result.all())

    async def get_note(self, note_id: int, habit_id: int, user_id: int) -> HabitNote | None:
        return await self.session.scalar(
            select(HabitNote).where(
                HabitNote.id == note_id,
                HabitNote.habit_id == habit_id,
                HabitNote.user_id == user_id,
            )
        )
