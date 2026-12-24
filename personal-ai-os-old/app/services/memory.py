"""AI Memory Service - Long-term memory management."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AIMemory
from app.db.repositories.actions import ActionRepository
from app.db.repositories.memory import MemoryRepository
from app.services.action_log import ActionLogService


class MemoryService:
    """Service for managing long-term AI memory."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = MemoryRepository(session)
        self.action_repo = ActionRepository(session)
        self.action_log = ActionLogService(session)

    async def create_memory(
        self,
        user_id: int,
        memory_type: str,
        content: str,
        confidence: float = 1.0,
        actor: str = "ai",
    ) -> AIMemory:
        """Create a new memory entry."""
        memory = await self.repo.create(
            user_id=user_id,
            memory_type=memory_type,
            content=content,
            confidence=confidence,
            active=True,
        )

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("create", "memory", memory.id, None, memory.to_dict())

        return memory

    async def get_memory(self, memory_id: int, user_id: int) -> AIMemory | None:
        """Get memory by ID with ownership check."""
        memory = await self.repo.get_by_id(memory_id)
        if memory and memory.user_id == user_id and memory.deleted_at is None:
            return memory
        return None

    async def update_memory(
        self,
        memory_id: int,
        user_id: int,
        content: str | None = None,
        confidence: float | None = None,
        active: bool | None = None,
        actor: str = "ai",
    ) -> AIMemory | None:
        """Update a memory entry."""
        memory = await self.get_memory(memory_id, user_id)
        if not memory:
            return None

        before = memory.to_dict()

        if content is not None:
            memory.content = content
        if confidence is not None:
            memory.confidence = confidence
        if active is not None:
            memory.active = active

        await self.session.flush()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("update", "memory", memory.id, before, memory.to_dict())

        return memory

    async def delete_memory(
        self,
        memory_id: int,
        user_id: int,
        actor: str = "user",
    ) -> bool:
        """Soft delete a memory."""
        memory = await self.get_memory(memory_id, user_id)
        if not memory:
            return False

        before = memory.to_dict()

        from app.core.time import utcnow
        memory.deleted_at = utcnow()
        await self.session.flush()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("delete", "memory", memory.id, before, None)

        return True

    async def deactivate_memory(
        self,
        memory_id: int,
        user_id: int,
        actor: str = "user",
    ) -> AIMemory | None:
        """Deactivate memory (set active=False)."""
        return await self.update_memory(memory_id, user_id, active=False, actor=actor)

    async def get_memories(
        self,
        user_id: int,
        *,
        memory_type: str | None = None,
        active_only: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AIMemory]:
        """Get memories with filters."""
        return await self.repo.get_user_memories(
            user_id,
            memory_type=memory_type,
            active_only=active_only,
            limit=limit,
            offset=offset,
        )

    async def get_facts_for_context(
        self,
        user_id: int,
        limit: int = 20,
    ) -> list[AIMemory]:
        """Get high-confidence facts for AI context injection."""
        return await self.repo.get_facts_for_context(user_id, limit)

    async def get_active_memories(
        self,
        user_id: int,
        memory_type: str | None = None,
    ) -> list[AIMemory]:
        """Get all active memories for AI context."""
        return await self.repo.get_active_memories(user_id, memory_type)

    async def search_memories(
        self,
        user_id: int,
        query: str,
        *,
        limit: int = 20,
    ) -> list[AIMemory]:
        """Simple text search in memories."""

        stmt = (
            select(AIMemory)
            .where(AIMemory.user_id == user_id)
            .where(AIMemory.active == True)
            .where(AIMemory.deleted_at.is_(None))
            .where(AIMemory.content.ilike(f"%{query}%"))
            .order_by(AIMemory.confidence.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_memories(
        self,
        user_id: int,
        *,
        memory_type: str | None = None,
    ) -> int:
        """Count user memories."""
        return await self.repo.count_user_memories(user_id, memory_type=memory_type)