"""Task business logic: tabs, rescheduling and reminder cancellation."""

from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import DEFAULT_TIMEZONE, start_of_local_day, to_utc, utc_now
from app.db.models import DueSource
from app.db.repositories import TaskRepository

VALID_DUE_SOURCES = {source.value for source in DueSource}


class TaskNotFoundError(ValueError):
    """Task does not exist inside the owner's scope."""


def _valid_due_source(value: str | None, *, fallback: str) -> str:
    if value is None:
        return fallback
    if value not in VALID_DUE_SOURCES:
        raise ValueError(f"Unknown due_source: {value}")
    return value


class TaskService:
    def __init__(self, session: AsyncSession, *, timezone: str = DEFAULT_TIMEZONE) -> None:
        self.session = session
        self.repository = TaskRepository(session)
        self.timezone = timezone

    def today_bounds(self, day: date) -> tuple[datetime, datetime]:
        start = start_of_local_day(day, self.timezone)
        return start, start_of_local_day(day + timedelta(days=1), self.timezone)

    async def list_by_tab(
        self, user_id: int, tab: str, *, now: datetime | None = None
    ) -> list:
        moment = to_utc(now) if now is not None else utc_now()
        from app.core.time import local_today

        day_start = start_of_local_day(local_today(self.timezone, moment), self.timezone)
        return await self.repository.list_by_tab(user_id, tab, day_start)

    async def create_task(
        self,
        user_id: int,
        title: str,
        *,
        description: str | None = None,
        due_at: datetime | None = None,
        due_source: str | None = None,
    ):
        source = _valid_due_source(due_source, fallback=DueSource.manual.value)
        due = to_utc(due_at) if due_at is not None else None
        task = await self.repository.create(
            user_id, title, description=description, due_at=due, due_source=source
        )
        if due is not None:
            await self.repository.add_reminder(task.id, due)
        return task

    async def get_task(self, task_id: int, user_id: int):
        task = await self.repository.get(task_id, user_id)
        if task is None:
            raise TaskNotFoundError(f"Task {task_id} not found")
        return task

    async def _cancel_and_reschedule_reminder(
        self, task, *, now: datetime | None = None, only_future_due: bool = False
    ) -> None:
        # Rule from AGENTS.md: when reminders are rebuilt, cancel the old
        # pending ones first, then optionally schedule a new one.
        moment = to_utc(now) if now is not None else utc_now()
        await self.repository.cancel_pending_reminders(task.id, now=moment)
        if task.due_at is None or task.status == "done" or task.deleted_at is not None:
            return
        if only_future_due and to_utc(task.due_at) <= moment:
            # Reopening an already overdue task: a past reminder is useless,
            # so leave it without a pending reminder instead of firing late.
            return
        await self.repository.add_reminder(task.id, task.due_at)

    async def update_task(
        self,
        task_id: int,
        user_id: int,
        *,
        fields: dict[str, object],
        provided: set[str],
        now: datetime | None = None,
    ):
        task = await self.get_task(task_id, user_id)
        due_changed = "due_at" in provided
        if "title" in provided and fields.get("title") is not None:
            task.title = str(fields["title"])
        if "description" in provided:
            task.description = fields.get("description")  # type: ignore[assignment]
        if "due_source" in provided and fields.get("due_source") is not None:
            task.due_source = _valid_due_source(str(fields["due_source"]), fallback=task.due_source)
        if due_changed:
            new_due = fields.get("due_at")
            new_due = to_utc(new_due) if isinstance(new_due, datetime) else None  # type: ignore[arg-type]
            if new_due != task.due_at:
                task.due_at = new_due
                if "due_source" not in provided:
                    task.due_source = DueSource.manual.value
                await self._cancel_and_reschedule_reminder(task, now=now)
        await self.session.flush()
        return task

    async def reschedule_task(
        self,
        task_id: int,
        user_id: int,
        *,
        due_at: datetime | None,
        due_source: str | None = None,
        now: datetime | None = None,
    ):
        task = await self.get_task(task_id, user_id)
        task.due_at = to_utc(due_at) if due_at is not None else None
        task.due_source = _valid_due_source(due_source, fallback=DueSource.manual.value)
        await self._cancel_and_reschedule_reminder(task, now=now)
        await self.session.flush()
        return task

    async def complete_task(self, task_id: int, user_id: int, *, now: datetime | None = None):
        task = await self.get_task(task_id, user_id)
        moment = to_utc(now) if now is not None else utc_now()
        task.status = "done"
        task.completed_at = moment
        await self.repository.cancel_pending_reminders(task.id, now=moment)
        await self.session.flush()
        return task

    async def reopen_task(self, task_id: int, user_id: int, *, now: datetime | None = None):
        task = await self.get_task(task_id, user_id)
        task.status = "active"
        task.completed_at = None
        await self._cancel_and_reschedule_reminder(task, now=now, only_future_due=True)
        await self.session.flush()
        return task

    async def delete_task(self, task_id: int, user_id: int, *, now: datetime | None = None):
        task = await self.get_task(task_id, user_id)
        moment = to_utc(now) if now is not None else utc_now()
        task.deleted_at = moment
        await self.repository.cancel_pending_reminders(task.id, now=moment)
        await self.session.flush()
        return task
