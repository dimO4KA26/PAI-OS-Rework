"""Basic task repository."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.db.models import DueSource, Task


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
            due_at=due_at,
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

    async def list_active(self, user_id: int) -> list[Task]:
        result = await self.session.scalars(
            select(Task)
            .where(Task.user_id == user_id, Task.deleted_at.is_(None), Task.status != "done")
            .where(Task.due_at.is_not(None))
            .order_by(Task.created_at.desc(), Task.id.desc())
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
