"""Lifespan management for workers and scheduler."""

import asyncio
import logging
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai import AIRouter
from app.core.config import PROJECT_ROOT, Settings
from app.core.logging import mask_secrets
from app.db.engine import session_scope
from app.db.repositories import CaptureRepository
from app.services.captures import CaptureProcessor, VideoCaptureProcessor
from app.services.tmdb import TMDBClient
from app.workers.capture_worker import CaptureWorker
from app.workers.scheduler import Scheduler
from app.workers.video_worker import VideoWorker

logger = logging.getLogger(__name__)


class WorkerManager:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        router: AIRouter | None = None,
    ) -> None:
        self.stop_event = asyncio.Event()
        self.session_factory = session_factory
        self.capture_processing_timeout_seconds = settings.capture_processing_timeout_seconds
        temp_dir = Path(settings.video_temp_dir)
        if not temp_dir.is_absolute():
            temp_dir = PROJECT_ROOT / temp_dir
        self.tmdb = TMDBClient(settings.tmdb_api_key) if settings.tmdb_api_key else None
        self.capture_worker = CaptureWorker(
            session_factory,
            CaptureProcessor(router, tmdb=self.tmdb),
            settings.worker_poll_interval_seconds,
        )
        self.video_worker = VideoWorker(
            session_factory,
            VideoCaptureProcessor(router, settings=settings, temp_dir=temp_dir),
            concurrency=settings.video_concurrency,
            poll_interval=settings.worker_poll_interval_seconds,
            temp_dir=temp_dir,
        )
        self.scheduler = Scheduler(session_factory, tick_seconds=settings.scheduler_tick_seconds)
        self.scheduler.register("recover_stale_captures", self.recover_stale_captures)
        self.tasks: list[asyncio.Task] = []

    async def recover_stale_captures(self) -> None:
        try:
            async with session_scope(self.session_factory) as session:
                count = await CaptureRepository(session).reset_stale_processing(
                    self.capture_processing_timeout_seconds
                )
        except Exception as exc:
            logger.warning("Could not reset stale captures: %s", mask_secrets(str(exc)))
            return
        if count:
            logger.warning(
                "Reset %s stale captures (timeout=%ss)",
                count,
                self.capture_processing_timeout_seconds,
            )

    def start(self) -> None:
        if self.tasks:
            return
        self.tasks = [
            asyncio.create_task(self.capture_worker.run(self.stop_event), name="capture_worker"),
            asyncio.create_task(self.video_worker.run(self.stop_event), name="video_worker"),
            asyncio.create_task(self.scheduler.run(self.stop_event), name="scheduler"),
        ]
        logger.info(
            "Workers started: capture_worker, video_worker; scheduler=%ss",
            self.scheduler.tick_seconds,
        )

    async def stop(self) -> None:
        self.stop_event.set()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        if self.tmdb is not None:
            await self.tmdb.aclose()
            self.tmdb = None
        logger.info("Workers stopped")
