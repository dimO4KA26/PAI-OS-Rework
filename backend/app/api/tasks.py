"""Owner-only task API: Plan tabs, CRUD and deadline moves."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Principal,
    get_ai_router,
    get_app_settings,
    get_session,
    require_owner_tg,
)
from app.core.config import Settings
from app.core.time import to_utc
from app.db.models import DueSource
from app.services.captures import parse_due_at_from_text
from app.services.tasks import TaskNotFoundError, TaskService

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

TaskTab = Literal["active", "someday", "done", "overdue"]


def _clean_title(value: object) -> object:
    """Trim surrounding whitespace and reject whitespace-only titles."""
    if value is None:
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned
    return value


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    due_at: datetime | None = None
    due_source: DueSource | None = None
    auto_parse_due: bool = False

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: object) -> object:
        return _clean_title(value)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = None
    due_at: datetime | None = None
    due_source: DueSource | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: object) -> object:
        return _clean_title(value)


class TaskReschedule(BaseModel):
    due_at: datetime | None = None
    due_source: DueSource | None = None


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str | None
    status: str
    due_at: datetime | None
    due_source: str
    completed_at: datetime | None
    entry_id: int | None = None
    created_at: datetime
    updated_at: datetime


def _service(session: AsyncSession, settings: Settings) -> TaskService:
    return TaskService(session, timezone=settings.timezone)


def _raise_not_found(exc: TaskNotFoundError) -> None:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found") from exc


@router.get("", response_model=list[TaskOut])
@router.get("/", response_model=list[TaskOut], include_in_schema=False)
async def list_tasks(
    tab: TaskTab = "active",
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> list:
    return await _service(session, settings).list_by_tab(principal.user_id, tab)


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
@router.post(
    "/", response_model=TaskOut, status_code=status.HTTP_201_CREATED, include_in_schema=False
)
async def create_task(
    payload: TaskCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
    ai_router=Depends(get_ai_router),
):
    try:
        title = payload.title.strip()
        due_at = payload.due_at
        due_source = payload.due_source.value if payload.due_source else None
        if due_at is None and payload.auto_parse_due:
            # Best-effort AI deadline parse reusing the exact capture
            # classification logic. No date (or AI unavailable) -> the task
            # is saved without a deadline, never failing the creation.
            parsed = await parse_due_at_from_text(ai_router, title)
            if parsed is not None:
                due_at = parsed
                due_source = DueSource.ai.value
        return await _service(session, settings).create_task(
            principal.user_id,
            title,
            description=payload.description,
            due_at=to_utc(due_at) if due_at else None,
            due_source=due_source,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(
    task_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        return await _service(session, settings).get_task(task_id, principal.user_id)
    except TaskNotFoundError as exc:
        _raise_not_found(exc)


@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: int,
    payload: TaskUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    fields = payload.model_dump()
    if payload.due_at is not None:
        fields["due_at"] = to_utc(payload.due_at)
    if payload.due_source is not None:
        fields["due_source"] = payload.due_source.value
    try:
        return await _service(session, settings).update_task(
            task_id,
            principal.user_id,
            fields=fields,
            provided=set(payload.model_fields_set),
        )
    except TaskNotFoundError as exc:
        _raise_not_found(exc)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.post("/{task_id}/complete", response_model=TaskOut)
async def complete_task(
    task_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        return await _service(session, settings).complete_task(task_id, principal.user_id)
    except TaskNotFoundError as exc:
        _raise_not_found(exc)


@router.post("/{task_id}/reopen", response_model=TaskOut)
async def reopen_task(
    task_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        return await _service(session, settings).reopen_task(task_id, principal.user_id)
    except TaskNotFoundError as exc:
        _raise_not_found(exc)


@router.post("/{task_id}/reschedule", response_model=TaskOut)
async def reschedule_task(
    task_id: int,
    payload: TaskReschedule,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        return await _service(session, settings).reschedule_task(
            task_id,
            principal.user_id,
            due_at=to_utc(payload.due_at) if payload.due_at else None,
            due_source=payload.due_source.value if payload.due_source else None,
        )
    except TaskNotFoundError as exc:
        _raise_not_found(exc)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
):
    try:
        await _service(session, settings).delete_task(task_id, principal.user_id)
    except TaskNotFoundError as exc:
        _raise_not_found(exc)
    return None
