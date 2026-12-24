"""Video capture worker — isolated background processor for video links.

Runs independently of the text/voice capture worker so large video jobs
never block ordinary captures. Processes captures whose source is ``video``
and whose status is one of the video_* processing states.

Pipeline states:
    pending → video_extracting → video_downloading → video_transcribing
    → video_summarizing → completed

Failed captures move to video_retrying (then back to pending on explicit retry)
or video_unavailable / video_rejected for terminal classification errors.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from sqlalchemy import select

from app.config import get_settings
from app.db.engine import get_session_factory, init_db
from app.db.models import Capture, CaptureSource, CaptureStatus
from app.services.video_processing import VideoProcessingService

logger = logging.getLogger(__name__)

settings = get_settings()

CaptureSourceVIDEO = CaptureSource.VIDEO.value

# Statuses the video worker picks up automatically.
VIDEO_PENDING_STATUSES = {
    CaptureStatus.PENDING.value,
    CaptureStatus.VIDEO_EXTRACTING.value,
    CaptureStatus.VIDEO_DOWNLOADING.value,
    CaptureStatus.VIDEO_TRANSCRIBING.value,
    CaptureStatus.VIDEO_SUMMARIZING.value,
    CaptureStatus.VIDEO_RETRYING.value,
}

# Terminal / non-auto statuses (require explicit /retry).
VIDEO_TERMINAL_STATUSES = {
    CaptureStatus.COMPLETED.value,
    CaptureStatus.FAILED.value,
    CaptureStatus.ARCHIVED.value,
    CaptureStatus.VIDEO_UNAVAILABLE.value,
    CaptureStatus.VIDEO_REJECTED.value,
}


class VideoWorker:
    """Background worker that polls and processes video-link captures."""

    def __init__(self):
        self._running = False
        self._task: asyncio.Task | None = None
        self._shutdown_event = asyncio.Event()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._shutdown_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="video-worker")
        logger.info("Video worker started (poll interval: %ds)", settings.CAPTURE_WORKER_POLL_SECONDS)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._shutdown_event.set()
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        logger.info("Video worker stopped")

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self._process_batch()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception("Video worker error: %s", e)

            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=settings.CAPTURE_WORKER_POLL_SECONDS)
            except TimeoutError:
                continue

    async def _process_batch(self) -> None:
        await init_db()
        async with get_session_factory()() as session:
            stmt = (
                select(Capture)
                .where(
                    Capture.source == CaptureSourceVIDEO,
                    Capture.status.in_(list(VIDEO_PENDING_STATUSES)),
                )
                .order_by(Capture.captured_at.asc())
                .limit(20)
            )
            result = await session.execute(stmt)
            pending = list(result.scalars().all())

            if not pending:
                return

            logger.info("Processing %d pending video captures", len(pending))

            for capture in pending:
                if not self._running:
                    break
                try:
                    service = VideoProcessingService(session)
                    await service.process_video_capture(capture.id)
                    await session.commit()
                    logger.info(
                        "Processed video capture %s (status: %s)",
                        capture.uuid,
                        capture.status,
                    )
                except Exception as e:
                    logger.exception("Failed to process video capture %s: %s", capture.uuid, e)
                    await session.rollback()


# Global worker instance
_video_worker: VideoWorker | None = None


async def get_video_worker() -> VideoWorker:
    global _video_worker
    if _video_worker is None:
        _video_worker = VideoWorker()
    return _video_worker


async def start_video_worker() -> None:
    worker = await get_video_worker()
    await worker.start()


async def stop_video_worker() -> None:
    global _video_worker
    if _video_worker:
        await _video_worker.stop()
        _video_worker = None


@asynccontextmanager
async def video_worker_lifespan():
    await start_video_worker()
    try:
        yield
    finally:
        await stop_video_worker()


async def process_video_once() -> int:
    """Process pending video captures once (CLI / testing helper)."""
    from sqlalchemy import select

    from app.db.engine import init_db
    from app.db.models import Capture

    await init_db()
    processed = 0
    async with get_session_factory()() as session:
        stmt = (
            select(Capture)
            .where(
                Capture.source == CaptureSourceVIDEO,
                Capture.status.in_(list(VIDEO_PENDING_STATUSES)),
            )
            .order_by(Capture.captured_at.asc())
            .limit(50)
        )
        result = await session.execute(stmt)
        pending = list(result.scalars().all())

        for capture in pending:
            try:
                service = VideoProcessingService(session)
                await service.process_video_capture(capture.id)
                await session.commit()
                processed += 1
            except Exception as e:
                logger.exception("Failed to process video capture %s: %s", capture.uuid, e)
                await session.rollback()
    return processed
