"""Per-user, server-persisted app customization."""
from __future__ import annotations

from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user_id
from app.config import get_settings
from app.db.engine import get_session_factory
from app.db.models import UserPreference
from app.db.repositories.users import UserRepository

router = APIRouter(prefix="/api/preferences", tags=["preferences"])

DEFAULT_CONFIG = {
    "display_name": "",
    "timezone": "Europe/Chisinau",
    "daily_screen_limit_minutes": 300,
    "weekly_workout_goal": 3,
    "bodyweight_kg": 75.0,
    "habits": [
        {"id": "movement", "title": "Утренняя зарядка", "icon": "sun", "steps": []},
        {"id": "reading", "title": "Чтение", "icon": "book", "steps": []},
        {"id": "water", "title": "Выпить воду", "icon": "water", "steps": []},
        {"id": "training", "title": "Тренировка", "icon": "dumbbell", "steps": []},
        {"id": "breathing", "title": "Дыхательная практика", "icon": "wind", "steps": []},
    ],
    "exercise_ids": ["pullup", "pushup", "dip", "squat", "bench", "deadlift"],
}


class HabitPreference(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern="^[a-zA-Z0-9_-]+$")
    title: str = Field(min_length=1, max_length=100)
    icon: str = Field(default="sparkles", max_length=24)
    steps: list[str] = Field(default_factory=list, max_length=30)


class PreferencesPayload(BaseModel):
    display_name: str = Field(default="", max_length=80)
    timezone: str = Field(min_length=1, max_length=80)
    daily_screen_limit_minutes: int = Field(ge=15, le=1440)
    weekly_workout_goal: int = Field(ge=0, le=14)
    bodyweight_kg: float = Field(ge=30, le=250)
    habits: list[HabitPreference] = Field(max_length=40)
    exercise_ids: list[str] = Field(min_length=1, max_length=40)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown timezone") from exc
        return value

    @field_validator("habits")
    @classmethod
    def unique_habit_ids(cls, habits: list[HabitPreference]) -> list[HabitPreference]:
        ids = [habit.id for habit in habits]
        if len(ids) != len(set(ids)):
            raise ValueError("Habit IDs must be unique")
        return habits


async def _get_preference(session: AsyncSession, telegram_id: int) -> UserPreference | None:
    user = await UserRepository(session).get_by_telegram_id(telegram_id)
    return await session.get(UserPreference, user.id) if user else None


@router.get("")
async def get_preferences(
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    async with get_session_factory()() as session:
        row = await _get_preference(session, user_id)
        return row.config_json if row else DEFAULT_CONFIG


@router.put("")
async def save_preferences(
    payload: PreferencesPayload,
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    config = payload.model_dump()
    async with get_session_factory()() as session:
        user = await UserRepository(session).get_or_create_user(
            telegram_id=user_id, timezone=get_settings().TIMEZONE
        )
        user.timezone = payload.timezone
        row = await session.get(UserPreference, user.id)
        if row is None:
            row = UserPreference(user_id=user.id, config_json=config)
            session.add(row)
        else:
            row.config_json = config
        await session.commit()
    return config
