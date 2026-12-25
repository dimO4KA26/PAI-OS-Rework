"""Scheduled bot jobs: weekly review, due reminders and pending-state cleanup."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import mask_secrets
from app.core.time import to_utc, utc_now
from app.db.engine import session_scope
from app.db.models import Reminder, Setting, Task
from app.db.repositories import UserRepository
from app.services.weekly_review import WeeklyReviewService

from .app import TelegramBotApp
from .formatting import bold, esc

logger = logging.getLogger(__name__)

WEEKLY_REVIEW_MARKER_PREFIX = "bot:weekly_review_sent:"
WEEKLY_REVIEW_SUNDAY_HOUR = 19
# A "sending" claim older than this is treated as stuck (crashed between
# claim and send) and becomes reclaimable / recoverable again.
WEEKLY_REVIEW_CLAIM_TIMEOUT_SECONDS = 600
REMINDER_CLAIM_TIMEOUT_SECONDS = 300
REMINDER_BATCH_SIZE = 50


class BotScheduledJobs:
    """Tick-safe jobs registered in the 60-second Scheduler."""

    def __init__(
        self,
        bot_app: TelegramBotApp | None,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        clock: Callable[[], datetime] = utc_now,
        weekly_review_hour: int = WEEKLY_REVIEW_SUNDAY_HOUR,
    ) -> None:
        self.bot_app = bot_app
        self.session_factory = session_factory
        self.clock = clock
        self.weekly_review_hour = weekly_review_hour

    async def _begin_immediate(self, session: AsyncSession) -> None:
        connection = await session.connection()
        await connection.exec_driver_sql("BEGIN IMMEDIATE")

    async def send_weekly_review(self) -> bool:
        """Send one review on Sunday evening (Europe/Chisinau), guarded by a settings marker."""
        bot_app = self.bot_app
        if bot_app is None or bot_app.gateway is None:
            return False
        owner_id = bot_app.settings.owner_telegram_id
        if owner_id is None:
            return False
        moment = to_utc(self.clock())
        local = moment.astimezone(ZoneInfo(bot_app.settings.timezone))
        if local.weekday() != 6 or local.hour < self.weekly_review_hour:
            return False
        week_start = local.date() - timedelta(days=local.weekday())
        marker_key = f"{WEEKLY_REVIEW_MARKER_PREFIX}{week_start.isoformat()}"

        if not await self._claim_weekly_review_marker(marker_key, moment):
            return False
        try:
            async with session_scope(self.session_factory) as session:
                user = await UserRepository(session).get_or_create(owner_id, is_owner=True)
                review = await WeeklyReviewService(
                    session,
                    timezone=bot_app.settings.timezone,
                    ai_router=bot_app.ai_router,
                    clock=bot_app.clock,
                ).build_review(user.id, now=moment)
            await bot_app.send_review(review["week_start"], review["week_end"], review["summary"])
        except Exception as exc:
            logger.warning("Weekly review delivery failed: %s", mask_secrets(str(exc)))
            await self._finish_weekly_review_marker(marker_key, moment, sent=False)
            return False
        await self._finish_weekly_review_marker(marker_key, moment, sent=True)
        return True

    async def _claim_weekly_review_marker(self, marker_key: str, moment: datetime) -> bool:
        """Atomically claim this week's review slot in ``sending`` state.

        The final ``sent`` marker is written only after an actual
        successful Telegram send (see ``_finish_weekly_review_marker``),
        so a crash between claim and send leaves a stale ``sending``
        marker that becomes reclaimable after the claim timeout instead
        of silently losing that week's review. Legacy plain-timestamp
        markers (pre-claim format) are treated as already sent.
        """
        claimed_value = {"status": "sending", "claimed_at": moment.isoformat()}
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            marker = await session.get(Setting, marker_key)
            if marker is None:
                session.add(Setting(key=marker_key, value=claimed_value))
            elif isinstance(marker.value, dict):
                if marker.value.get("status") == "sent":
                    return False
                claimed_at = self._parse_claim_time(marker.value.get("claimed_at"))
                fresh = (
                    claimed_at is not None
                    and claimed_at
                    > moment - timedelta(seconds=WEEKLY_REVIEW_CLAIM_TIMEOUT_SECONDS)
                )
                if marker.value.get("status") == "sending" and fresh:
                    return False
                marker.value = claimed_value
            else:
                return False
            await session.flush()
        return True

    async def _finish_weekly_review_marker(
        self, marker_key: str, moment: datetime, *, sent: bool
    ) -> None:
        """Finalize our claim: mark ``sent`` after delivery, else release it.

        Guarded by our own ``claimed_at`` stamp so a reclaim by another
        instance (after timeout) is never overwritten by a late finisher.
        """
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            marker = await session.get(Setting, marker_key)
            if marker is None or not isinstance(marker.value, dict):
                return
            if marker.value.get("claimed_at") != moment.isoformat():
                return
            if sent:
                marker.value = {
                    "status": "sent",
                    "claimed_at": moment.isoformat(),
                    "sent_at": moment.isoformat(),
                }
            else:
                await session.delete(marker)
            await session.flush()

    @staticmethod
    def _parse_claim_time(value: object) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            return to_utc(datetime.fromisoformat(value))
        except ValueError:
            return None

    async def _recover_stuck_reminders(self, session: AsyncSession, moment: datetime) -> None:
        """Return reminders stuck in ``sending`` (crash after claim) to pending.

        Runs on every tick, which covers process restarts: a claim whose
        ``claimed_at`` is older than the claim timeout (or missing) can
        only come from an interrupted send, so it is safely retried.
        """
        cutoff = moment - timedelta(seconds=REMINDER_CLAIM_TIMEOUT_SECONDS)
        await session.execute(
            update(Reminder)
            .where(
                Reminder.status == "sending",
                or_(Reminder.claimed_at.is_(None), Reminder.claimed_at <= cutoff),
            )
            .values(status="pending", claimed_at=None)
        )

    async def send_due_reminders(self) -> int:
        """Claim due reminders into ``sending``, send, then mark ``sent``.

        The ``sent`` status (and ``sent_at``) is written only after the
        Telegram send actually succeeds; a failed send rolls the claim
        back to ``pending`` and a crashed send is recovered by
        ``_recover_stuck_reminders`` on a later tick. Cancelled reminders
        are ignored.
        """
        bot_app = self.bot_app
        if bot_app is None or bot_app.gateway is None:
            return 0
        owner_id = bot_app.settings.owner_telegram_id
        if owner_id is None:
            return 0
        moment = to_utc(self.clock())
        claimed: list[tuple[int, str]] = []
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            await self._recover_stuck_reminders(session, moment)
            owner = await UserRepository(session).get_by_telegram_id(owner_id)
            if owner is None:
                return 0
            rows = list(
                (
                    await session.execute(
                        select(Reminder.id, Task.title)
                        .join(Task, Task.id == Reminder.task_id)
                        .where(
                            Reminder.status == "pending",
                            Reminder.remind_at <= moment,
                            Task.user_id == owner.id,
                            Task.deleted_at.is_(None),
                            Task.status != "done",
                        )
                        .order_by(Reminder.remind_at, Reminder.id)
                        .limit(REMINDER_BATCH_SIZE)
                    )
                ).all()
            )
            for reminder_id, title in rows:
                result = await session.execute(
                    update(Reminder)
                    .where(Reminder.id == reminder_id, Reminder.status == "pending")
                    .values(status="sending", claimed_at=moment)
                )
                if result.rowcount == 1:
                    claimed.append((reminder_id, str(title)))

        sent = 0
        for reminder_id, title in claimed:
            try:
                await bot_app.gateway.send_message(
                    owner_id, f"{bold('Напоминание')}\n{esc(title)}"
                )
            except Exception as exc:
                logger.warning("Reminder delivery failed: %s", mask_secrets(str(exc)))
                async with session_scope(self.session_factory) as session:
                    await session.execute(
                        update(Reminder)
                        .where(
                            Reminder.id == reminder_id,
                            Reminder.status == "sending",
                            Reminder.claimed_at == moment,
                        )
                        .values(status="pending", claimed_at=None)
                    )
                continue
            async with session_scope(self.session_factory) as session:
                result = await session.execute(
                    update(Reminder)
                    .where(
                        Reminder.id == reminder_id,
                        Reminder.status == "sending",
                        Reminder.claimed_at == moment,
                    )
                    .values(status="sent", sent_at=moment)
                )
                if result.rowcount == 1:
                    sent += 1
        return sent

    async def cleanup_pending_states(self) -> int:
        """Finalize matured albums and delete expired rows from pending_states."""
        if self.bot_app is None:
            return 0
        moment = to_utc(self.clock())
        await self.bot_app.finalize_due_albums(now=moment)
        return await self.bot_app.state.prune_expired(now=moment)

    async def run_all(self) -> None:
        await self.send_weekly_review()
        await self.send_due_reminders()
        await self.cleanup_pending_states()


__all__ = ["BotScheduledJobs", "WEEKLY_REVIEW_MARKER_PREFIX"]
