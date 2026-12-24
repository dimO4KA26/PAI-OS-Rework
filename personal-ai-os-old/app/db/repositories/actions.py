"""Repository for Action Log operations (undo/history)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ActionLog
from app.db.repositories.base import BaseRepository


class ActionRepository(BaseRepository[ActionLog]):
    """Repository for Action Log operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, ActionLog)

    async def log_action(
        self,
        *,
        correlation_id: str,
        action_type: str,
        entity_type: str,
        entity_id: int,
        before_json: dict | None = None,
        after_json: dict | None = None,
        actor: str = "user",
    ) -> ActionLog:
        """Record an action in the log."""
        action = ActionLog(
            correlation_id=correlation_id,
            action_type=action_type,
            entity_type=entity_type,
            entity_id=entity_id,
            before_json=before_json,
            after_json=after_json,
            actor=actor,
        )
        self.session.add(action)
        await self.session.flush()
        return action

    async def get_recent_actions(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        entity_type: str | None = None,
        entity_id: int | None = None,
        correlation_id: str | None = None,
        include_reversed: bool = False,
    ) -> list[ActionLog]:
        """Get recent actions with filters."""
        stmt = select(ActionLog)

        if not include_reversed:
            stmt = stmt.where(ActionLog.reversed_at.is_(None))

        if entity_type:
            stmt = stmt.where(ActionLog.entity_type == entity_type)

        if entity_id:
            stmt = stmt.where(ActionLog.entity_id == entity_id)

        if correlation_id:
            stmt = stmt.where(ActionLog.correlation_id == correlation_id)

        stmt = stmt.order_by(ActionLog.created_at.desc(), ActionLog.id.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_last_action(self, *, entity_type: str | None = None, entity_id: int | None = None) -> ActionLog | None:
        """Get the last non-reversed action."""
        stmt = select(ActionLog).where(ActionLog.reversed_at.is_(None))

        if entity_type:
            stmt = stmt.where(ActionLog.entity_type == entity_type)

        if entity_id:
            stmt = stmt.where(ActionLog.entity_id == entity_id)

        stmt = stmt.order_by(ActionLog.created_at.desc(), ActionLog.id.desc()).limit(1)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_actions_for_entity(
        self,
        entity_type: str,
        entity_id: int,
        limit: int = 10,
        include_reversed: bool = True,
    ) -> list[ActionLog]:
        """Get action history for a specific entity (newest first)."""
        stmt = select(ActionLog).where(
            ActionLog.entity_type == entity_type,
            ActionLog.entity_id == entity_id,
        )
        if not include_reversed:
            stmt = stmt.where(ActionLog.reversed_at.is_(None))
        stmt = stmt.order_by(ActionLog.created_at.desc(), ActionLog.id.desc()).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_actions_by_correlation(
        self, correlation_id: str, *, include_reversed: bool = False
    ) -> list[ActionLog]:
        """Get all actions for a correlation ID (group of related changes)."""
        stmt = select(ActionLog).where(ActionLog.correlation_id == correlation_id)

        if not include_reversed:
            stmt = stmt.where(ActionLog.reversed_at.is_(None))

        stmt = stmt.order_by(ActionLog.created_at.asc(), ActionLog.id.asc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_reversed(self, action_id: int) -> ActionLog | None:
        """Mark an action as reversed (undone)."""
        from app.core.time import utcnow

        return await self.update(action_id, reversed_at=utcnow())

    async def mark_batch_reversed(self, correlation_id: str) -> int:
        """Mark all actions in a correlation group as reversed."""
        from sqlalchemy import update

        from app.core.time import utcnow

        stmt = (
            update(ActionLog)
            .where(ActionLog.correlation_id == correlation_id)
            .where(ActionLog.reversed_at.is_(None))
            .values(reversed_at=utcnow())
        )
        result = await self.session.execute(stmt)
        return result.rowcount

    async def get_undo_candidates(self, limit: int = 10) -> list[ActionLog]:
        """Get actions that can be undone (non-reversed, in reverse chronological order)."""
        stmt = (
            select(ActionLog)
            .where(ActionLog.reversed_at.is_(None))
            .order_by(ActionLog.created_at.desc(), ActionLog.id.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())