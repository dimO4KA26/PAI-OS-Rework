"""Repositories for Capture and Device models."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.db.models import Capture, CaptureEntityLink, CaptureProcessingRun, CaptureStatus, Device
from app.db.repositories.base import BaseRepository

logger = logging.getLogger(__name__)


async def cleanup_orphaned_capture_children(session: AsyncSession) -> tuple[int, int]:
    """Remove capture child rows whose parent capture no longer exists.

    SQLite reuses row ids (max(id)+1) after deleting the newest rows, so stale
    capture_entity_links / capture_processing_runs left by manual SQL deletes
    can collide with a new capture that gets the same id. Returns
    (removed_links, removed_runs).
    """
    capture_ids = select(Capture.id)
    links = await session.execute(
        delete(CaptureEntityLink).where(CaptureEntityLink.capture_id.notin_(capture_ids))
    )
    runs = await session.execute(
        delete(CaptureProcessingRun).where(CaptureProcessingRun.capture_id.notin_(capture_ids))
    )
    return links.rowcount or 0, runs.rowcount or 0


class CaptureRepository(BaseRepository[Capture]):
    """Repository for Capture operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Capture)

    async def get_by_uuid(self, uuid: str) -> Capture | None:
        """Get capture by UUID (idempotent key)."""
        stmt = select(Capture).where(Capture.uuid == uuid)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_video_url(self, video_url: str) -> Capture | None:
        """Get an existing capture by video URL (dedup key)."""
        stmt = select(Capture).where(Capture.video_url == video_url)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_sha256(self, sha256: str) -> Capture | None:
        """Get capture by SHA256 hash (duplicate detection)."""
        # Multiple captures may legitimately share the same bytes (e.g. a retried
        # upload or the same voice note captured twice); never raise here.
        stmt = (
            select(Capture)
            .where(Capture.original_sha256 == sha256)
            .order_by(Capture.id.asc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def get_pending_captures(
        self,
        user_id: int,
        limit: int = 50,
        statuses: list[str] | None = None,
    ) -> list[Capture]:
        """Get captures pending processing."""
        if statuses is None:
            statuses = [
                CaptureStatus.PENDING.value,
                CaptureStatus.UPLOADED.value,
                CaptureStatus.TRANSCRIBING.value,
                CaptureStatus.EXTRACTING.value,
                CaptureStatus.VALIDATING.value,
                CaptureStatus.FAILED.value,
                CaptureStatus.REVIEW.value,
            ]
        stmt = (
            select(Capture)
            .where(Capture.user_id == user_id, Capture.status.in_(statuses))
            .order_by(Capture.captured_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_captures_by_device(
        self,
        device_id: int,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Capture]:
        """Get captures for a specific device."""
        stmt = (
            select(Capture)
            .where(Capture.device_id == device_id)
            .order_by(Capture.captured_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_pending(self, user_id: int) -> int:
        """Count pending captures for user."""
        pending_statuses = [
            CaptureStatus.PENDING.value,
            CaptureStatus.UPLOADED.value,
            CaptureStatus.TRANSCRIBING.value,
            CaptureStatus.EXTRACTING.value,
            CaptureStatus.VALIDATING.value,
            CaptureStatus.FAILED.value,
            CaptureStatus.REVIEW.value,
        ]
        stmt = select(func.count(Capture.id)).where(
            Capture.user_id == user_id, Capture.status.in_(pending_statuses)
        )
        result = await self.session.execute(stmt)
        return result.scalar() or 0

    async def update_status(
        self,
        capture_id: int,
        status: str,
        error_message: str | None = None,
    ) -> Capture | None:
        """Update capture status."""
        updates: dict[str, Any] = {"status": status, "updated_at": datetime.utcnow()}
        if error_message:
            updates["error_message"] = error_message
        if status in (CaptureStatus.TRANSCRIBING.value, CaptureStatus.EXTRACTING.value, CaptureStatus.VALIDATING.value):
            updates["processing_started_at"] = datetime.utcnow()
        if status in (CaptureStatus.COMPLETED.value, CaptureStatus.FAILED.value, CaptureStatus.ARCHIVED.value):
            updates["processing_completed_at"] = datetime.utcnow()
        return await self.update(capture_id, **updates)

    async def increment_retry(self, capture_id: int) -> Capture | None:
        """Increment retry count."""
        capture = await self.get_by_id(capture_id)
        if capture:
            return await self.update(capture_id, retry_count=capture.retry_count + 1, status=CaptureStatus.PENDING.value)
        return None


class DeviceRepository(BaseRepository[Device]):
    """Repository for Device operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, Device)

    async def get_by_token_hash(self, token_hash: str) -> Device | None:
        """Get device by token hash."""
        stmt = select(Device).where(Device.token_hash == token_hash)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_token_prefix(self, token_prefix: str) -> Device | None:
        """Get device by token prefix (for display)."""
        stmt = select(Device).where(Device.token_prefix == token_prefix)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_devices(self, user_id: int) -> list[Device]:
        """Get all active devices for a user."""
        stmt = select(Device).where(Device.user_id == user_id, Device.is_active == True)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def revoke_device(self, device_id: int) -> Device | None:
        """Revoke a device (soft delete)."""
        from app.core.time import utcnow
        return await self.update(device_id, is_active=False, revoked_at=utcnow())

    async def update_last_sync(self, device_id: int) -> Device | None:
        """Update device last sync timestamp."""
        from app.core.time import utcnow
        return await self.update(device_id, last_sync_at=utcnow())


class CaptureEntityLinkRepository(BaseRepository[CaptureEntityLink]):
    """Repository for Capture-Entity links."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, CaptureEntityLink)

    async def get_links_for_capture(self, capture_id: int) -> list[CaptureEntityLink]:
        """Get all entity links for a capture."""
        stmt = select(CaptureEntityLink).where(CaptureEntityLink.capture_id == capture_id)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create_link(
        self,
        capture_id: int,
        entity_type: str,
        entity_id: int,
        confidence: float,
    ) -> CaptureEntityLink:
        """Create a capture-entity link (idempotent)."""
        stmt = select(CaptureEntityLink).where(
            CaptureEntityLink.capture_id == capture_id,
            CaptureEntityLink.entity_type == entity_type,
            CaptureEntityLink.entity_id == entity_id,
        )
        result = await self.session.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing is not None:
            logger.debug(
                "Link already exists: capture=%s %s#%s", capture_id, entity_type, entity_id
            )
            return existing

        link = CaptureEntityLink(
            capture_id=capture_id,
            entity_type=entity_type,
            entity_id=entity_id,
            confidence=confidence,
        )
        self.session.add(link)
        await self.session.flush()
        return link


class CaptureProcessingRunRepository(BaseRepository[CaptureProcessingRun]):
    """Repository for Capture processing runs."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, CaptureProcessingRun)

    async def get_runs_for_capture(self, capture_id: int) -> list[CaptureProcessingRun]:
        """Get all processing runs for a capture."""
        stmt = (
            select(CaptureProcessingRun)
            .where(CaptureProcessingRun.capture_id == capture_id)
            .order_by(CaptureProcessingRun.run_number.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create_run(
        self,
        capture_id: int,
        run_number: int,
        stage: str,
        status: str = "started",
        input_summary: str | None = None,
    ) -> CaptureProcessingRun:
        """Create a processing run record (idempotent on capture_id+run_number)."""
        existing = (
            await self.session.execute(
                select(CaptureProcessingRun).where(
                    CaptureProcessingRun.capture_id == capture_id,
                    CaptureProcessingRun.run_number == run_number,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            # Reuse a stale row (e.g. orphaned by a manual delete) instead of
            # raising UNIQUE constraint failed on uq_capture_run.
            logger.warning(
                "Reusing existing processing run capture=%s run=%s", capture_id, run_number
            )
            existing.stage = stage
            existing.status = status
            existing.input_summary = input_summary
            existing.output_summary = None
            existing.error = None
            existing.duration_ms = None
            existing.started_at = utcnow()
            existing.completed_at = None
            await self.session.flush()
            return existing

        run = CaptureProcessingRun(
            capture_id=capture_id,
            run_number=run_number,
            stage=stage,
            status=status,
            input_summary=input_summary,
        )
        self.session.add(run)
        await self.session.flush()
        return run

    async def complete_run(
        self,
        run_id: int,
        status: str,
        output_summary: str | None = None,
        error: str | None = None,
        duration_ms: int | None = None,
    ) -> CaptureProcessingRun | None:
        """Complete a processing run."""
        from app.core.time import utcnow
        updates = {
            "status": status,
            "completed_at": utcnow(),
        }
        if output_summary:
            updates["output_summary"] = output_summary
        if error:
            updates["error"] = error
        if duration_ms is not None:
            updates["duration_ms"] = duration_ms
        return await self.update(run_id, **updates)

    async def get_next_run_number(self, capture_id: int) -> int:
        """Get the next run number for a capture."""
        stmt = select(func.max(CaptureProcessingRun.run_number)).where(
            CaptureProcessingRun.capture_id == capture_id
        )
        result = await self.session.execute(stmt)
        max_num = result.scalar()
        return (max_num or 0) + 1