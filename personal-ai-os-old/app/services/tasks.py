"""Tasks Service - CRUD operations for tasks with reminders."""
from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import format_local, parse_datetime_flexible, utcnow
from app.db.models import Task, TaskStatus
from app.db.repositories.projects import ProjectRepository
from app.db.repositories.reminders import ReminderRepository
from app.db.repositories.tasks import TaskRepository
from app.schemas.tasks import TaskCreate, TaskUpdate
from app.services.action_log import ActionLogService

logger = logging.getLogger(__name__)


class TaskService:
    """Service for Task operations with action logging and reminders."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = TaskRepository(session)
        self.project_repo = ProjectRepository(session)
        self.reminder_repo = ReminderRepository(session)
        self.action_log = ActionLogService(session)

    async def create_task(
        self,
        user_id: int,
        data: TaskCreate | None = None,
        actor: str = "user",
        **kwargs,
    ) -> Task:
        """Create a new task."""
        # Support both schema object and keyword arguments
        if data is None:
            data = TaskCreate(**kwargs)
        
        # Resolve project if title provided
        project_id = data.project_id
        if not project_id and data.project_id is None:
            # Could look up by title if needed
            pass

        due_at = data.due_at
        if due_at is not None:
            from app.config import get_settings
            from app.core.time import to_storage_utc

            due_at = to_storage_utc(due_at, get_settings().TIMEZONE)

        task = await self.repo.create(
            user_id=user_id,
            project_id=project_id,
            title=data.title,
            description=data.description,
            status=data.status or TaskStatus.TODO.value,
            priority=data.priority,
            due_at=due_at,
            recurrence_rule=data.recurrence_rule,
            reminder_mode=data.reminder_mode,
        )

        # Create reminder if due_at and reminder_mode != off
        if task.due_at and task.reminder_mode != "off":
            await self._create_task_reminders(task)

        # Log action
        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("create", "task", task.id, None, task.to_dict())

        return task

    async def get_task(self, task_id: int, user_id: int) -> Task | None:
        """Get task by ID with ownership check."""
        task = await self.repo.get_by_id(task_id)
        if task and task.user_id == user_id and task.deleted_at is None:
            return task
        return None

    async def update_task(
        self,
        task_id: int,
        user_id: int,
        data: TaskUpdate | None = None,
        actor: str = "user",
        **kwargs,
    ) -> Task | None:
        """Update a task."""
        # Support both schema object and keyword arguments
        if data is None:
            data = TaskUpdate(**kwargs)
        
        # Handle case where data might be a plain object (e.g., from test fixtures)
        if hasattr(data, 'model_dump'):
            update_data = data.model_dump(exclude_unset=True)
        elif isinstance(data, dict):
            update_data = data
        else:
            # For dynamic objects with attributes
            update_data = {}
            for key in dir(data):
                if not key.startswith('_'):
                    value = getattr(data, key)
                    if not callable(value):
                        update_data[key] = value
        
        task = await self.get_task(task_id, user_id)
        if not task:
            return None

        before = task.to_dict()
        old_status = task.status

        # Handle status change to done
        if "status" in update_data and update_data["status"] == TaskStatus.DONE.value:
            update_data["completed_at"] = utcnow()

        # Handle due_at change - update reminders
        if "due_at" in update_data:
            if update_data["due_at"] is not None:
                from app.config import get_settings
                from app.core.time import to_storage_utc

                update_data["due_at"] = to_storage_utc(update_data["due_at"], get_settings().TIMEZONE)
            await self.reminder_repo.cancel_reminders_for_entity("task", task_id)
            if update_data["due_at"] and task.reminder_mode != "off":
                task.due_at = update_data["due_at"]
                await self.session.flush()
                await self._create_task_reminders(task)

        for key, value in update_data.items():
            if hasattr(task, key):
                setattr(task, key, value)

        # Keep reminders and completed_at consistent with status changes.
        if "status" in update_data and update_data["status"] != old_status:
            new_status = task.status
            if new_status in (TaskStatus.DONE.value, TaskStatus.CANCELLED.value):
                await self.reminder_repo.cancel_reminders_for_entity("task", task.id)
                if new_status == TaskStatus.DONE.value:
                    task.completed_at = update_data.get("completed_at") or utcnow()
            else:
                task.completed_at = None
                if (
                    old_status in (TaskStatus.DONE.value, TaskStatus.CANCELLED.value)
                    and task.due_at
                    and task.reminder_mode != "off"
                ):
                    due = task.due_at
                    if due.tzinfo is not None:
                        from datetime import UTC

                        due = due.astimezone(UTC).replace(tzinfo=None)
                    now_naive = utcnow().replace(tzinfo=None)
                    if due > now_naive:
                        pending = await self.reminder_repo.get_user_reminders(
                            task.user_id,
                            status="pending",
                            entity_type="task",
                            entity_id=task.id,
                            limit=5,
                        )
                        if not pending:
                            await self._create_task_reminders(task)

        await self.session.flush()

        after = task.to_dict()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("update", "task", task.id, before, after)

        return task

    async def delete_task(
        self,
        task_id: int,
        user_id: int,
        hard: bool = False,
        actor: str = "user",
    ) -> bool:
        """Delete a task (soft by default)."""
        task = await self.get_task(task_id, user_id)
        if not task:
            return False

        before = task.to_dict()

        # Cancel reminders
        await self.reminder_repo.cancel_reminders_for_entity("task", task_id)

        if hard:
            await self.session.delete(task)
            await self.session.flush()
            after = None
        else:
            task.deleted_at = utcnow()
            await self.session.flush()
            after = task.to_dict()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("delete", "task", task.id, before, after)

        return True

    async def restore_task(
        self,
        task_id: int,
        user_id: int,
        actor: str = "user",
    ) -> Task | None:
        """Restore a soft-deleted task."""
        task = await self.repo.get_by_id(task_id)
        if not task or task.user_id != user_id or task.deleted_at is None:
            return None

        task.deleted_at = None
        await self.session.flush()

        # Recreate reminders if needed
        if task.due_at and task.reminder_mode != "off":
            await self._create_task_reminders(task)

        after = task.to_dict()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("restore", "task", task.id, None, after)

        return task

    async def list_tasks(
        self,
        user_id: int,
        *,
        status: str | None = None,
        project_id: int | None = None,
        include_completed: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Task]:
        """List tasks with filters."""
        # If include_completed is False, exclude tasks with status "done"
        tasks = await self.repo.get_user_tasks(
            user_id,
            status=status,
            project_id=project_id,
            include_deleted=False,
            limit=limit * 2,  # Fetch more to account for filtering
            offset=offset,
        )
        
        if not include_completed:
            tasks = [t for t in tasks if t.status != TaskStatus.DONE.value]
            # Re-apply limit after filtering
            tasks = tasks[:limit]
        
        return tasks

    async def count_tasks(
        self,
        user_id: int,
        *,
        status: str | None = None,
        project_id: int | None = None,
    ) -> int:
        """Count user tasks with optional filters."""
        return await self.repo.count_user_tasks(user_id, status=status, project_id=project_id)

    async def get_today_tasks(self, user_id: int) -> list[Task]:
        """Get tasks due today."""
        return await self.repo.get_today_tasks(user_id)

    async def get_overdue_tasks(self, user_id: int) -> list[Task]:
        """Get overdue tasks."""
        return await self.repo.get_overdue_tasks(user_id)

    async def get_upcoming_tasks(self, user_id: int, hours: int = 24) -> list[Task]:
        """Get tasks due within N hours."""
        return await self.repo.get_due_soon(user_id, hours)

    async def complete_task(self, task_id: int, user_id: int, actor: str = "user") -> Task | None:
        """Mark task as completed."""
        task = await self.get_task(task_id, user_id)
        if not task:
            return None

        before = task.to_dict()
        task.status = TaskStatus.DONE.value
        task.completed_at = utcnow()
        await self.session.flush()

        # Cancel reminders for completed task
        await self.reminder_repo.cancel_reminders_for_entity("task", task_id)

        after = task.to_dict()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("update", "task", task.id, before, after)

        return task

    async def bulk_update_status(
        self,
        task_ids: list[int],
        status: str,
        user_id: int,
        actor: str = "user",
    ) -> int:
        """Bulk update task status."""
        if not task_ids:
            return 0

        tasks_before = []
        for tid in task_ids:
            task = await self.get_task(tid, user_id)
            if task:
                tasks_before.append((tid, task.to_dict()))

        count = await self.repo.bulk_update_status(task_ids, status, user_id)

        # Cancel reminders for completed/cancelled
        if status in (TaskStatus.DONE.value, TaskStatus.CANCELLED.value):
            for tid, _ in tasks_before:
                await self.reminder_repo.cancel_reminders_for_entity("task", tid)

        # Log actions
        async with self.action_log.action_group(actor=actor) as ctx:
            for tid, before in tasks_before:
                task = await self.repo.get_by_id(tid)
                if task:
                    ctx.log("update", "task", tid, before, task.to_dict())

        return count

    async def get_project_tasks(self, project_id: int) -> list[Task]:
        """Get all tasks for a project."""
        return await self.repo.get_project_tasks(project_id)

    async def get_recurring_tasks(self, user_id: int) -> list[Task]:
        """Get tasks with recurrence rules."""
        return await self.repo.get_recurring_tasks(user_id)

    async def _create_task_reminders(self, task: Task) -> None:
        """Create reminders for a task based on due_at and reminder_mode."""
        if not task.due_at or task.reminder_mode == "off":
            return

        # Simple reminder: at due time
        from app.config import get_settings

        tz = get_settings().TIMEZONE
        await self.reminder_repo.create_reminder(
            user_id=task.user_id,
            entity_type="task",
            entity_id=task.id,
            message_text=f"{task.title}\nДедлайн: {format_local(task.due_at, tz)}",
            scheduled_at=task.due_at,
        )

        # Additional reminder: 1 hour before (if due > 1 hour from now)
        from datetime import timedelta
        one_hour_before = task.due_at - timedelta(hours=1)
        # SQLite returns naive datetimes (stored as UTC); compare with naive UTC "now"
        now_naive = utcnow().replace(tzinfo=None)
        if one_hour_before > now_naive:
            await self.reminder_repo.create_reminder(
                user_id=task.user_id,
                entity_type="task",
                entity_id=task.id,
                message_text=f"{task.title}\nЧерез час, дедлайн: {format_local(task.due_at, tz)}",
                scheduled_at=one_hour_before,
            )

        # Daily reminder for overdue tasks (if reminder_mode == auto)
        if task.reminder_mode == "auto":
            # This will be handled by scheduler checking overdue tasks
            pass

    async def parse_and_create_task(
        self,
        user_id: int,
        text: str,
        actor: str = "user",
    ) -> Task | None:
        """Parse natural language text and create task."""
        # Try to extract due date
        due_at = parse_datetime_flexible(text)

        # Clean title (remove time expressions)
        import re
        title = text
        time_patterns = [
            r"\s+(в|к|на)\s+\d{1,2}[:.]\d{2}",
            r"\s+(завтра|послезавтра|через\s+\d+\s*(дней?|часов?|мин))",
            r"\s+(понедельник|вторник|среда|четверг|пятница|суббота|воскресенье)\b",
        ]
        for pattern in time_patterns:
            title = re.split(pattern, title, flags=re.IGNORECASE)[0].strip()

        if not title:
            title = text

        data = TaskCreate(
            title=title,
            due_at=due_at,
            priority=2,
            reminder_mode="auto",
        )

        return await self.create_task(user_id, data, actor)