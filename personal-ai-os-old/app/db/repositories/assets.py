"""Repository for Temporary Asset operations."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AssetStatus, TemporaryAsset
from app.db.repositories.base import BaseRepository


class AssetRepository(BaseRepository[TemporaryAsset]):
    """Repository for Temporary Asset operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, TemporaryAsset)

    async def create_asset(
        self,
        user_id: int,
        telegram_file_id: str,
        local_path: str,
        media_type: str,
        ttl_hours: int = 24,
    ) -> TemporaryAsset:
        """Create a new temporary asset record."""
        from datetime import timedelta

        from app.core.time import utcnow

        expires_at = utcnow() + timedelta(hours=ttl_hours)
        return await self.create(
            user_id=user_id,
            telegram_file_id=telegram_file_id,
            local_path=local_path,
            media_type=media_type,
            status=AssetStatus.PENDING.value,
            expires_at=expires_at,
        )

    async def mark_processed(self, asset_id: int) -> TemporaryAsset | None:
        """Mark asset as processed."""
        return await self.update(asset_id, status=AssetStatus.PROCESSED.value)

    async def mark_failed(self, asset_id: int) -> TemporaryAsset | None:
        """Mark asset as failed."""
        return await self.update(asset_id, status=AssetStatus.FAILED.value)

    async def get_expired_assets(self, *, limit: int = 100) -> list[TemporaryAsset]:
        """Get expired assets that should be cleaned up."""
        from app.core.time import to_storage_utc, utcnow

        now = to_storage_utc(utcnow())
        stmt = (
            select(TemporaryAsset)
            .where(TemporaryAsset.expires_at <= now)
            .where(TemporaryAsset.deleted_at.is_(None))
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def cleanup_expired(self, *, limit: int = 100) -> int:
        """Soft-delete expired assets."""
        from sqlalchemy import update

        from app.core.time import to_storage_utc, utcnow

        now = to_storage_utc(utcnow())
        stmt = (
            update(TemporaryAsset)
            .where(TemporaryAsset.expires_at <= now)
            .where(TemporaryAsset.deleted_at.is_(None))
            .values(deleted_at=now)
        )
        result = await self.session.execute(stmt)
        return result.rowcount

    async def get_pending_assets(self, user_id: int, media_type: str | None = None) -> list[TemporaryAsset]:
        """Get pending assets for a user."""
        stmt = (
            select(TemporaryAsset)
            .where(TemporaryAsset.user_id == user_id)
            .where(TemporaryAsset.status == AssetStatus.PENDING.value)
            .where(TemporaryAsset.deleted_at.is_(None))
        )
        if media_type:
            stmt = stmt.where(TemporaryAsset.media_type == media_type)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())