"""Background Scheduler - Reminders, cleanup, auto-backup."""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.time import utcnow
from app.db.engine import get_session_factory
from app.db.models import ReminderStatus
from app.db.repositories.captures import cleanup_orphaned_capture_children
from app.db.repositories.users import UserRepository
from app.services.assets import AssetService
from app.services.backup import BackupService
from app.services.reminders import ReminderService
from app.services.tasks import TaskService

logger = logging.getLogger(__name__)


class Scheduler:
    """Background task scheduler for periodic jobs."""

    def __init__(self):
        self._running = False
        self._tasks: list[asyncio.Task] = []

    @property
    def is_running(self) -> bool:
        """Return True while the scheduler loops are active."""
        return self._running

    async def start(self) -> None:
        """Start all scheduler tasks."""
        if self._running:
            return

        self._running = True
        logger.info("Starting background scheduler")

        # Schedule periodic tasks
        self._tasks = [
            asyncio.create_task(self._reminder_loop()),
            asyncio.create_task(self._cleanup_loop()),
            asyncio.create_task(self._backup_loop()),
            asyncio.create_task(self._overdue_check_loop()),
        ]

    async def stop(self) -> None:
        """Stop all scheduler tasks."""
        if not self._running:
            return

        self._running = False
        logger.info("Stopping background scheduler")

        for task in self._tasks:
            task.cancel()

        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def _get_session(self) -> AsyncSession:
        """Get a new database session (usable as an async context manager)."""
        factory = get_session_factory()
        return factory()

    # ─── Reminder Loop ───
    async def _reminder_loop(self) -> None:
        """Check and send pending reminders every 30 seconds."""
        while self._running:
            try:
                async with self._get_session() as session:
                    reminder_service = ReminderService(session)
                    sent = await reminder_service.send_pending_reminders()
                    if sent > 0:
                        logger.info("Sent %d reminders", sent)
            except asyncio.CancelledError:
                break
            except Exception as e:  # keep the loop alive on any error
                logger.exception("Reminder loop error: %s", e)

            await asyncio.sleep(30)

    # ─── Cleanup Loop ───
    async def _cleanup_loop(self) -> None:
        """Clean up expired assets and old reminders every hour."""
        while self._running:
            try:
                async with self._get_session() as session:
                    # Cleanup expired assets
                    asset_service = AssetService(session)
                    deleted_assets = await asset_service.cleanup_expired(limit=100)
                    if deleted_assets > 0:
                        logger.info("Cleaned up %d expired assets", deleted_assets)

                    # Cleanup old sent/failed reminders
                    reminder_service = ReminderService(session)
                    deleted_reminders = await reminder_service.cleanup_old_reminders(days=30)
                    if deleted_reminders > 0:
                        logger.info("Cleaned up %d old reminders", deleted_reminders)

                    # Drop capture child rows whose parent capture no longer exists
                    orphan_links, orphan_runs = await cleanup_orphaned_capture_children(session)
                    if orphan_links or orphan_runs:
                        logger.warning(
                            "Cleaned orphaned capture rows: %d entity links, %d processing runs",
                            orphan_links,
                            orphan_runs,
                        )

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception("Cleanup loop error: %s", e)

            await asyncio.sleep(3600)  # 1 hour

    # ─── Backup Loop ───
    async def _backup_loop(self) -> None:
        """Create automatic SQLite backup every 6 hours."""
        while self._running:
            try:
                async with self._get_session() as session:
                    backup_service = BackupService(session)
                    await backup_service.create_sqlite_backup()
                    await backup_service.cleanup_old_backups(keep_count=10)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception("Backup loop error: %s", e)

            await asyncio.sleep(21600)  # 6 hours

    # ─── Overdue Check Loop ───
    async def _overdue_check_loop(self) -> None:
        """Check for overdue tasks and create daily reminders every 30 minutes."""
        while self._running:
            try:
                async with self._get_session() as session:
                    created = await self.create_overdue_reminders(session)
                    if created:
                        logger.info("Created %d overdue reminder(s)", created)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception("Overdue check loop error: %s", e)

            await asyncio.sleep(1800)  # 30 minutes

    async def create_overdue_reminders(
        self,
        session: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> int:
        """Create at most one overdue reminder per task per local day.

        A task counts as already reminded today when a non-cancelled reminder
        with the overdue prefix was created since local midnight. Pending-only
        lookups are wrong here: the reminder is sent within seconds, so it is
        already ``sent`` by the next check (or by the next app restart).
        """
        settings = get_settings()
        moment = now or utcnow()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)

        task_service = TaskService(session)
        reminder_service = ReminderService(session)
        user_repo = UserRepository(session)
        users = await user_repo.get_all(limit=100)
        created = 0

        for user in users:
            tz = ZoneInfo(getattr(user, "timezone", None) or settings.TIMEZONE)
            local_now = moment.astimezone(tz)
            day_start_utc = (
                local_now.replace(hour=0, minute=0, second=0, microsecond=0)
                .astimezone(UTC)
                .replace(tzinfo=None)
            )

            overdue = await task_service.get_overdue_tasks(user.id)
            for task in overdue:
                existing = await reminder_service.get_user_reminders(
                    user.id,
                    entity_type="task",
                    entity_id=task.id,
                    limit=50,
                )
                has_overdue_reminder = any(
                    "просрочен" in (r.message_text or "").lower()
                    and r.status != ReminderStatus.CANCELLED.value
                    and (r.created_at or r.scheduled_at) is not None
                    and (r.created_at or r.scheduled_at) >= day_start_utc
                    for r in existing
                )

                if not has_overdue_reminder:
                    await reminder_service.create_reminder(
                        user_id=user.id,
                        entity_type="task",
                        entity_id=task.id,
                        message_text=f"⚠️ Просрочено: {task.title}",
                        scheduled_at=utcnow(),
                    )
                    await session.flush()
                    created += 1

        return created


# Global scheduler instance
scheduler = Scheduler()


async def start_scheduler() -> None:
    """Start the global scheduler."""
    await scheduler.start()


async def stop_scheduler() -> None:
    """Stop the global scheduler."""
    await scheduler.stop()


def is_scheduler_running() -> bool:
    """Return True if the global scheduler is running."""
    return scheduler.is_running