"""Sixty-second scheduler with a persistent last-run marker."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import mask_secrets
from app.core.time import to_utc, utc_now
from app.db.engine import session_scope
from app.db.models import Setting

logger = logging.getLogger(__name__)
SCHEDULER_MARKER_KEY = "scheduler:last_run_at"


class Scheduler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tick_seconds: int = 60,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if tick_seconds <= 0:
            raise ValueError("Scheduler tick must be positive")
        self.session_factory = session_factory
        self.tick_seconds = tick_seconds
        self.clock = clock
        self.jobs: dict[str, Callable[[], Awaitable[None]]] = {}
        self.last_run_at: datetime | None = None

    def register(self, name: str, job: Callable[[], Awaitable[None]]) -> None:
        if name in self.jobs:
            raise ValueError(f"Scheduler job already registered: {name}")
        self.jobs[name] = job

    async def _claim_tick(self, now: datetime) -> bool:
        async with session_scope(self.session_factory) as session:
            connection = await session.connection()
            await connection.exec_driver_sql("BEGIN IMMEDIATE")
            marker = await session.get(Setting, SCHEDULER_MARKER_KEY)
            if marker and isinstance(marker.value, str):
                try:
                    last_run_at = to_utc(datetime.fromisoformat(marker.value))
                except ValueError:
                    last_run_at = None
                if last_run_at and (now - last_run_at).total_seconds() < self.tick_seconds:
                    self.last_run_at = last_run_at
                    return False
            if marker is None:
                session.add(Setting(key=SCHEDULER_MARKER_KEY, value=now.isoformat()))
            else:
                marker.value = now.isoformat()
            await session.flush()
        self.last_run_at = now
        return True

    async def run_once(self) -> bool:
        now = to_utc(self.clock())
        if not await self._claim_tick(now):
            return False
        for name, job in self.jobs.items():
            try:
                await job()
            except Exception as exc:
                logger.warning("Scheduler job failed: %s (%s)", name, mask_secrets(str(exc)))
        logger.debug("Scheduler tick completed (%s jobs)", len(self.jobs))
        return True

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        stop_event = stop_event or asyncio.Event()
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception as exc:
                logger.exception("Scheduler error: %s", mask_secrets(str(exc)))
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=self.tick_seconds)


async def scheduler(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    stop_event: asyncio.Event | None = None,
    tick_seconds: int = 60,
) -> None:
    await Scheduler(session_factory, tick_seconds=tick_seconds).run(stop_event)
