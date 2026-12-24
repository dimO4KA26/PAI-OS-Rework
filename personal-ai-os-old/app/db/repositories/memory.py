"""Repository for AI Memory operations."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AIMemory, MemoryType
from app.db.repositories.base import BaseRepository


class MemoryRepository(BaseRepository[AIMemory]):
    """Repository for AI Memory operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, AIMemory)

    async def get_user_memories(
        self,
        user_id: int,
        *,
        memory_type: str | None = None,
        active_only: bool = True,
        include_deleted: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AIMemory]:
        """Get memories for a user."""
        stmt = select(AIMemory).where(AIMemory.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(AIMemory.deleted_at.is_(None))

        if active_only:
            stmt = stmt.where(AIMemory.active == True)

        if memory_type:
            stmt = stmt.where(AIMemory.memory_type == memory_type)

        stmt = stmt.order_by(AIMemory.confidence.desc(), AIMemory.created_at.desc())
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_user_memories(
        self,
        user_id: int,
        *,
        memory_type: str | None = None,
        active_only: bool = True,
        include_deleted: bool = False,
    ) -> int:
        """Count user memories."""
        stmt = select(func.count(AIMemory.id)).where(AIMemory.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(AIMemory.deleted_at.is_(None))

        if active_only:
            stmt = stmt.where(AIMemory.active == True)

        if memory_type:
            stmt = stmt.where(AIMemory.memory_type == memory_type)

        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def get_active_memories(self, user_id: int, memory_type: str | None = None) -> list[AIMemory]:
        """Get all active memories for a user (for AI context)."""
        return await self.get_user_memories(user_id, memory_type=memory_type, active_only=True, include_deleted=False)

    async def get_facts_for_context(self, user_id: int, limit: int = 20) -> list[AIMemory]:
        """Get high-confidence facts for AI context injection."""
        stmt = (
            select(AIMemory)
            .where(AIMemory.user_id == user_id)
            .where(AIMemory.active == True)
            .where(AIMemory.deleted_at.is_(None))
            .where(AIMemory.memory_type.in_([MemoryType.FACT.value, MemoryType.PREFERENCE.value, MemoryType.GOAL.value]))
            .order_by(AIMemory.confidence.desc(), AIMemory.updated_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def deactivate_memory(self, memory_id: int, user_id: int) -> AIMemory | None:
        """Soft deactivate a memory (set active=False)."""
        memory = await self.get_by_id(memory_id)
        if memory and memory.user_id == user_id and memory.deleted_at is None:
            memory.active = False
            await self.session.flush()
            return memory
        return None