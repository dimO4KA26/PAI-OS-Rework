"""Authenticated workout-session storage and evidence-based AI review."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.provider import create_ai_provider
from app.api.auth import get_current_user_id
from app.db.engine import get_session_factory
from app.db.models import WorkoutSessionRecord
from app.schemas.ai import AIProviderRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/workouts", tags=["workouts"])


class WorkoutSetIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    exerciseId: str = Field(min_length=1, max_length=64)
    weight: float = Field(ge=0, le=500)
    reps: int = Field(ge=1, le=100)
    rpe: float = Field(ge=1, le=10)


class WorkoutSessionIn(BaseModel):
    id: str = Field(min_length=1, max_length=36)
    createdAt: int = Field(gt=0)
    durationMin: int = Field(ge=1, le=1440)
    bodyweight: float = Field(ge=30, le=250)
    sets: list[WorkoutSetIn] = Field(min_length=1, max_length=200)


class WorkoutReview(BaseModel):
    summary: str = Field(min_length=1, max_length=1200)
    progress: str = Field(pattern="^(improving|stable|declining|insufficient_data)$")
    evidence: list[str] = Field(max_length=6)
    recommendations: list[str] = Field(max_length=5)
    caveats: list[str] = Field(max_length=4)


def _output(record: WorkoutSessionRecord) -> dict[str, Any]:
    created = record.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return {
        "id": record.id,
        "createdAt": int(created.timestamp() * 1000),
        "durationMin": record.duration_min,
        "bodyweight": record.bodyweight,
        "sets": record.sets_json,
        "aiEvaluation": record.ai_evaluation_json,
        "aiModel": record.ai_model,
    }


def _parse_json(text: str) -> dict[str, Any]:
    content = text.strip()
    if content.startswith("```"):
        content = content.removeprefix("```json").removeprefix("```")
        content = content.removesuffix("```").strip()
    result = json.loads(content)
    if not isinstance(result, dict):
        raise ValueError("AI response must be an object")
    return result


async def _review_session(
    current: WorkoutSessionRecord,
    previous: list[WorkoutSessionRecord],
) -> tuple[dict[str, Any] | None, str | None]:
    provider = create_ai_provider()
    if not await provider.is_available():
        return None, None

    context = {
        "current_session": _output(current),
        "previous_sessions": [_output(item) for item in previous[-12:]],
        "exercise_semantics": {
            "pullup/pushup/dip": "bodyweight exercise; weight=0 means bodyweight only; positive weight is external added load",
            "bodyweight": "body mass in kg at the date of each session",
            "rpe": "per-set subjective effort, 1-10",
        },
    }
    request = AIProviderRequest(
        messages=[
            {
                "role": "system",
                "content": (
                    "Ты — осторожный тренер-аналитик силовых тренировок. Оценивай прогресс только по предоставленным "
                    "записям и числам, не выдумывай данные. Сравнивай одинаковые упражнения и сопоставимые подходы; "
                    "учитывай число повторов, подходов, RPE, массу тела и добавленный вес. Для подтягиваний/брусьев "
                    "различай вес тела (weight=0) и отягощение (weight>0); изменение массы тела учитывай отдельно. "
                    "Не называй рост тоннажа сам по себе доказательством силы, если изменился объём или техника неизвестна. "
                    "Если данных мало или сравнение некорректно — progress=insufficient_data и объясни ограничение. "
                    "Дай безопасную, конкретную рекомендацию без медицинских диагнозов и максимальных тестов. "
                    "Верни только JSON: {summary:string, progress:improving|stable|declining|insufficient_data, "
                    "evidence:string[], recommendations:string[], caveats:string[]}. Ответ по-русски."
                ),
            },
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
        temperature=0.2,
        max_tokens=1000,
        response_format={"type": "json_object"},
    )
    response = await provider.chat_completion(request)
    if not response.content:
        return None, response.model
    validated = WorkoutReview.model_validate(_parse_json(response.content))
    return validated.model_dump(), response.model


@router.get("")
async def list_workouts(
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict[str, Any]:
    async with get_session_factory()() as session:
        result = await session.execute(
            select(WorkoutSessionRecord)
            .where(WorkoutSessionRecord.user_id == user_id)
            .order_by(WorkoutSessionRecord.created_at.asc())
            .limit(500)
        )
        return {"items": [_output(row) for row in result.scalars().all()]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workout(
    payload: WorkoutSessionIn,
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict[str, Any]:
    sets = [item.model_dump(by_alias=True) for item in payload.sets]
    record = WorkoutSessionRecord(
        id=payload.id,
        user_id=user_id,
        created_at=datetime.fromtimestamp(payload.createdAt / 1000, tz=UTC),
        duration_min=payload.durationMin,
        bodyweight=payload.bodyweight,
        sets_json=sets,
    )
    async with get_session_factory()() as session:
        existing = await session.get(WorkoutSessionRecord, payload.id)
        if existing:
            if existing.user_id != user_id:
                raise HTTPException(status_code=409, detail="Session id already exists")
            return _output(existing)
        session.add(record)
        await session.commit()
        previous_result = await session.execute(
            select(WorkoutSessionRecord)
            .where(WorkoutSessionRecord.user_id == user_id, WorkoutSessionRecord.id != record.id)
            .order_by(WorkoutSessionRecord.created_at.asc())
            .limit(500)
        )
        previous = previous_result.scalars().all()
        try:
            evaluation, model = await _review_session(record, previous)
            record.ai_evaluation_json = evaluation
            record.ai_model = model
            await session.commit()
        except Exception as exc:  # Keep the workout even if the provider is down or returns invalid JSON.
            logger.warning("Workout AI evaluation failed for %s: %s", record.id, exc)
            record.ai_evaluation_json = None
            record.ai_model = None
            await session.commit()
        return _output(record)
