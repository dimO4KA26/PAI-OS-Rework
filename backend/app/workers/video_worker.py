"""Atomic video worker with strict single concurrency."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from os import stat_result
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.status import CaptureStatusUpdater, status_updater_from_payload
from app.core.logging import mask_secrets
from app.core.paths import CapturePathError, async_validate_capture_path, validate_capture_path
from app.core.time import DEFAULT_TIMEZONE
from app.db.engine import session_scope
from app.db.models import Capture
from app.db.repositories import CaptureRepository
from app.services.captures import VideoCaptureProcessor
from app.workers.capture_worker import invoke_capture_processor

logger = logging.getLogger(__name__)


async def inspect_video_file(path: str) -> stat_result:
    safe_path = await async_validate_capture_path(path)
    return await asyncio.to_thread(safe_path.stat)


def _remove_temporary_file(path: str, root: Path) -> None:
    candidate = validate_capture_path(path)
    resolved_root = root.resolve()
    if not candidate.is_relative_to(resolved_root) or candidate == resolved_root:
        return
    candidate.unlink(missing_ok=True)


class VideoWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        processor: object | None = None,
        *,
        concurrency: int = 1,
        poll_interval: float = 2,
        temp_dir: str | Path | None = None,
        gateway: Any | None = None,
        gateway_provider: Callable[[], Any | None] | None = None,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> None:
        if concurrency != 1:
            raise ValueError("VIDEO_CONCURRENCY must be 1")
        self.session_factory = session_factory
        self.processor = processor or VideoCaptureProcessor()
        self.poll_interval = poll_interval
        self.temp_dir = Path(temp_dir) if temp_dir else None
        self.semaphore = asyncio.Semaphore(concurrency)
        self.gateway = gateway
        self.gateway_provider = gateway_provider
        self.timezone = timezone

    def _status_updater(self, payload: dict) -> CaptureStatusUpdater:
        gateway = self.gateway_provider() if self.gateway_provider is not None else self.gateway
        return status_updater_from_payload(gateway, payload, timezone=self.timezone)

    async def _cleanup(self, payload: dict) -> None:
        if self.temp_dir is None:
            return
        paths = [payload.get("file_path"), payload.get("temp_path")]
        if isinstance(payload.get("temporary_files"), list):
            paths.extend(payload["temporary_files"])
        paths = [path for path in paths if isinstance(path, str) and path]
        for path in dict.fromkeys(paths):
            try:
                await asyncio.to_thread(_remove_temporary_file, path, self.temp_dir)
            except (OSError, CapturePathError) as exc:
                logger.warning("Could not clean video temporary file: %s", mask_secrets(str(exc)))

    async def run_once(self) -> int | None:
        async with self.semaphore:
            async with session_scope(self.session_factory) as session:
                capture = await CaptureRepository(session).claim_next(video=True)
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
                    if payload.get("file_path"):
                        if payload.get("url"):
                            await async_validate_capture_path(str(payload["file_path"]))
                        else:
                            await inspect_video_file(str(payload["file_path"]))
                    result = await invoke_capture_processor(
                        self.processor, capture, session, status=updater
                    )
                    if not await CaptureRepository(session).mark_done(
                        capture_id, result, expected_attempts=attempts
                    ):
                        raise RuntimeError("Capture attempt was superseded")
                await updater.finish(result)
                logger.info("Video capture processed: %s", capture_id)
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
                    logger.warning(
                        "Video capture failed: %s (%s)", capture_id, mask_secrets(str(exc))
                    )
                else:
                    logger.warning("Video capture attempt superseded: %s", capture_id)
            finally:
                await self._cleanup(payload)
            return capture_id

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                capture_id = await self.run_once()
            except Exception as exc:
                logger.exception("Video worker error: %s", mask_secrets(str(exc)))
                capture_id = None
            if capture_id is None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)


async def video_worker(
    session_factory: async_sessionmaker[AsyncSession],
    processor: object | None = None,
    *,
    stop_event: asyncio.Event | None = None,
    concurrency: int = 1,
    poll_interval: float = 2,
    temp_dir: str | Path | None = None,
) -> None:
    await VideoWorker(
        session_factory,
        processor,
        concurrency=concurrency,
        poll_interval=poll_interval,
        temp_dir=temp_dir,
    ).run(stop_event)
