"""Atomic worker for captures other than video."""

import asyncio
import logging
from contextlib import suppress

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import mask_secrets
from app.db.engine import session_scope
from app.db.models import Capture
from app.db.repositories import CaptureRepository
from app.services.captures import CaptureProcessor

logger = logging.getLogger(__name__)


class CaptureWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        processor: object | None = None,
        poll_interval: float = 2,
    ) -> None:
        self.session_factory = session_factory
        self.processor = processor or CaptureProcessor()
        self.poll_interval = poll_interval

    async def run_once(self) -> int | None:
        async with session_scope(self.session_factory) as session:
            capture = await CaptureRepository(session).claim_next(video=False)
            if capture is None:
                return None
            capture_id = capture.id
            attempts = capture.attempts
        try:
            async with session_scope(self.session_factory) as session:
                capture = await session.get(Capture, capture_id)
                if capture is None:
                    return capture_id
                if hasattr(self.processor, "process"):
                    result = await self.processor.process(capture, session)
                else:
                    result = await self.processor(capture, session)
                if not await CaptureRepository(session).mark_done(
                    capture_id, result, expected_attempts=attempts
                ):
                    raise RuntimeError("Capture attempt was superseded")
            logger.info("Capture processed: %s", capture_id)
        except asyncio.CancelledError:
            async with session_scope(self.session_factory) as session:
                await CaptureRepository(session).release(capture_id, expected_attempts=attempts)
            raise
        except Exception as exc:
            async with session_scope(self.session_factory) as session:
                marked = await CaptureRepository(session).mark_failed(
                    capture_id, exc, expected_attempts=attempts
                )
            if marked:
                logger.warning("Capture failed: %s (%s)", capture_id, mask_secrets(str(exc)))
            else:
                logger.warning("Capture attempt superseded: %s", capture_id)
        return capture_id

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                capture_id = await self.run_once()
            except Exception as exc:
                logger.exception("Capture worker error: %s", mask_secrets(str(exc)))
                capture_id = None
            if capture_id is None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)


async def capture_worker(
    session_factory: async_sessionmaker[AsyncSession],
    processor: object | None = None,
    *,
    stop_event: asyncio.Event | None = None,
    poll_interval: float = 2,
) -> None:
    await CaptureWorker(session_factory, processor, poll_interval).run(stop_event)
