"""REST API for the Personal AI OS Telegram Mini App."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user_id
from app.api.schemas import (
    EntryCreateIn,
    EntryUpdateIn,
    ReminderCreateIn,
    TaskCreateIn,
    TaskUpdateIn,
)
from app.config import get_settings
from app.core.time import format_local, to_local, utcnow
from app.db.engine import get_session_factory
from app.db.models import Entry, Reminder, StatusOption, Task, User
from app.db.repositories.entries import EntryRepository
from app.db.repositories.users import UserRepository
from app.schemas.entries import EntryCreate, EntryUpdate
from app.schemas.tasks import TaskCreate, TaskUpdate
from app.services.action_log import ActionLogService
from app.services.backup import BackupService
from app.services.entries import EntriesService
from app.services.reminders import ReminderService
from app.services.tasks import TaskService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["miniapp"])

CurrentUserId = Annotated[int, Depends(get_current_user_id)]

ENTRY_TYPES = [
    "Idea", "Note", "Movie", "Series", "Video", "Product", "Place",
    "Recipe", "Goal", "Contact", "Book", "Article", "Event", "Custom",
]


def _settings():
    return get_settings()


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _parse_client_datetime(value: str | None) -> datetime | None:
    """Parse an ISO datetime from the client; naive values use app timezone."""
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Некорректная дата/время (ожидается ISO 8601)",
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(_settings().TIMEZONE))
    return parsed.astimezone(UTC)


async def _ensure_user(session: AsyncSession, user_id: int) -> User:
    return await UserRepository(session).get_or_create_user(
        telegram_id=user_id, timezone=_settings().TIMEZONE
    )


async def _entry_status_options(session: AsyncSession) -> list[StatusOption]:
    stmt = (
        select(StatusOption)
        .where(StatusOption.entity_type == "entry", StatusOption.active.is_(True))
        .order_by(StatusOption.sort_order.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


def _task_item(task: Task, timezone: str | None = None) -> dict[str, Any]:
    now_naive = utcnow().replace(tzinfo=None)
    due = task.due_at
    if due is not None and due.tzinfo is not None:
        due_naive = due.astimezone(UTC).replace(tzinfo=None)
    else:
        due_naive = due
    overdue = bool(
        due_naive is not None
        and task.status not in ("done", "cancelled")
        and due_naive < now_naive
    )
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "due_at": _iso_utc(task.due_at),
        "due_local": format_local(task.due_at, timezone or _settings().TIMEZONE) if task.due_at else None,
        "reminder_mode": task.reminder_mode,
        "completed_at": _iso_utc(task.completed_at),
        "created_at": _iso_utc(task.created_at),
        "updated_at": _iso_utc(task.updated_at),
        "is_overdue": overdue,
    }


def _entry_item(entry: Entry, status_titles: dict[int, str]) -> dict[str, Any]:
    return {
        "id": entry.id,
        "type": entry.type,
        "title": entry.title,
        "description": entry.description,
        "priority": entry.priority,
        "status_id": entry.status_id,
        "status_title": status_titles.get(entry.status_id or 0, "New"),
        "tags": entry.tags_json or [],
        "details": entry.details_json or {},
        "personal_notes": entry.personal_notes,
        "image_url": entry.image_url,
        "source": entry.source,
        "source_url": entry.source_url,
        "created_at": _iso_utc(entry.created_at),
        "updated_at": _iso_utc(entry.updated_at),
    }


def _reminder_item(reminder: Reminder, task_titles: dict[int, str] | None = None) -> dict[str, Any]:
    return {
        "id": reminder.id,
        "entity_type": reminder.entity_type,
        "entity_id": reminder.entity_id,
        "message_text": reminder.message_text,
        "scheduled_at": _iso_utc(reminder.scheduled_at),
        "scheduled_local": format_local(reminder.scheduled_at, _settings().TIMEZONE),
        "sent_at": _iso_utc(reminder.sent_at),
        "status": reminder.status,
        "created_at": _iso_utc(reminder.created_at),
        "task_title": (task_titles or {}).get(reminder.entity_id) if reminder.entity_type == "task" else None,
    }


@router.get("/me")
async def get_me(user_id: CurrentUserId) -> dict[str, Any]:
    settings = _settings()
    async with get_session_factory()() as session:
        user = await _ensure_user(session, user_id)
    return {
        "user_id": user_id,
        "telegram_id": user.telegram_id,
        "timezone": user.timezone,
        "app_name": "Personal AI OS",
        "version": "1.0.0",
        "public_url": settings.PUBLIC_URL.rstrip("/"),
    }


@router.get("/dashboard")
async def get_dashboard(user_id: CurrentUserId) -> dict[str, Any]:
    settings = _settings()
    async with get_session_factory()() as session:
        user = await _ensure_user(session, user_id)
        tz = user.timezone
        task_service = TaskService(session)
        entry_service = EntriesService(session)
        reminder_service = ReminderService(session)

        all_tasks = await task_service.list_tasks(
            user_id, include_completed=True, limit=500
        )
        entries = await entry_service.list_entries(user_id, limit=5)
        entries_total = await EntryRepository(session).count_user_entries(user_id)
        status_options = await _entry_status_options(session)
        status_titles = {option.id: option.title for option in status_options}
        reminders = await reminder_service.get_user_reminders(
            user_id, status="pending", limit=50
        )

    now_local = to_local(utcnow(), tz)
    today_date = now_local.date()

    open_tasks = [t for t in all_tasks if t.status not in ("done", "cancelled")]
    today_tasks = [
        t for t in open_tasks
        if t.due_at
        and to_local(t.due_at, tz).date() == today_date
        and to_local(t.due_at, tz) >= now_local
    ]
    overdue_tasks = [
        t for t in open_tasks
        if t.due_at and to_local(t.due_at, tz) < now_local
    ]
    today_tasks.sort(key=lambda t: (t.due_at or datetime.max, t.priority))
    overdue_tasks.sort(key=lambda t: (t.due_at or datetime.max, t.priority))
    reminders.sort(key=lambda r: r.scheduled_at)

    return {
        "timezone": tz,
        "now_local": now_local.isoformat(timespec="seconds"),
        "today_label": now_local.strftime("%d.%m.%Y"),
        "today": [_task_item(t, tz) for t in today_tasks],
        "overdue": [_task_item(t, tz) for t in overdue_tasks],
        "open_tasks": [_task_item(t, tz) for t in open_tasks[:5]],
        "entries": [_entry_item(e, status_titles) for e in entries],
        "reminders": [_reminder_item(r) for r in reminders[:10]],
        "stats": {
            "open_tasks": len(open_tasks),
            "today_tasks": len(today_tasks),
            "overdue_tasks": len(overdue_tasks),
            "entries": entries_total or 0,
            "pending_reminders": len(reminders),
        },
    }


# ─── Tasks ───
@router.get("/tasks")
async def list_tasks(
    user_id: CurrentUserId,
    status_filter: Annotated[str, Query(alias="status")] = "open",
    q: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        tasks = await TaskService(session).list_tasks(
            user_id, include_completed=True, limit=500
        )

    if status_filter == "open":
        tasks = [t for t in tasks if t.status not in ("done", "cancelled")]
    elif status_filter and status_filter != "all":
        tasks = [t for t in tasks if t.status == status_filter]

    if q.strip():
        needle = q.strip().lower()
        tasks = [
            t for t in tasks
            if needle in t.title.lower()
            or (t.description and needle in t.description.lower())
        ]

    return {
        "items": [_task_item(t) for t in tasks[offset:offset + limit]],
        "count": len(tasks),
        "offset": offset,
        "limit": limit,
    }


@router.post("/tasks", status_code=201)
async def create_task(payload: TaskCreateIn, user_id: CurrentUserId) -> dict[str, Any]:
    due_at = _parse_client_datetime(payload.due_at)
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        task = await TaskService(session).create_task(
            user_id=user_id,
            data=TaskCreate(
                title=payload.title,
                description=payload.description,
                due_at=due_at,
                priority=payload.priority,
                reminder_mode=payload.reminder_mode,
            ),
            actor="user",
        )
        return _task_item(task)


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        task = await TaskService(session).get_task(task_id, user_id)
        if not task:
            raise HTTPException(status_code=404, detail="Задача не найдена")
        return _task_item(task)


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: int, payload: TaskUpdateIn, user_id: CurrentUserId
) -> dict[str, Any]:
    update_data = payload.model_dump(exclude_unset=True)
    if "due_at" in update_data:
        update_data["due_at"] = _parse_client_datetime(update_data["due_at"])

    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        service = TaskService(session)
        existing = await service.get_task(task_id, user_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Задача не найдена")
        updated = await service.update_task(
            task_id, user_id, TaskUpdate(**update_data), actor="user"
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Задача не найдена")
        updated = await service.get_task(task_id, user_id)
        return _task_item(updated)


@router.post("/tasks/{task_id}/complete")
async def complete_task(task_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        service = TaskService(session)
        task = await service.complete_task(task_id, user_id)
        if not task:
            raise HTTPException(status_code=404, detail="Задача не найдена")
        task = await service.get_task(task_id, user_id)
        return _task_item(task)


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        ok = await TaskService(session).delete_task(task_id, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return {"ok": True}


# ─── Entries ───
@router.get("/entries")
async def list_entries(
    user_id: CurrentUserId,
    type_filter: Annotated[str | None, Query(alias="type")] = None,
    q: str = "",
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        service = EntriesService(session)
        status_options = await _entry_status_options(session)
        if q.strip():
            entries = await service.search_entries(
                user_id, q.strip(), entry_type=type_filter or None, limit=limit, offset=offset
            )
            count = len(entries)
        else:
            entries = await service.list_entries(
                user_id, entry_type=type_filter or None, limit=limit, offset=offset
            )
            count = await EntryRepository(session).count_user_entries(
                user_id, entry_type=type_filter or None
            )
        status_titles = {option.id: option.title for option in status_options}
        return {
            "items": [_entry_item(e, status_titles) for e in entries],
            "count": count,
            "offset": offset,
            "limit": limit,
        }


@router.post("/entries", status_code=201)
async def create_entry(payload: EntryCreateIn, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        status_options = await _entry_status_options(session)
        titles = {option.title: option.id for option in status_options}
        status_title = payload.status_title or "New"
        if status_title not in titles:
            raise HTTPException(status_code=422, detail="Неизвестный статус записи")
        service = EntriesService(session)
        entry = await service.create_entry(
            user_id=user_id,
            data=EntryCreate(
                type=payload.type,
                title=payload.title,
                description=payload.description,
                priority=payload.priority,
                tags=payload.tags,
                details=payload.details,
                personal_notes=payload.personal_notes,
                status_id=titles[status_title],
                image_url=payload.image_url,
                source="miniapp",
            ),
            actor="user",
        )
        status_titles = {option.id: option.title for option in status_options}
        return _entry_item(entry, status_titles)


@router.get("/entries/{entry_id}")
async def get_entry(entry_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        entry = await EntriesService(session).get_entry(entry_id, user_id)
        if not entry:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        status_titles = {o.id: o.title for o in await _entry_status_options(session)}
        return _entry_item(entry, status_titles)


@router.patch("/entries/{entry_id}")
async def update_entry(
    entry_id: int, payload: EntryUpdateIn, user_id: CurrentUserId
) -> dict[str, Any]:
    update_data = payload.model_dump(exclude_unset=True)
    status_title = update_data.pop("status_title", None)

    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        service = EntriesService(session)
        existing = await service.get_entry(entry_id, user_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Запись не найдена")

        status_options = await _entry_status_options(session)
        if status_title is not None:
            titles = {option.title: option.id for option in status_options}
            if status_title not in titles:
                raise HTTPException(status_code=422, detail="Неизвестный статус записи")
            update_data["status_id"] = titles[status_title]

        updated = await service.update_entry(
            user_id, entry_id, EntryUpdate(**update_data), actor="user"
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        status_titles = {option.id: option.title for option in status_options}
        return _entry_item(updated, status_titles)


@router.delete("/entries/{entry_id}")
async def delete_entry(entry_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        ok = await EntriesService(session).delete_entry(entry_id, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    return {"ok": True}


# ─── Reminders ───
@router.get("/reminders")
async def list_reminders(
    user_id: CurrentUserId,
    status_filter: Annotated[str | None, Query(alias="status")] = "pending",
    limit: int = Query(100, ge=1, le=300),
) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        reminders = await ReminderService(session).get_user_reminders(
            user_id,
            status=None if status_filter in (None, "all") else status_filter,
            limit=limit,
        )
        task_ids = [r.entity_id for r in reminders if r.entity_type == "task"]
        task_titles: dict[int, str] = {}
        if task_ids:
            result = await session.execute(select(Task).where(Task.id.in_(task_ids)))
            task_titles = {t.id: t.title for t in result.scalars().all()}
    reminders.sort(key=lambda r: r.scheduled_at)
    return {
        "items": [_reminder_item(r, task_titles) for r in reminders],
        "count": len(reminders),
    }


@router.post("/reminders", status_code=201)
async def create_reminder(payload: ReminderCreateIn, user_id: CurrentUserId) -> dict[str, Any]:
    scheduled_at = _parse_client_datetime(payload.scheduled_at)
    if scheduled_at is None:
        raise HTTPException(status_code=422, detail="Укажите время напоминания")
    if scheduled_at <= utcnow():
        raise HTTPException(status_code=422, detail="Время напоминания уже прошло")

    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        reminder = await ReminderService(session).create_custom_reminder(
            user_id=user_id,
            message_text=payload.message_text,
            scheduled_at=scheduled_at,
        )
        return _reminder_item(reminder)


@router.delete("/reminders/{reminder_id}")
async def cancel_reminder(reminder_id: int, user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        reminder = await session.get(Reminder, reminder_id)
        if not reminder or reminder.user_id != user_id:
            raise HTTPException(status_code=404, detail="Напоминание не найдено")
        if reminder.status == "pending":
            reminder.status = "cancelled"
            await session.flush()
        return {"ok": True, "status": reminder.status}


# ─── Search / Undo / Backup / Meta ───
@router.get("/search")
async def search_all(
    user_id: CurrentUserId,
    q: str = "",
    limit: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    query = q.strip()
    if not query:
        return {"entries": [], "tasks": [], "query": ""}

    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        entry_service = EntriesService(session)
        entries = await entry_service.search_entries(user_id, query, limit=limit)
        status_titles = {o.id: o.title for o in await _entry_status_options(session)}
        tasks = await TaskService(session).list_tasks(
            user_id, include_completed=True, limit=500
        )

    needle = query.lower()
    matched_tasks = [
        t for t in tasks
        if needle in t.title.lower() or (t.description and needle in t.description.lower())
    ][:limit]

    return {
        "query": query,
        "entries": [_entry_item(e, status_titles) for e in entries],
        "tasks": [_task_item(t) for t in matched_tasks],
    }


@router.post("/undo")
async def undo_last(user_id: CurrentUserId) -> dict[str, Any]:
    async with get_session_factory()() as session:
        await _ensure_user(session, user_id)
        success, message, count = await ActionLogService(session).undo_last_action()
    return {"success": success, "message": message, "count": count}


@router.post("/backup")
async def create_backup(user_id: CurrentUserId) -> dict[str, Any]:
    try:
        async with get_session_factory()() as session:
            await _ensure_user(session, user_id)
            backup_service = BackupService(session)
            sqlite_path = await backup_service.create_sqlite_backup()
            json_path = await backup_service.create_json_export(user_id)
        return {"ok": True, "sqlite": sqlite_path.name, "json": json_path.name}
    except Exception as exc:
        logger.exception("Mini App backup failed: %s", exc)
        raise HTTPException(status_code=500, detail="Не удалось создать бэкап") from exc


@router.get("/meta")
async def get_meta() -> dict[str, Any]:
    settings = _settings()
    return {
        "entry_types": ENTRY_TYPES,
        "entry_statuses": ["New", "In Progress", "Done", "Archived", "Rejected"],
        "task_statuses": ["todo", "in_progress", "done", "cancelled", "blocked"],
        "priorities": [1, 2, 3],
        "timezone": settings.TIMEZONE,
        "app_name": "Personal AI OS",
        "version": "1.0.0",
    }
