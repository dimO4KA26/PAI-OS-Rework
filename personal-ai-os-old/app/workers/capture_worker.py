"""Capture Worker - Background processor for pending captures."""
from __future__ import annotations

import asyncio
import logging
import signal
from contextlib import asynccontextmanager

from app.config import get_settings
from app.db.engine import get_session_factory
from app.db.models import Capture, CaptureStatus
from app.services.capture_processing import CaptureProcessingService

logger = logging.getLogger(__name__)

settings = get_settings()


class CaptureWorker:
    """Background worker that polls and processes pending captures."""

    def __init__(self):
        self._running = False
        self._task: asyncio.Task | None = None
        self._shutdown_event = asyncio.Event()

    async def start(self) -> None:
        """Start the worker."""
        if self._running:
            return
        self._running = True
        self._shutdown_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="capture-worker")
        logger.info("Capture worker started (poll interval: %ds)", settings.CAPTURE_WORKER_POLL_SECONDS)

    async def stop(self) -> None:
        """Stop the worker gracefully."""
        if not self._running:
            return
        self._running = False
        self._shutdown_event.set()
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        logger.info("Capture worker stopped")

    async def _run_loop(self) -> None:
        """Main polling loop."""
        while self._running:
            try:
                await self._process_batch()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception("Capture worker error: %s", e)

            # Wait for next poll or shutdown
            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=settings.CAPTURE_WORKER_POLL_SECONDS)
            except TimeoutError:
                continue  # Normal poll interval

    async def _process_batch(self) -> None:
        """Process a batch of pending captures."""
        from sqlalchemy import select

        from app.db.engine import init_db
        
        await init_db()
        async with get_session_factory()() as session:
            # Only auto-process work-in-progress statuses.
            # FAILED and REVIEW are terminal for the worker and require an
            # explicit manual retry (POST /retry) to avoid endless AI re-runs.
            pending_statuses = [
                CaptureStatus.PENDING.value,
                CaptureStatus.UPLOADED.value,
                CaptureStatus.TRANSCRIBING.value,
                CaptureStatus.EXTRACTING.value,
                CaptureStatus.VALIDATING.value,
                CaptureStatus.CREATING.value,
            ]
            stmt = (
                select(Capture)
                .where(Capture.status.in_(pending_statuses))
                .order_by(Capture.captured_at.asc())
                .limit(100)
            )
            result = await session.execute(stmt)
            pending = list(result.scalars().all())

            if not pending:
                return

            logger.info("Processing %d pending captures", len(pending))

            for capture in pending:
                if not self._running:
                    break

                try:
                    service = CaptureProcessingService(session)
                    await service.process_capture(capture.id)
                    await session.commit()
                    logger.info("Processed capture %s (status: %s)", capture.uuid, capture.status)
                except Exception as e:
                    logger.exception("Failed to process capture %s: %s", capture.uuid, e)
                    await session.rollback()


# Global worker instance
_worker: CaptureWorker | None = None


async def get_capture_worker() -> CaptureWorker:
    """Get or create the global capture worker."""
    global _worker
    if _worker is None:
        _worker = CaptureWorker()
    return _worker


async def start_capture_worker() -> None:
    """Start the capture worker (called from lifespan)."""
    worker = await get_capture_worker()
    await worker.start()


async def stop_capture_worker() -> None:
    """Stop the capture worker (called from shutdown)."""
    global _worker
    if _worker:
        await _worker.stop()
        _worker = None


@asynccontextmanager
async def capture_worker_lifespan():
    """Context manager for capture worker lifespan."""
    await start_capture_worker()
    try:
        yield
    finally:
        await stop_capture_worker()


# For manual testing / CLI
async def process_once() -> int:
    """Process pending captures once (for CLI/testing)."""
    from sqlalchemy import select

    from app.db.engine import init_db
    
    await init_db()
    processed = 0
    async with get_session_factory()() as session:
        pending_statuses = [
            CaptureStatus.PENDING.value,
            CaptureStatus.UPLOADED.value,
            CaptureStatus.TRANSCRIBING.value,
            CaptureStatus.EXTRACTING.value,
            CaptureStatus.VALIDATING.value,
            CaptureStatus.CREATING.value,
        ]
        stmt = (
            select(Capture)
            .where(Capture.status.in_(pending_statuses))
            .order_by(Capture.captured_at.asc())
            .limit(50)
        )
        result = await session.execute(stmt)
        pending = list(result.scalars().all())

        for capture in pending:
            try:
                service = CaptureProcessingService(session)
                await service.process_capture(capture.id)
                await session.commit()
                processed += 1
            except Exception as e:
                logger.exception("Failed to process capture %s: %s", capture.uuid, e)
                await session.rollback()

    return processed


if __name__ == "__main__":
    import sys

    async def _main():
        await init_db()
        if len(sys.argv) > 1 and sys.argv[1] == "once":
            count = await process_once()
            print(f"Processed {count} captures")
        else:
            worker = CaptureWorker()
            # Handle signals
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.stop()))

            await worker.start()
            await worker._shutdown_event.wait()

    from app.db.engine import init_db
    asyncio.run(_main())