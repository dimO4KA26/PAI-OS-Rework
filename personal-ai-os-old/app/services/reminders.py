"""Reminders Service - Create and manage reminders (independent of AI)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import format_local, utcnow
from app.db.models import Reminder, ReminderStatus, Task
from app.db.repositories.reminders import ReminderRepository
from app.db.repositories.tasks import TaskRepository
from app.services.action_log import ActionLogService

logger = logging.getLogger(__name__)


class ReminderService:
    """Service for creating and managing reminders."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = ReminderRepository(session)
        self.task_repo = TaskRepository(session)
        self.action_log = ActionLogService(session)

    async def create_reminder(
        self,
        user_id: int,
        entity_type: str,
        entity_id: int,
        message_text: str,
        scheduled_at: datetime,
    ) -> Reminder:
        """Create a new reminder."""
        from app.core.time import to_storage_utc

        reminder = await self.repo.create_reminder(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            message_text=message_text,
            scheduled_at=to_storage_utc(scheduled_at),
        )

        return reminder

    async def create_task_reminder(self, task: Task) -> list[Reminder]:
        """Create reminders for a task based on its due_at and reminder_mode."""
        if not task.due_at or task.reminder_mode == "off":
            return []

        reminders = []

        # Main reminder at due time
        from app.config import get_settings

        tz = get_settings().TIMEZONE
        reminder = await self.create_reminder(
            user_id=task.user_id,
            entity_type="task",
            entity_id=task.id,
            message_text=f"{task.title}\nДедлайн: {format_local(task.due_at, tz)}",
            scheduled_at=task.due_at,
        )
        reminders.append(reminder)

        # 1 hour before reminder
        one_hour_before = task.due_at - timedelta(hours=1)
        # DB stores naive UTC datetimes; compare with naive UTC "now"
        if one_hour_before > utcnow().replace(tzinfo=None):
            reminder = await self.create_reminder(
                user_id=task.user_id,
                entity_type="task",
                entity_id=task.id,
                message_text=f"{task.title}\nЧерез час, дедлайн: {format_local(task.due_at, tz)}",
                scheduled_at=one_hour_before,
            )
            reminders.append(reminder)

        # Daily summary reminder (if task is overdue and reminder_mode == auto)
        if task.reminder_mode == "auto":
            # This will be handled by scheduler checking overdue tasks
            pass

        return reminders

    async def create_custom_reminder(
        self,
        user_id: int,
        message_text: str,
        scheduled_at: datetime,
    ) -> Reminder:
        """Create a standalone custom reminder."""
        return await self.create_reminder(
            user_id=user_id,
            entity_type="custom",
            entity_id=0,  # No specific entity
            message_text=message_text,
            scheduled_at=scheduled_at,
        )

    async def send_reminder(self, reminder: Reminder) -> bool:
        """Mark reminder as sent (actual sending done by bot)."""
        updated = await self.repo.mark_sent(reminder.id)
        return updated is not None

    async def fail_reminder(self, reminder: Reminder) -> bool:
        """Mark reminder as failed."""
        updated = await self.repo.mark_failed(reminder.id)
        return updated is not None

    async def send_pending_reminders(self, limit: int = 100) -> int:
        """Send all due pending reminders via Telegram and mark them as sent/failed."""
        from app.bot.loader import get_bot
        from app.db.repositories.users import UserRepository

        pending = await self.repo.get_pending_reminders(limit=limit)
        if not pending:
            return 0

        try:
            bot = get_bot()
        except RuntimeError as exc:
            logger.warning("Cannot send reminders: %s", exc)
            return 0

        users = UserRepository(self.session)
        sent = 0
        for reminder in pending:
            user = await users.get_by_telegram_id(reminder.user_id) or await users.get_by_id(reminder.user_id)
            if user is None:
                logger.warning("Reminder %s references unknown user %s", reminder.id, reminder.user_id)
                await self.fail_reminder(reminder)
                continue
            try:
                await bot.send_message(user.telegram_id, f"⏰ <b>Напоминание</b>\n\n{reminder.message_text}")
                await self.send_reminder(reminder)
                sent += 1
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to send reminder %s: %s", reminder.id, exc)
                await self.fail_reminder(reminder)

        await self.session.flush()
        return sent

    async def cancel_reminders_for_task(self, task_id: int) -> int:
        """Cancel all pending reminders for a task."""
        return await self.repo.cancel_reminders_for_entity("task", task_id)

    async def get_pending_reminders(self, before: datetime | None = None, limit: int = 100) -> list[Reminder]:
        """Get pending reminders ready to send."""
        return await self.repo.get_pending_reminders(before=before, limit=limit)

    async def get_user_reminders(
        self,
        user_id: int,
        *,
        status: str | None = None,
        entity_type: str | None = None,
        entity_id: int | None = None,
        limit: int = 50,
    ) -> list[Reminder]:
        """Get user's reminders."""
        return await self.repo.get_user_reminders(
            user_id,
            status=status,
            entity_type=entity_type,
            entity_id=entity_id,
            limit=limit,
        )

    async def cleanup_old_reminders(self, days: int = 30) -> int:
        """Delete old sent/failed/cancelled reminders."""
        from sqlalchemy import delete

        cutoff = utcnow() - timedelta(days=days)
        stmt = delete(Reminder).where(
            Reminder.status.in_([ReminderStatus.SENT.value, ReminderStatus.FAILED.value, ReminderStatus.CANCELLED.value]),
            Reminder.created_at < cutoff,
        )
        result = await self.session.execute(stmt)
        return result.rowcount