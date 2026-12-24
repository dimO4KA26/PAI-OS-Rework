"""Repository for Reminder operations."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Reminder, ReminderStatus
from app.db.repositories.base import BaseRepository


class ReminderRepository(BaseRepository[Reminder]):
    """Repository for Reminder operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Reminder)

    async def get_pending_reminders(
        self, *, before: datetime | None = None, limit: int = 100
    ) -> list[Reminder]:
        """Get pending reminders scheduled before a given time (for scheduler)."""
        from app.core.time import ensure_utc, utcnow

        if before is None:
            before = utcnow().replace(tzinfo=None)
        else:
            before = ensure_utc(before).replace(tzinfo=None)

        stmt = (
            select(Reminder)
            .where(Reminder.status == ReminderStatus.PENDING.value)
            .where(Reminder.scheduled_at <= before)
            .order_by(Reminder.scheduled_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_user_reminders(
        self,
        user_id: int,
        *,
        status: str | None = None,
        entity_type: str | None = None,
        entity_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Reminder]:
        """Get reminders for a user."""
        stmt = select(Reminder).where(Reminder.user_id == user_id)

        if status:
            stmt = stmt.where(Reminder.status == status)

        if entity_type:
            stmt = stmt.where(Reminder.entity_type == entity_type)

        if entity_id:
            stmt = stmt.where(Reminder.entity_id == entity_id)

        stmt = stmt.order_by(Reminder.scheduled_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_sent(self, reminder_id: int) -> Reminder | None:
        """Mark reminder as sent."""
        from app.core.time import utcnow

        return await self.update(
            reminder_id,
            status=ReminderStatus.SENT.value,
            sent_at=utcnow().replace(tzinfo=None),
        )

    async def mark_failed(self, reminder_id: int) -> Reminder | None:
        """Mark reminder as failed."""
        return await self.update(reminder_id, status=ReminderStatus.FAILED.value)

    async def cancel_reminders_for_entity(
        self, entity_type: str, entity_id: int
    ) -> int:
        """Cancel all pending reminders for an entity."""
        from sqlalchemy import update

        stmt = (
            update(Reminder)
            .where(Reminder.entity_type == entity_type)
            .where(Reminder.entity_id == entity_id)
            .where(Reminder.status == ReminderStatus.PENDING.value)
            .values(status=ReminderStatus.CANCELLED.value)
        )
        result = await self.session.execute(stmt)
        return result.rowcount

    async def create_reminder(
        self,
        user_id: int,
        entity_type: str,
        entity_id: int,
        message_text: str,
        scheduled_at: datetime,
    ) -> Reminder:
        """Create a new reminder."""
        return await self.create(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            message_text=message_text,
            scheduled_at=scheduled_at,
            status=ReminderStatus.PENDING.value,
        )