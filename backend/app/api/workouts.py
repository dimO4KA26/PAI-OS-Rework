"""Owner-only workouts API: exercise directory, sessions and AI coach review."""

from datetime import date as date_type
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_app_settings, get_session, require_owner_tg
from app.api.today import get_ai_router
from app.core.config import Settings
from app.db.models import MovementPattern, MuscleGroup, WeightMode
from app.services.workouts import (
    ExerciseDuplicateError,
    ExerciseNotFoundError,
    WorkoutNotFoundError,
    WorkoutService,
    WorkoutValidationError,
)

exercises_router = APIRouter(prefix="/api/v1/workouts/exercises", tags=["workouts"])
sessions_router = APIRouter(prefix="/api/v1/workouts/sessions", tags=["workouts"])


def _check_name(value: str | None) -> str | None:
    if value is None:
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Название упражнения не может быть пустым")
    return cleaned


class ExerciseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    weight_mode: WeightMode
    muscle_group: MuscleGroup
    movement_pattern: MovementPattern

    @field_validator("name", mode="after")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        result = _check_name(value)
        assert result is not None
        return result


class ExerciseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    weight_mode: WeightMode | None = None
    muscle_group: MuscleGroup | None = None
    movement_pattern: MovementPattern | None = None

    @field_validator("name", mode="after")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        return _check_name(value)


class ExerciseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    weight_mode: str
    muscle_group: str
    movement_pattern: str
    created_at: datetime
    updated_at: datetime


class SetIn(BaseModel):
    exercise_id: int = Field(gt=0)
    reps: int = Field(gt=0)
    added_weight_kg: float = Field(default=0.0, ge=0)
    rir: float | None = Field(default=None, ge=0, le=10)


class SetOut(BaseModel):
    exercise_id: int
    reps: int
    added_weight_kg: float
    rir: float | None = None


class SessionCreate(BaseModel):
    date: date_type | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    body_weight_kg: float | None = Field(default=None, gt=0)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    sleep_quality: int | None = Field(default=None, ge=1, le=5)
    notes: str | None = None
    sets: list[SetIn] = Field(default_factory=list)


class SessionUpdate(BaseModel):
    date: date_type | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    body_weight_kg: float | None = Field(default=None, gt=0)
    sleep_hours: float | None = Field(default=None, ge=0, le=24)
    sleep_quality: int | None = Field(default=None, ge=1, le=5)
    notes: str | None = None
    sets: list[SetIn] | None = None


class SetSummaryOut(BaseModel):
    exercise_id: int
    reps: int
    added_weight_kg: float
    rir: float | None = None
    effective_weight_kg: float | None = None


class ExerciseSummaryOut(BaseModel):
    exercise_id: int
    name: str
    weight_mode: str | None = None
    muscle_group: str | None = None
    movement_pattern: str | None = None
    sets_count: int
    total_reps: int
    best_reps: int
    tonnage_kg: float | None = None
    max_effective_weight_kg: float | None = None
    max_added_weight_kg: float
    added_tonnage_kg: float
    avg_rir: float | None = None
    sets: list[SetSummaryOut] = []


class PullPushOut(BaseModel):
    push_sets: int
    pull_sets: int
    legs_sets: int
    core_sets: int
    ratio: float | None = None
    imbalance: bool
    imbalance_reason: str | None = None


class RecoveryOut(BaseModel):
    sleep_hours: float | None = None
    sleep_quality: int | None = None
    notes: str | None = None
    body_weight_kg: float | None = None
    duration_seconds: int | None = None


class SessionSummaryOut(BaseModel):
    session_id: int | None = None
    date: str | None = None
    total_sets: int
    total_reps: int
    tonnage_kg: float | None = None
    tonnage_complete: bool
    sets_by_muscle_group: dict[str, int]
    sets_by_movement_pattern: dict[str, int]
    pull_push: PullPushOut
    avg_rir: float | None = None
    rir_sets_count: int
    recovery: RecoveryOut
    exercises: list[ExerciseSummaryOut] = []


class ExerciseComparisonOut(BaseModel):
    exercise_id: int
    name: str
    status: str
    previous_date: str | None = None
    tonnage_kg: float | None = None
    previous_tonnage_kg: float | None = None
    tonnage_delta_kg: float | None = None
    max_weight_kg: float | None = None
    previous_max_weight_kg: float | None = None
    max_weight_delta_kg: float | None = None
    best_reps: int | None = None
    previous_best_reps: int | None = None
    best_reps_delta: int | None = None
    total_reps: int | None = None
    previous_total_reps: int | None = None
    total_reps_delta: int | None = None


class SessionComparisonOut(BaseModel):
    previous_session_id: int | None = None
    previous_session_date: str | None = None
    tonnage_delta_kg: float | None = None
    tonnage_delta_percent: float | None = None
    total_sets_delta: int | None = None
    total_reps_delta: int | None = None
    exercises: list[ExerciseComparisonOut] = []


class SessionOut(BaseModel):
    id: int
    date: date_type
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int | None = None
    body_weight_kg: float | None = None
    sleep_hours: float | None = None
    sleep_quality: int | None = None
    notes: str | None = None
    sets: list[SetOut] = []
    summary: SessionSummaryOut
    comparison: SessionComparisonOut | None = None
    ai_review: str | None = None
    ai_model: str | None = None
    ai_reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ReviewOut(SessionOut):
    ai_available: bool
    ai_error: str | None = None


def _service(session: AsyncSession, settings: Settings, ai_router=None) -> WorkoutService:
    return WorkoutService(session, timezone=settings.timezone, ai_router=ai_router)


def _exercise_not_found(exc: Exception) -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Exercise not found") from exc


def _session_not_found(exc: Exception) -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Workout session not found") from exc


def _duplicate(exc: Exception) -> None:
    raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


def _invalid(exc: Exception) -> None:
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


# --- exercises -----------------------------------------------------------


@exercises_router.get("", response_model=list[ExerciseOut])
@exercises_router.get("/", response_model=list[ExerciseOut], include_in_schema=False)
async def list_exercises(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> list:
    return await _service(session, settings).list_exercises(principal.user_id)


@exercises_router.post(
    "", response_model=ExerciseOut, status_code=status.HTTP_201_CREATED
)
@exercises_router.post(
    "/",
    response_model=ExerciseOut,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_exercise(
    payload: ExerciseCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> object:
    try:
        return await _service(session, settings).create_exercise(
            principal.user_id,
            payload.name,
            weight_mode=str(payload.weight_mode),
            muscle_group=str(payload.muscle_group),
            movement_pattern=str(payload.movement_pattern),
        )
    except ExerciseDuplicateError as exc:
        _duplicate(exc)
    except ValueError as exc:
        _invalid(exc)


@exercises_router.get("/{exercise_id}", response_model=ExerciseOut)
async def get_exercise(
    exercise_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> object:
    try:
        return await _service(session, settings).get_exercise(exercise_id, principal.user_id)
    except ExerciseNotFoundError as exc:
        _exercise_not_found(exc)


@exercises_router.patch("/{exercise_id}", response_model=ExerciseOut)
async def update_exercise(
    exercise_id: int,
    payload: ExerciseUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> object:
    try:
        return await _service(session, settings).update_exercise(
            exercise_id,
            principal.user_id,
            fields=payload.model_dump(),
            provided=set(payload.model_fields_set),
        )
    except ExerciseNotFoundError as exc:
        _exercise_not_found(exc)
    except ExerciseDuplicateError as exc:
        _duplicate(exc)
    except ValueError as exc:
        _invalid(exc)


@exercises_router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exercise(
    exercise_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        await _service(session, settings).delete_exercise(exercise_id, principal.user_id)
    except ExerciseNotFoundError as exc:
        _exercise_not_found(exc)
    return None


# --- sessions ------------------------------------------------------------


@sessions_router.get("", response_model=list[SessionOut])
@sessions_router.get("/", response_model=list[SessionOut], include_in_schema=False)
async def list_sessions(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> list:
    return await _service(session, settings).list_sessions(principal.user_id)


@sessions_router.post(
    "", response_model=SessionOut, status_code=status.HTTP_201_CREATED
)
@sessions_router.post(
    "/",
    response_model=SessionOut,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_session(
    payload: SessionCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    try:
        return await _service(session, settings).create_session(
            principal.user_id, payload.model_dump()
        )
    except WorkoutValidationError as exc:
        _invalid(exc)


@sessions_router.get("/{session_id}", response_model=SessionOut)
async def get_workout_session(
    session_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    try:
        return await _service(session, settings).get_session(session_id, principal.user_id)
    except WorkoutNotFoundError as exc:
        _session_not_found(exc)


@sessions_router.patch("/{session_id}", response_model=SessionOut)
async def update_session(
    session_id: int,
    payload: SessionUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    try:
        return await _service(session, settings).update_session(
            session_id,
            principal.user_id,
            fields=payload.model_dump(),
            provided=set(payload.model_fields_set),
        )
    except WorkoutNotFoundError as exc:
        _session_not_found(exc)
    except WorkoutValidationError as exc:
        _invalid(exc)


@sessions_router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        await _service(session, settings).delete_session(session_id, principal.user_id)
    except WorkoutNotFoundError as exc:
        _session_not_found(exc)
    return None


@sessions_router.post("/{session_id}/review", response_model=ReviewOut)
async def review_session(
    session_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
    ai_router=Depends(get_ai_router),
) -> dict:
    service = _service(session, settings, ai_router=ai_router)
    try:
        return await service.review_session(session_id, principal.user_id)
    except WorkoutNotFoundError as exc:
        _session_not_found(exc)
