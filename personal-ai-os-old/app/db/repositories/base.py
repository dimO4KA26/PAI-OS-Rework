"""Base repository with common CRUD operations."""
from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Base

ModelType = TypeVar("ModelType", bound=Base)


class BaseRepository[ModelType: Base]:
    """Base repository with common database operations."""

    def __init__(self, session: AsyncSession, model: type[ModelType]):
        self.session = session
        self.model = model

    async def get_by_id(self, id_: int) -> ModelType | None:
        """Get entity by primary key."""
        return await self.session.get(self.model, id_)

    async def get_all(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        order_by: str = "id",
        descending: bool = False,
        **filters: Any,
    ) -> list[ModelType]:
        """Get all entities with optional filtering and pagination."""
        stmt = select(self.model)

        # Apply filters
        for key, value in filters.items():
            if hasattr(self.model, key):
                stmt = stmt.where(getattr(self.model, key) == value)

        # Apply ordering
        order_col = getattr(self.model, order_by, self.model.id)
        if descending:
            stmt = stmt.order_by(order_col.desc())
        else:
            stmt = stmt.order_by(order_col.asc())

        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count(self, **filters: Any) -> int:
        """Count entities matching filters."""
        from sqlalchemy import func

        stmt = select(func.count(self.model.id))
        for key, value in filters.items():
            if hasattr(self.model, key):
                stmt = stmt.where(getattr(self.model, key) == value)
        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def create(self, **kwargs: Any) -> ModelType:
        """Create new entity."""
        entity = self.model(**kwargs)
        self.session.add(entity)
        await self.session.flush()
        return entity

    async def update(self, id_: int, **kwargs: Any) -> ModelType | None:
        """Update entity by ID."""
        entity = await self.get_by_id(id_)
        if entity is None:
            return None
        for key, value in kwargs.items():
            if hasattr(entity, key):
                setattr(entity, key, value)
        await self.session.flush()
        return entity

    async def delete(self, id_: int, hard: bool = False) -> bool:
        """Delete entity (soft delete by default if model supports it)."""
        entity = await self.get_by_id(id_)
        if entity is None:
            return False

        if not hard and hasattr(entity, "deleted_at"):
            from app.core.time import utcnow

            entity.deleted_at = utcnow()
            await self.session.flush()
            return True
        elif hard:
            await self.session.delete(entity)
            await self.session.flush()
            return True
        return False

    async def restore(self, id_: int) -> ModelType | None:
        """Restore soft-deleted entity."""
        entity = await self.get_by_id(id_)
        if entity is not None and hasattr(entity, "deleted_at"):
            entity.deleted_at = None
            await self.session.flush()
            return entity
        return None