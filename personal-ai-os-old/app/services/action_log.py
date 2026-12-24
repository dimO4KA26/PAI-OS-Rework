"""Action Log Service - Records all mutations and provides deterministic Undo."""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ActionLog
from app.db.repositories.actions import ActionRepository


class ActionLogService:
    """Service for recording action history and performing undo operations."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = ActionRepository(session)

    def _generate_correlation_id(self) -> str:
        """Generate a unique correlation ID for grouping related actions."""
        return str(uuid.uuid4())[:8]

    @asynccontextmanager
    async def action_group(self, actor: str = "user"):
        """Context manager for grouping multiple actions under one correlation_id."""
        correlation_id = self._generate_correlation_id()

        class ActionContext:
            def __init__(self, service: ActionLogService, correlation_id: str):
                self.service = service
                self.correlation_id = correlation_id
                self.pending_actions = []

            def log(
                self,
                action_type: str,
                entity_type: str,
                entity_id: int,
                before_json: dict | None,
                after_json: dict | None,
            ) -> None:
                """Log an action (sync, adds to pending for later flush)."""
                self.pending_actions.append({
                    "correlation_id": self.correlation_id,
                    "action_type": action_type,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "before_json": before_json,
                    "after_json": after_json,
                    "actor": actor,
                })

        ctx = ActionContext(self, correlation_id)
        yield ctx
        # Flush all pending actions
        for action_data in ctx.pending_actions:
            await self.repo.log_action(**action_data)
        await self.session.flush()

    async def log_create(
        self,
        entity_type: str,
        entity_id: int,
        after_json: dict,
        actor: str = "user",
        correlation_id: str | None = None,
    ) -> ActionLog:
        """Log a create action."""
        cid = correlation_id or self._generate_correlation_id()
        return await self.repo.log_action(
            correlation_id=cid,
            action_type="create",
            entity_type=entity_type,
            entity_id=entity_id,
            before_json=None,
            after_json=after_json,
            actor=actor,
        )

    async def log_update(
        self,
        entity_type: str,
        entity_id: int,
        before_json: dict,
        after_json: dict,
        actor: str = "user",
        correlation_id: str | None = None,
    ) -> ActionLog:
        """Log an update action."""
        cid = correlation_id or self._generate_correlation_id()
        return await self.repo.log_action(
            correlation_id=cid,
            action_type="update",
            entity_type=entity_type,
            entity_id=entity_id,
            before_json=before_json,
            after_json=after_json,
            actor=actor,
        )

    async def log_delete(
        self,
        entity_type: str,
        entity_id: int,
        before_json: dict,
        actor: str = "user",
        correlation_id: str | None = None,
    ) -> ActionLog:
        """Log a delete (soft delete) action."""
        cid = correlation_id or self._generate_correlation_id()
        return await self.repo.log_action(
            correlation_id=cid,
            action_type="delete",
            entity_type=entity_type,
            entity_id=entity_id,
            before_json=before_json,
            after_json=None,
            actor=actor,
        )

    async def log_restore(
        self,
        entity_type: str,
        entity_id: int,
        after_json: dict,
        actor: str = "user",
        correlation_id: str | None = None,
    ) -> ActionLog:
        """Log a restore action."""
        cid = correlation_id or self._generate_correlation_id()
        return await self.repo.log_action(
            correlation_id=cid,
            action_type="restore",
            entity_type=entity_type,
            entity_id=entity_id,
            before_json=None,
            after_json=after_json,
            actor=actor,
        )

    async def undo_last_action(self, *, entity_type: str | None = None, entity_id: int | None = None) -> tuple[bool, str, int]:
        """
        Undo the last action (or last action for a specific entity).
        Performs actual data restoration based on action.before_json.
        Returns (success, message, count).
        """
        if entity_type and entity_id:
            action = await self.repo.get_last_action(entity_type=entity_type, entity_id=entity_id)
        else:
            actions = await self.repo.get_undo_candidates(limit=1)
            action = actions[0] if actions else None

        if not action:
            return False, "Нет действий для отмены", 0

        if action.reversed_at:
            return False, "Это действие уже отменено", 0

        # Perform actual undo based on action type
        success = await self._perform_undo(action)
        
        if success:
            # Mark as reversed
            await self.repo.mark_reversed(action.id)
            return True, f"Отменено действие {action.action_type} над {action.entity_type}#{action.entity_id}", 1
        else:
            return False, f"Не удалось отменить действие {action.action_type}", 0
    
    async def _apply_before_fields(self, entity, before_json: dict) -> None:
        """Restore an entity's columns from a to_dict() snapshot.

        to_dict() serializes datetimes as ISO strings, so convert them back to
        naive UTC datetimes before assigning them to DateTime columns.
        """
        from datetime import UTC, datetime

        from sqlalchemy import DateTime, inspect

        mapper = inspect(type(entity))
        for key, value in before_json.items():
            if key in ("id", "user_id", "created_at") or not hasattr(entity, key):
                continue
            column = mapper.columns.get(key)
            if isinstance(value, str) and column is not None and isinstance(column.type, DateTime):
                try:
                    parsed = datetime.fromisoformat(value)
                except ValueError:
                    continue
                if parsed.tzinfo is not None:
                    parsed = parsed.astimezone(UTC).replace(tzinfo=None)
                value = parsed
            setattr(entity, key, value)

    async def _restore_task_reminders_if_needed(self, task) -> None:
        """Re-create future reminders for an active task when none are pending."""
        from datetime import UTC

        from app.core.time import utcnow
        from app.db.models import TaskStatus
        from app.db.repositories.reminders import ReminderRepository

        if task.deleted_at is not None:
            return
        if task.status in (TaskStatus.DONE.value, TaskStatus.CANCELLED.value):
            return
        if not task.due_at or task.reminder_mode == "off":
            return

        due = task.due_at
        if due.tzinfo is not None:
            due = due.astimezone(UTC).replace(tzinfo=None)
        if due <= utcnow().replace(tzinfo=None):
            return

        repo = ReminderRepository(self.session)
        pending = await repo.get_user_reminders(
            task.user_id,
            status="pending",
            entity_type="task",
            entity_id=task.id,
            limit=10,
        )
        if pending:
            return

        from app.services.tasks import TaskService

        await TaskService(self.session)._create_task_reminders(task)

    async def _perform_undo(self, action: ActionLog) -> bool:
        """Perform the actual undo operation based on action type and before_json."""
        from app.core.time import utcnow
        from app.db.models import Entry, Task
        from app.db.repositories.reminders import ReminderRepository

        if action.action_type == "create":
            # Undo create = delete the entity
            if action.entity_type == "entry":
                entry = await self.session.get(Entry, action.entity_id)
                if entry and entry.deleted_at is None:
                    entry.deleted_at = utcnow().replace(tzinfo=None)
                    await self.session.flush()
                    return True
            elif action.entity_type == "task":
                task = await self.session.get(Task, action.entity_id)
                if task and task.deleted_at is None:
                    task.deleted_at = utcnow().replace(tzinfo=None)
                    await ReminderRepository(self.session).cancel_reminders_for_entity("task", task.id)
                    await self.session.flush()
                    return True

        elif action.action_type == "update":
            # Undo update = restore before_json
            if action.before_json:
                if action.entity_type == "entry":
                    entry = await self.session.get(Entry, action.entity_id)
                    if entry and entry.deleted_at is None:
                        await self._apply_before_fields(entry, action.before_json)
                        await self.session.flush()
                        return True
                elif action.entity_type == "task":
                    task = await self.session.get(Task, action.entity_id)
                    if task and task.deleted_at is None:
                        await self._apply_before_fields(task, action.before_json)
                        await self.session.flush()
                        await self._restore_task_reminders_if_needed(task)
                        return True

        elif action.action_type == "delete" and action.before_json:
            # Undo delete = restore the entity (soft undelete)
            if action.entity_type == "entry":
                entry = await self.session.get(Entry, action.entity_id)
                if entry:
                    entry.deleted_at = None
                    await self.session.flush()
                    return True
            elif action.entity_type == "task":
                task = await self.session.get(Task, action.entity_id)
                if task:
                    task.deleted_at = None
                    await self.session.flush()
                    await self._restore_task_reminders_if_needed(task)
                    return True

        return False

    async def undo_by_correlation_id(self, correlation_id: str) -> tuple[bool, str, int]:
        """
        Undo all actions in a correlation group (bulk undo).
        Returns (success, message, count).
        """
        actions = await self.repo.get_actions_by_correlation(correlation_id)
        if not actions:
            return False, "Группа действий не найдена или уже отменена", 0

        count = await self.repo.mark_batch_reversed(correlation_id)
        return True, f"Отменено {count} действий", count

    async def get_history(self, limit: int = 20) -> list[ActionLog]:
        """Get recent action history."""
        return await self.repo.get_recent_actions(limit=limit)

    async def get_entity_history(self, entity_type: str, entity_id: int, limit: int = 10) -> list[ActionLog]:
        """Get action history for a specific entity."""
        return await self.repo.get_actions_for_entity(entity_type, entity_id, limit)