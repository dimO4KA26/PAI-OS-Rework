"""Assets Service - Temporary file management with TTL cleanup."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.db.models import TemporaryAsset
from app.db.repositories.assets import AssetRepository
from app.services.action_log import ActionLogService

logger = logging.getLogger(__name__)


class AssetService:
    """Service for managing temporary media assets with automatic cleanup."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = AssetRepository(session)
        self.action_log = ActionLogService(session)

    async def register_download(
        self,
        user_id: int,
        telegram_file_id: str,
        local_path: str,
        media_type: str,
        ttl_hours: int = 24,
        actor: str = "system",
    ) -> TemporaryAsset:
        """Register a downloaded file for tracking and cleanup."""
        asset = await self.repo.create_asset(
            user_id=user_id,
            telegram_file_id=telegram_file_id,
            local_path=local_path,
            media_type=media_type,
            ttl_hours=ttl_hours,
        )

        async with self.action_log.action_group(actor=actor) as ctx:
            ctx.log("create", "asset", asset.id, None, asset.to_dict())

        return asset

    async def register_asset(
        self,
        user_id: int,
        telegram_file_id: str,
        local_path: str,
        media_type: str,
        ttl_hours: int = 24,
        actor: str = "system",
    ) -> TemporaryAsset:
        """Alias for register_download for backward compatibility."""
        return await self.register_download(user_id, telegram_file_id, local_path, media_type, ttl_hours, actor)

    async def mark_processed(self, asset_id: int) -> TemporaryAsset | None:
        """Mark asset as successfully processed."""
        asset = await self.repo.mark_processed(asset_id)
        if asset:
            async with self.action_log.action_group(actor="system") as ctx:
                ctx.log("update", "asset", asset.id, {"status": "pending"}, asset.to_dict())
        return asset

    async def mark_failed(self, asset_id: int) -> TemporaryAsset | None:
        """Mark asset as failed processing."""
        return await self.repo.mark_failed(asset_id)

    async def get_asset(self, asset_id: int) -> TemporaryAsset | None:
        """Get asset by ID."""
        return await self.repo.get_by_id(asset_id)

    async def get_pending_assets(self, user_id: int, media_type: str | None = None) -> list[TemporaryAsset]:
        """Get pending assets for a user."""
        return await self.repo.get_pending_assets(user_id, media_type)

    async def cleanup_expired(self, *, limit: int = 100) -> int:
        """
        Clean up expired assets:
        1. Soft delete expired records
        2. Delete physical files
        Returns count of cleaned up assets.
        """
        # Get expired assets before soft delete
        expired = await self.repo.get_expired_assets(limit=limit)
        if not expired:
            return 0

        [a.id for a in expired]
        file_paths = [a.local_path for a in expired if a.local_path and os.path.exists(a.local_path)]

        # Soft delete in DB
        deleted_count = await self.repo.cleanup_expired(limit=limit)

        # Delete physical files
        for path in file_paths:
            try:
                os.remove(path)
                logger.debug("Deleted expired asset file: %s", path)
            except OSError as e:
                logger.warning("Failed to delete asset file %s: %s", path, e)

        return deleted_count

    async def cleanup_orphaned_files(self, base_dir: str) -> int:
        """Find and delete orphaned files not in database."""
        if not os.path.exists(base_dir):
            return 0

        # Get all tracked file paths
        from sqlalchemy import select
        stmt = select(TemporaryAsset.local_path).where(TemporaryAsset.deleted_at.is_(None))
        result = await self.session.execute(stmt)
        tracked_paths = {str(p) for p in result.scalars().all()}

        # Find untracked files
        deleted = 0
        for root, dirs, files in os.walk(base_dir):
            for file in files:
                filepath = os.path.join(root, file)
                if filepath not in tracked_paths:
                    try:
                        # Check file age (delete if older than 24 hours)
                        mtime = datetime.fromtimestamp(os.path.getmtime(filepath))
                        if utcnow() - mtime > timedelta(hours=24):
                            os.remove(filepath)
                            deleted += 1
                            logger.info("Deleted orphaned file: %s", filepath)
                    except OSError:
                        pass

        return deleted