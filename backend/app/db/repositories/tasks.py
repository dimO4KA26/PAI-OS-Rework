"""Task repository with tab filtering strictly scoped to one user."""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import to_utc, utc_now
from app.db.models import DueSource, Reminder, Task

TASK_TABS = ("active", "someday", "done", "overdue")


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        user_id: int,
        title: str,
        *,
        description: str | None = None,
        due_at: datetime | None = None,
        due_source: str = DueSource.manual.value,
    ) -> Task:
        task = Task(
            user_id=user_id,
            title=title,
            description=description,
            due_at=to_utc(due_at) if due_at is not None else None,
            due_source=due_source,
        )
        self.session.add(task)
        await self.session.flush()
        return task

    async def get(self, task_id: int, user_id: int) -> Task | None:
        return await self.session.scalar(
            select(Task).where(
                Task.id == task_id, Task.user_id == user_id, Task.deleted_at.is_(None)
            )
        )

    def tab_statement(self, user_id: int, tab: str, day_start: datetime):
        """Build the filtered statement for one Plan tab.

        ``day_start`` is the start of the current local day in UTC (callers
        compute it with ``app.core.time.start_of_local_day``).
        """
        base = [Task.user_id == user_id, Task.deleted_at.is_(None)]
        if tab == "active":
            return (
                select(Task)
                .where(*base, Task.status != "done", Task.due_at.is_not(None))
                .order_by(Task.created_at.desc(), Task.id.desc())
            )
        if tab == "someday":
            # No deadline: never overdue, listed newest first like active.
            return (
                select(Task)
                .where(*base, Task.status != "done", Task.due_at.is_(None))
                .order_by(Task.created_at.desc(), Task.id.desc())
            )
        if tab == "done":
            return (
                select(Task)
                .where(*base, Task.status == "done")
                .order_by(Task.completed_at.desc(), Task.created_at.desc(), Task.id.desc())
            )
        if tab == "overdue":
            return (
                select(Task)
                .where(
                    *base,
                    Task.status != "done",
                    Task.due_at.is_not(None),
                    Task.due_at < to_utc(day_start),
                )
                .order_by(Task.due_at.asc(), Task.created_at.desc(), Task.id.desc())
            )
        raise ValueError(f"Unknown task tab: {tab}")

    async def list_by_tab(
        self, user_id: int, tab: str, day_start: datetime
    ) -> list[Task]:
        result = await self.session.scalars(self.tab_statement(user_id, tab, day_start))
        return list(result.all())

    async def list_active(self, user_id: int) -> list[Task]:
        # Kept for backward compatibility; delegates to the tab query with an
        # unreachable day_start (active does not depend on it).
        from app.core.time import UTC

        return await self.list_by_tab(user_id, "active", datetime(1970, 1, 1, tzinfo=UTC))

    async def list_today(
        self, user_id: int, day_start: datetime, day_end: datetime
    ) -> list[Task]:
        """Tasks due inside the local day (pending and done), newest first."""
        result = await self.session.scalars(
            select(Task)
            .where(
                Task.user_id == user_id,
                Task.deleted_at.is_(None),
                Task.due_at.is_not(None),
                Task.due_at >= to_utc(day_start),
                Task.due_at < to_utc(day_end),
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
        )
        return list(result.all())

    async def cancel_pending_reminders(self, task_id: int, *, now: datetime | None = None) -> int:
        """Cancel every pending reminder of a task. Returns rows changed."""
        moment = to_utc(now) if now is not None else utc_now()
        result = await self.session.execute(
            update(Reminder)
            .where(Reminder.task_id == task_id, Reminder.status == "pending")
            .values(status="cancelled", cancelled_at=moment)
        )
        await self.session.flush()
        return int(result.rowcount or 0)

    async def add_reminder(self, task_id: int, remind_at: datetime) -> Reminder:
        reminder = Reminder(task_id=task_id, remind_at=to_utc(remind_at), status="pending")
        self.session.add(reminder)
        await self.session.flush()
        return reminder

    async def list_pending_reminders(self, task_id: int) -> list[Reminder]:
        result = await self.session.scalars(
            select(Reminder)
            .where(Reminder.task_id == task_id, Reminder.status == "pending")
            .order_by(Reminder.remind_at.asc(), Reminder.id.asc())
        )
        return list(result.all())

    async def complete(self, task_id: int, user_id: int) -> bool:
        task = await self.get(task_id, user_id)
        if task is None:
            return False
        task.status = "done"
        task.completed_at = utc_now()
        await self.session.flush()
        return True
