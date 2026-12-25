"""Atomic worker for captures other than video."""

import asyncio
import inspect
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.status import CaptureStatusUpdater, status_updater_from_payload
from app.core.logging import mask_secrets
from app.core.time import DEFAULT_TIMEZONE
from app.db.engine import session_scope
from app.db.models import Capture
from app.db.repositories import CaptureRepository
from app.services.captures import CaptureProcessor

logger = logging.getLogger(__name__)


def _accepts_status(target: object) -> bool:
    try:
        parameters = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    return "status" in parameters


async def invoke_capture_processor(
    processor: object,
    capture: Capture,
    session: AsyncSession,
    status: CaptureStatusUpdater | None = None,
) -> dict:
    target = processor.process if hasattr(processor, "process") else processor
    if status is not None and _accepts_status(target):
        return await target(capture, session, status=status)
    return await target(capture, session)


class CaptureWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        processor: object | None = None,
        poll_interval: float = 2,
        *,
        gateway: Any | None = None,
        gateway_provider: Callable[[], Any | None] | None = None,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> None:
        self.session_factory = session_factory
        self.processor = processor or CaptureProcessor()
        self.poll_interval = poll_interval
        self.gateway = gateway
        self.gateway_provider = gateway_provider
        self.timezone = timezone

    def _status_updater(self, payload: dict) -> CaptureStatusUpdater:
        gateway = self.gateway_provider() if self.gateway_provider is not None else self.gateway
        return status_updater_from_payload(gateway, payload, timezone=self.timezone)

    async def run_once(self) -> int | None:
        async with session_scope(self.session_factory) as session:
            capture = await CaptureRepository(session).claim_next(video=False)
            if capture is None:
                return None
            capture_id = capture.id
            attempts = capture.attempts
            payload = dict(capture.payload or {})
        updater = self._status_updater(payload)
        try:
            async with session_scope(self.session_factory) as session:
                capture = await session.get(Capture, capture_id)
                if capture is None:
                    return capture_id
                result = await invoke_capture_processor(
                    self.processor, capture, session, status=updater
                )
                if not await CaptureRepository(session).mark_done(
                    capture_id, result, expected_attempts=attempts
                ):
                    raise RuntimeError("Capture attempt was superseded")
            await updater.finish(result)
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
                await updater.fail(exc)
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
