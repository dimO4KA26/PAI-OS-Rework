"""Basic habit repository."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Habit, HabitNote


class HabitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user_id: int, name: str, description: str | None = None) -> Habit:
        habit = Habit(user_id=user_id, name=name, description=description)
        self.session.add(habit)
        await self.session.flush()
        return habit

    async def get(self, habit_id: int, user_id: int) -> Habit | None:
        return await self.session.scalar(
            select(Habit).where(Habit.id == habit_id, Habit.user_id == user_id)
        )

    async def list_for_user(self, user_id: int) -> list[Habit]:
        result = await self.session.scalars(
            select(Habit).where(Habit.user_id == user_id).order_by(Habit.id)
        )
        return list(result.all())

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
