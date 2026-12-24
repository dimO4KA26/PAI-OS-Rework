"""Repository for Project operations."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Project
from app.db.repositories.base import BaseRepository


class ProjectRepository(BaseRepository[Project]):
    """Repository for Project operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Project)

    async def get_user_projects(
        self,
        user_id: int,
        *,
        status: str | None = None,
        include_deleted: bool = False,
        include_archived: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Project]:
        """Get projects for a user with filters."""
        stmt = select(Project).where(Project.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Project.deleted_at.is_(None))

        if not include_archived:
            stmt = stmt.where(Project.status != "archived")

        if status:
            stmt = stmt.where(Project.status == status)

        stmt = stmt.order_by(Project.priority.asc(), Project.created_at.desc())
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_user_projects(
        self,
        user_id: int,
        *,
        status: str | None = None,
        include_deleted: bool = False,
    ) -> int:
        """Count user projects with filters."""
        stmt = select(func.count(Project.id)).where(Project.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Project.deleted_at.is_(None))

        if status:
            stmt = stmt.where(Project.status == status)

        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def get_active_projects(self, user_id: int) -> list[Project]:
        """Get active (non-archived, non-deleted) projects."""
        stmt = (
            select(Project)
            .where(Project.user_id == user_id)
            .where(Project.deleted_at.is_(None))
            .where(Project.status.in_(["active", "on_hold"]))
            .order_by(Project.priority.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())