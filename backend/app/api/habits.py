"""Owner-only habit API: CRUD, check-ins, calendar heatmap and notes."""

from datetime import date as date_type
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_app_settings, get_session, require_owner_tg
from app.core.config import Settings
from app.services.habits import (
    HabitNoteNotFoundError,
    HabitNotFoundError,
    HabitService,
)

router = APIRouter(prefix="/api/v1/habits", tags=["habits"])


class HabitCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str | None = None
    schedule_json: dict = Field(default_factory=dict)


class HabitUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None
    is_active: bool | None = None
    schedule_json: dict | None = None


class HabitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    is_active: bool
    schedule_json: dict
    done_today: bool = False
    created_at: datetime
    updated_at: datetime


class CheckinIn(BaseModel):
    date: date_type | None = None
    completed: bool = True


class CheckinToggleIn(BaseModel):
    date: date_type | None = None


class CheckinOut(BaseModel):
    habit_id: int
    date: date_type
    completed: bool


class NoteIn(BaseModel):
    note: str = Field(
        min_length=1, validation_alias=AliasChoices("note", "content")
    )
    date: date_type | None = None


class NoteUpdate(BaseModel):
    note: str | None = Field(
        default=None, min_length=1, validation_alias=AliasChoices("note", "content")
    )
    date: date_type | None = None


class NoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    habit_id: int
    date: date_type | None
    note: str
    created_at: datetime
    updated_at: datetime


class CalendarDay(BaseModel):
    date: str
    completed: int
    total: int
    percent: float


class CalendarOut(BaseModel):
    month: str
    total_active: int
    days: list[CalendarDay]


def _service(session: AsyncSession, settings: Settings) -> HabitService:
    return HabitService(session, timezone=settings.timezone)


def _not_found(exc: Exception, message: str = "Habit not found") -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, message) from exc


async def _with_done_today(service: HabitService, user_id: int, habits: list) -> list[dict]:
    done_ids = await service.done_habit_ids_on(user_id)
    result = []
    for habit in habits:
        data = {
            "id": habit.id,
            "name": habit.name,
            "description": habit.description,
            "is_active": habit.is_active,
            "schedule_json": habit.schedule_json,
            "created_at": habit.created_at,
            "updated_at": habit.updated_at,
            "done_today": habit.id in done_ids,
        }
        result.append(data)
    return result


@router.get("/calendar", response_model=CalendarOut)
async def habit_calendar(
    month: str | None = Query(default=None, description="YYYY-MM; default current local month"),
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    try:
        return await _service(session, settings).calendar(principal.user_id, month)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc


@router.get("", response_model=list[HabitOut])
@router.get("/", response_model=list[HabitOut], include_in_schema=False)
async def list_habits(
    active_only: bool = Query(default=False),
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> list[dict]:
    service = _service(session, settings)
    habits = await service.list_habits(principal.user_id, active_only=active_only)
    return await _with_done_today(service, principal.user_id, habits)


@router.post("", response_model=HabitOut, status_code=status.HTTP_201_CREATED)
@router.post(
    "/", response_model=HabitOut, status_code=status.HTTP_201_CREATED, include_in_schema=False
)
async def create_habit(
    payload: HabitCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    habit = await service.create_habit(
        principal.user_id,
        payload.name.strip(),
        description=payload.description,
        schedule_json=payload.schedule_json,
    )
    return (await _with_done_today(service, principal.user_id, [habit]))[0]


@router.get("/{habit_id}", response_model=HabitOut)
async def get_habit(
    habit_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    try:
        habit = await service.get_habit(habit_id, principal.user_id)
    except HabitNotFoundError as exc:
        _not_found(exc)
    return (await _with_done_today(service, principal.user_id, [habit]))[0]


@router.patch("/{habit_id}", response_model=HabitOut)
async def update_habit(
    habit_id: int,
    payload: HabitUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    try:
        habit = await service.update_habit(
            habit_id,
            principal.user_id,
            fields=payload.model_dump(),
            provided=set(payload.model_fields_set),
        )
    except HabitNotFoundError as exc:
        _not_found(exc)
    return (await _with_done_today(service, principal.user_id, [habit]))[0]


@router.delete("/{habit_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_habit(
    habit_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    service = _service(session, settings)
    try:
        # Archive instead of hard delete so check-in history survives.
        await service.archive_habit(habit_id, principal.user_id)
    except HabitNotFoundError as exc:
        _not_found(exc)
    return None


@router.post("/{habit_id}/checkin", response_model=CheckinOut)
async def toggle_checkin(
    habit_id: int,
    payload: CheckinToggleIn | None = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    day = payload.date if payload else None
    try:
        checkin = await service.toggle_checkin(habit_id, principal.user_id, day)
    except HabitNotFoundError as exc:
        _not_found(exc)
    return {"habit_id": checkin.habit_id, "date": checkin.date, "completed": checkin.completed}


@router.post(
    "/{habit_id}/checkins", response_model=CheckinOut, status_code=status.HTTP_201_CREATED
)
async def set_checkin(
    habit_id: int,
    payload: CheckinIn,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    try:
        checkin = await service.set_checkin(
            habit_id, principal.user_id, payload.date, payload.completed
        )
    except HabitNotFoundError as exc:
        _not_found(exc)
    return {"habit_id": checkin.habit_id, "date": checkin.date, "completed": checkin.completed}


@router.delete("/{habit_id}/checkins", status_code=status.HTTP_204_NO_CONTENT)
async def delete_checkin(
    habit_id: int,
    day: date_type | None = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    service = _service(session, settings)
    try:
        await service.delete_checkin(habit_id, principal.user_id, day)
    except HabitNotFoundError as exc:
        _not_found(exc)
    return None


@router.get("/{habit_id}/notes", response_model=list[NoteOut])
async def list_notes(
    habit_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> list:
    service = _service(session, settings)
    try:
        return await service.list_notes(habit_id, principal.user_id)
    except HabitNotFoundError as exc:
        _not_found(exc)


@router.post(
    "/{habit_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED
)
async def add_note(
    habit_id: int,
    payload: NoteIn,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    service = _service(session, settings)
    try:
        return await service.add_note(habit_id, principal.user_id, payload.note, payload.date)
    except HabitNotFoundError as exc:
        _not_found(exc)


@router.patch("/{habit_id}/notes/{note_id}", response_model=NoteOut)
async def update_note(
    habit_id: int,
    note_id: int,
    payload: NoteUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    service = _service(session, settings)
    try:
        return await service.update_note(
            habit_id,
            note_id,
            principal.user_id,
            fields=payload.model_dump(),
            provided=set(payload.model_fields_set),
        )
    except HabitNotFoundError as exc:
        _not_found(exc)
    except HabitNoteNotFoundError as exc:
        _not_found(exc, "Habit note not found")


@router.delete("/{habit_id}/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_note(
    habit_id: int,
    note_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    service = _service(session, settings)
    try:
        await service.delete_note(habit_id, note_id, principal.user_id)
    except HabitNotFoundError as exc:
        _not_found(exc)
    except HabitNoteNotFoundError as exc:
        _not_found(exc, "Habit note not found")
    return None
