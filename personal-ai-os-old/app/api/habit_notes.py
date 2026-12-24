"""Server-backed notes attached to habits."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.auth import get_current_user_id
from app.config import get_settings
from app.db.engine import get_session_factory
from app.db.models import HabitNoteRecord
from app.db.repositories.users import UserRepository

router = APIRouter(prefix="/api/habit-notes", tags=["habit notes"])


class HabitNoteIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    habit_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=5000)
    created_at: int = Field(gt=0, description="Unix timestamp in milliseconds")


def _to_json(note: HabitNoteRecord) -> dict:
    created_at = note.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    return {"id": note.id, "habitId": note.habit_id, "text": note.text, "createdAt": int(created_at.timestamp() * 1000)}


@router.get("")
async def list_habit_notes(user_id: Annotated[int, Depends(get_current_user_id)]) -> dict:
    async with get_session_factory()() as session:
        result = await session.execute(
            select(HabitNoteRecord).where(HabitNoteRecord.user_id == user_id)
            .order_by(HabitNoteRecord.created_at.desc()).limit(2000)
        )
        return {"items": [_to_json(note) for note in result.scalars().all()]}


@router.post("")
async def create_habit_note(
    payload: HabitNoteIn,
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    async with get_session_factory()() as session:
        user = await UserRepository(session).get_or_create_user(
            telegram_id=user_id, timezone=get_settings().TIMEZONE
        )
        existing = await session.get(HabitNoteRecord, payload.id)
        if existing:
            if existing.user_id != user.id:
                raise HTTPException(status_code=409, detail="Note id already exists")
            return _to_json(existing)
        note = HabitNoteRecord(
            id=payload.id,
            user_id=user.id,
            habit_id=payload.habit_id,
            text=payload.text.strip(),
            created_at=datetime.fromtimestamp(payload.created_at / 1000, tz=UTC),
        )
        if not note.text:
            raise HTTPException(status_code=422, detail="Note text cannot be blank")
        session.add(note)
        await session.commit()
        return _to_json(note)


@router.delete("/{note_id}")
async def delete_habit_note(
    note_id: str,
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    async with get_session_factory()() as session:
        note = await session.get(HabitNoteRecord, note_id)
        if not note or note.user_id != user_id:
            raise HTTPException(status_code=404, detail="Habit note not found")
        await session.delete(note)
        await session.commit()
        return {"ok": True}
