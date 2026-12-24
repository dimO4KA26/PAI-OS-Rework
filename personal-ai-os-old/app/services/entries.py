"""Entries Service - CRUD operations for universal cards."""
from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Entry
from app.db.repositories.actions import ActionRepository
from app.db.repositories.entries import EntryRepository
from app.schemas.entries import EntryCreate, EntryUpdate
from app.services import posters
from app.services.action_log import ActionLogService

logger = logging.getLogger(__name__)


class EntriesService:
    """Service for managing universal entries/cards."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = EntryRepository(session)
        self.action_repo = ActionRepository(session)
        self.action_log = ActionLogService(session)

    async def create_entry(
        self,
        user_id: int,
        data: EntryCreate | None = None,
        actor: str = "user",
        **kwargs,
    ) -> Entry:
        """Create a new entry."""
        # Support both schema object and keyword arguments
        if data is None:
            data = EntryCreate(**kwargs)

        image_url = data.image_url
        if (
            image_url is None
            and data.type in posters.AUTO_IMAGE_TYPES
            and get_settings().AUTO_IMAGE_FETCH
        ):
            fetched = await posters.fetch_poster(data.type, data.title)
            if fetched:
                image_url = fetched

        entry = await self.repo.create(
            user_id=user_id,
            type=data.type,
            title=data.title,
            description=data.description,
            status_id=data.status_id,
            priority=data.priority,
            source=data.source,
            source_url=str(data.source_url) if data.source_url else None,
            image_url=str(image_url) if image_url else None,
            tags_json=data.tags,
            details_json=data.details,
            personal_notes=data.personal_notes,
            confidence=data.confidence,
            needs_ai_processing=data.needs_ai_processing,
            raw_input=data.raw_input,
        )

        # Log action
        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("create", "entry", entry.id, None, entry.to_dict())

        return entry

    async def get_entry(self, entry_id: int, user_id: int) -> Entry | None:
        """Get entry by ID (with ownership check)."""
        entry = await self.repo.get_by_id(entry_id)
        if entry and entry.user_id == user_id and entry.deleted_at is None:
            return entry
        return None

    async def update_entry(
        self,
        user_id: int,
        entry_id: int,
        data: EntryUpdate | None = None,
        actor: str = "user",
        **kwargs,
    ) -> Entry | None:
        """Update an entry."""
        # Support both schema object and keyword arguments
        if data is None:
            data = EntryUpdate(**kwargs)
        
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
        
        entry = await self.get_entry(entry_id, user_id)
        if not entry:
            return None

        # Capture before state
        before = entry.to_dict()
        title_before = entry.title
        type_before = entry.type

        # Apply updates
        for key, value in update_data.items():
            if key == "tags":
                entry.tags_json = value or []
                continue
            if key == "details":
                entry.details_json = value or {}
                continue
            if hasattr(entry, key):
                if key in ("source_url", "image_url") and value:
                    value = str(value)
                setattr(entry, key, value)

        # Refresh the auto-selected poster when the title/type changes and the
        # caller did not explicitly supply an image_url.
        if (
            "image_url" not in update_data
            and (entry.title != title_before or entry.type != type_before)
            and entry.type in posters.AUTO_IMAGE_TYPES
            and get_settings().AUTO_IMAGE_FETCH
        ):
            try:
                entry.image_url = await posters.fetch_poster(entry.type, entry.title)
            except Exception:  # noqa: BLE001 - poster lookup must never block updates
                logger.warning("Auto poster refresh failed for entry %s", entry.id)

        await self.session.flush()

        # Log action
        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("update", "entry", entry.id, before, entry.to_dict())

        return entry

    async def delete_entry(
        self,
        entry_id: int,
        user_id: int,
        hard: bool = False,
        actor: str = "user",
    ) -> bool:
        """Soft delete an entry (or hard delete)."""
        entry = await self.get_entry(entry_id, user_id)
        if not entry:
            return False

        before = entry.to_dict()

        if hard:
            await self.session.delete(entry)
            await self.session.flush()
            after = None
        else:
            from app.core.time import utcnow
            entry.deleted_at = utcnow()
            await self.session.flush()
            after = entry.to_dict()

        # Log action
        async with self.action_log.action_group(actor=actor) as ctx:
            action_type = "delete" if not hard else "hard_delete"
            ctx.log(action_type, "entry", entry.id, before, after)

        return True

    async def restore_entry(
        self,
        user_id: int,
        entry_id: int,
        actor: str = "user",
    ) -> Entry | None:
        """Restore a soft-deleted entry."""
        entry = await self.repo.get_by_id(entry_id)
        if not entry or entry.user_id != user_id or entry.deleted_at is None:
            return None

        before = entry.to_dict()
        entry.deleted_at = None
        await self.session.flush()

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("restore", "entry", entry.id, before, entry.to_dict())

        return entry

    async def list_entries(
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
        """List entries with filters."""
        return await self.repo.get_user_entries(
            user_id,
            entry_type=entry_type,
            status_id=status_id,
            needs_ai=needs_ai,
            include_deleted=include_deleted,
            limit=limit,
            offset=offset,
        )

    async def search_entries(
        self,
        user_id: int,
        query: str,
        *,
        entry_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Entry]:
        """Full-text search entries."""
        if not query.strip():
            return []
        return await self.repo.search_fts(
            user_id,
            query,
            entry_type=entry_type,
            limit=limit,
            offset=offset,
        )

    async def get_inbox(
        self,
        user_id: int,
        limit: int = 50,
    ) -> list[Entry]:
        """Get entries needing AI processing."""
        return await self.repo.get_pending_ai_entries(user_id, limit=limit)

    async def mark_processed(
        self,
        user_id: int,
        entry_id: int,
        confidence: float = 1.0,
    ) -> Entry | None:
        """Mark entry as processed by AI."""
        entry = await self.get_entry(entry_id, user_id)
        if not entry:
            return None

        before = entry.to_dict()
        entry.needs_ai_processing = False
        entry.confidence = confidence
        await self.session.flush()

        async with self.action_log.action_group(actor="ai") as ctx:
            ctx.log("update", "entry", entry.id, before, entry.to_dict())

        return entry

    async def bulk_update_status(
        self,
        user_id: int,
        entry_ids: list[int],
        status_id: int,
    ) -> int:
        """Bulk update status for multiple entries."""
        return await self.repo.bulk_update_status(entry_ids, status_id, user_id)

    async def get_by_type(
        self,
        user_id: int,
        entry_type: str,
        *,
        include_deleted: bool = False,
    ) -> list[Entry]:
        """Get all entries of a specific type."""
        return await self.repo.get_by_type(user_id, entry_type, include_deleted=include_deleted)