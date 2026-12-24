"""Repository for Entry (universal cards) operations."""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Entry
from app.db.repositories.base import BaseRepository


class EntryRepository(BaseRepository[Entry]):
    """Repository for Entry operations with FTS5 search support."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Entry)

    async def get_user_entries(
        self,
        user_id: int,
        *,
        entry_type: str | None = None,
        status_id: int | None = None,
        needs_ai: bool | None = None,
        include_deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Entry]:
        """Get entries for a user with filters."""
        stmt = select(Entry).where(Entry.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Entry.deleted_at.is_(None))

        if entry_type:
            stmt = stmt.where(Entry.type == entry_type)

        if status_id is not None:
            stmt = stmt.where(Entry.status_id == status_id)

        if needs_ai is not None:
            stmt = stmt.where(Entry.needs_ai_processing == needs_ai)

        stmt = stmt.order_by(Entry.created_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_user_entries(
        self,
        user_id: int,
        *,
        entry_type: str | None = None,
        status_id: int | None = None,
        needs_ai: bool | None = None,
        include_deleted: bool = False,
    ) -> int:
        """Count user entries with filters."""

        stmt = select(func.count(Entry.id)).where(Entry.user_id == user_id)

        if not include_deleted:
            stmt = stmt.where(Entry.deleted_at.is_(None))

        if entry_type:
            stmt = stmt.where(Entry.type == entry_type)

        if status_id is not None:
            stmt = stmt.where(Entry.status_id == status_id)

        if needs_ai is not None:
            stmt = stmt.where(Entry.needs_ai_processing == needs_ai)

        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def search_fts(
        self,
        user_id: int,
        query: str,
        *,
        entry_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Entry]:
        """
        Full-text search using FTS5 virtual table.
        Returns entries ranked by relevance.
        """
        # Sanitize query for FTS5 (escape special characters)
        sanitized = query.replace('"', '""')
        fts_query = f'"{sanitized}"*'  # Prefix search

        # Use a simpler approach with text() for FTS5 query
        from sqlalchemy import text
        
        # FTS5 MATCH query - using text() for raw SQL
        fts_subquery = text("""
            SELECT entry_id, bm25(entries_fts) as rank
            FROM entries_fts
            WHERE entries_fts MATCH :query
            ORDER BY rank
            LIMIT :limit OFFSET :offset
        """)
        
        # Get matching entry IDs and ranks
        fts_result = await self.session.execute(
            fts_subquery, 
            {"query": fts_query, "limit": limit, "offset": offset}
        )
        fts_rows = fts_result.fetchall()
        
        if not fts_rows:
            return []
        
        entry_ids = [row[0] for row in fts_rows]
        
        # Fetch the actual entries in the same order
        stmt = (
            select(Entry)
            .where(Entry.id.in_(entry_ids))
            .where(Entry.user_id == user_id)
            .where(Entry.deleted_at.is_(None))
        )
        
        if entry_type:
            stmt = stmt.where(Entry.type == entry_type)
        
        # Order by the rank from FTS5
        # We'll reorder in Python since we need to maintain FTS5 rank order
        result = await self.session.execute(stmt)
        entries = list(result.scalars().all())
        
        # Reorder by FTS5 rank
        entry_dict = {e.id: e for e in entries}
        ordered_entries = [entry_dict[eid] for eid in entry_ids if eid in entry_dict]
        
        return ordered_entries

    async def search_simple(
        self,
        user_id: int,
        query: str,
        *,
        entry_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Entry]:
        """Simple LIKE-based search (fallback if FTS5 unavailable)."""
        search_term = f"%{query}%"
        stmt = (
            select(Entry)
            .where(Entry.user_id == user_id)
            .where(Entry.deleted_at.is_(None))
            .where(
                or_(
                    Entry.title.ilike(search_term),
                    Entry.description.ilike(search_term),
                    Entry.personal_notes.ilike(search_term),
                )
            )
        )

        if entry_type:
            stmt = stmt.where(Entry.type == entry_type)

        stmt = stmt.order_by(Entry.created_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_type(
        self, user_id: int, entry_type: str, *, include_deleted: bool = False
    ) -> list[Entry]:
        """Get all entries of a specific type for a user."""
        stmt = select(Entry).where(Entry.user_id == user_id).where(Entry.type == entry_type)

        if not include_deleted:
            stmt = stmt.where(Entry.deleted_at.is_(None))

        stmt = stmt.order_by(Entry.created_at.desc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_pending_ai_entries(self, user_id: int, limit: int = 50) -> list[Entry]:
        """Get entries that need AI processing."""
        stmt = (
            select(Entry)
            .where(Entry.user_id == user_id)
            .where(Entry.needs_ai_processing == True)
            .where(Entry.deleted_at.is_(None))
            .order_by(Entry.created_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_ai_processed(self, entry_id: int, confidence: float = 1.0) -> Entry | None:
        """Mark entry as processed by AI."""
        return await self.update(entry_id, needs_ai_processing=False, confidence=confidence)

    async def get_recent(
        self, user_id: int, days: int = 7, *, include_deleted: bool = False
    ) -> list[Entry]:
        """Get entries from the last N days."""
        from datetime import timedelta

        from app.core.time import utcnow

        cutoff = utcnow() - timedelta(days=days)
        stmt = (
            select(Entry)
            .where(Entry.user_id == user_id)
            .where(Entry.created_at >= cutoff)
        )

        if not include_deleted:
            stmt = stmt.where(Entry.deleted_at.is_(None))

        stmt = stmt.order_by(Entry.created_at.desc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_update_status(
        self, entry_ids: list[int], status_id: int, user_id: int
    ) -> int:
        """Bulk update status for multiple entries (with user ownership check)."""
        from sqlalchemy import update

        stmt = (
            update(Entry)
            .where(Entry.id.in_(entry_ids))
            .where(Entry.user_id == user_id)
            .where(Entry.deleted_at.is_(None))
            .values(status_id=status_id)
        )
        result = await self.session.execute(stmt)
        return result.rowcount