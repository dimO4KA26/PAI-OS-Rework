"""Repository for Task operations."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Task, TaskStatus
from app.db.repositories.base import BaseRepository


class TaskRepository(BaseRepository[Task]):
    """Repository for Task operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Task)

    async def get_user_tasks(
        self,
        user_id: int,
        *,
        status: str | None = None,
        project_id: int | None = None,
        include_deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Task]:
        """Get tasks for a user with filters."""
        stmt = select(Task).where(Task.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))

        if status:
            stmt = stmt.where(Task.status == status)

        if project_id is not None:
            stmt = stmt.where(Task.project_id == project_id)

        stmt = stmt.order_by(Task.due_at.asc().nullslast(), Task.priority.asc(), Task.created_at.desc())
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_user_tasks(
        self,
        user_id: int,
        *,
        status: str | None = None,
        project_id: int | None = None,
        include_deleted: bool = False,
    ) -> int:
        """Count user tasks with filters."""
        stmt = select(func.count(Task.id)).where(Task.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))

        if status:
            stmt = stmt.where(Task.status == status)

        if project_id is not None:
            stmt = stmt.where(Task.project_id == project_id)

        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def get_overdue_tasks(self, user_id: int) -> list[Task]:
        """Get overdue tasks (due_at < now, not done/cancelled)."""
        from app.core.time import utcnow

        now = utcnow()
        stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .where(Task.deleted_at.is_(None))
            .where(Task.due_at < now)
            .where(Task.status.notin_([TaskStatus.DONE.value, TaskStatus.CANCELLED.value]))
            .order_by(Task.due_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_due_soon(self, user_id: int, hours: int = 24) -> list[Task]:
        """Get tasks due within N hours."""
        from datetime import timedelta

        from app.core.time import utcnow

        now = utcnow()
        cutoff = now + timedelta(hours=hours)
        stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .where(Task.deleted_at.is_(None))
            .where(Task.due_at >= now)
            .where(Task.due_at <= cutoff)
            .where(Task.status.notin_([TaskStatus.DONE.value, TaskStatus.CANCELLED.value]))
            .order_by(Task.due_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_today_tasks(self, user_id: int) -> list[Task]:
        """Get tasks due today (in user's timezone)."""
        from datetime import timedelta

        from app.core.time import utcnow

        # We'll use UTC bounds for "today" in user's timezone
        # This is approximate; proper implementation needs user timezone
        now = utcnow()
        start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end_of_day = start_of_day + timedelta(days=1)

        stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .where(Task.deleted_at.is_(None))
            .where(Task.due_at >= start_of_day)
            .where(Task.due_at < end_of_day)
            .order_by(Task.priority.asc(), Task.due_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_project(self, project_id: int, user_id: int, *, include_deleted: bool = False) -> list[Task]:
        """Get all tasks for a project."""
        stmt = select(Task).where(Task.project_id == project_id).where(Task.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Task.deleted_at.is_(None))

        stmt = stmt.order_by(Task.priority.asc(), Task.due_at.asc().nullslast())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def complete_task(self, task_id: int, user_id: int) -> Task | None:
        """Mark task as done."""
        from app.core.time import utcnow

        task = await self.get_by_id(task_id)
        if task and task.user_id == user_id and task.deleted_at is None:
            task.status = TaskStatus.DONE.value
            task.completed_at = utcnow()
            await self.session.flush()
            return task
        return None

    async def get_recurring_tasks(self, user_id: int) -> list[Task]:
        """Get tasks with recurrence rules."""
        stmt = (
            select(Task)
            .where(Task.user_id == user_id)
            .where(Task.deleted_at.is_(None))
            .where(Task.recurrence_rule.isnot(None))
            .where(Task.recurrence_rule != "")
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_update_status(
        self, task_ids: list[int], status: str, user_id: int
    ) -> int:
        """Bulk update status for multiple tasks."""
        from sqlalchemy import update

        stmt = (
            update(Task)
            .where(Task.id.in_(task_ids))
            .where(Task.user_id == user_id)
            .where(Task.deleted_at.is_(None))
            .values(status=status)
        )
        result = await self.session.execute(stmt)
        return result.rowcount