"""Persistent bot state (albums and clarifications) in SQLite ``pending_states``.

No album buffer or clarification state is ever kept in process memory: two
different handler instances sharing the same database see the same album.
"""

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.paths import validate_capture_path
from app.core.time import to_utc, utc_now
from app.db.engine import session_scope
from app.db.models import PendingState
from app.db.repositories import CaptureRepository, UserRepository

ALBUM_KIND = "album"
CLARIFICATION_KIND = "clarification"
CLARIFICATION_KEY = "clarification"
ALBUM_TTL_SECONDS = 30 * 60
CLARIFICATION_TTL_SECONDS = 15 * 60


class PendingStateStore:
    """Atomic read-modify-write helpers on the ``pending_states`` table."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.session_factory = session_factory
        self.clock = clock

    def _now(self, now: datetime | None) -> datetime:
        return to_utc(now) if now is not None else to_utc(self.clock())

    @staticmethod
    def _album_key(media_group_id: str) -> str:
        return f"album:{media_group_id}"[:256]

    @staticmethod
    async def _begin_immediate(session: AsyncSession) -> None:
        connection = await session.connection()
        await connection.exec_driver_sql("BEGIN IMMEDIATE")

    @staticmethod
    async def _get(session: AsyncSession, user_id: int, key: str) -> PendingState | None:
        return await session.scalar(
            select(PendingState).where(PendingState.user_id == user_id, PendingState.key == key)
        )

    async def append_album_item(
        self,
        user_id: int,
        media_group_id: str,
        item: dict,
        *,
        caption: str | None = None,
        settle_seconds: float = 1.0,
        now: datetime | None = None,
    ) -> None:
        moment = self._now(now)
        key = self._album_key(media_group_id)
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            state = await self._get(session, user_id, key)
            if state is not None and (
                state.kind != ALBUM_KIND
                or (state.expires_at is not None and to_utc(state.expires_at) <= moment)
            ):
                await session.delete(state)
                await session.flush()
                state = None
            stored = state.payload if state is not None else None
            payload = dict(stored) if isinstance(stored, dict) else {}
            items = list(payload.get("items") or [])
            items.append(item)
            existing_caption = payload.get("caption") or ""
            payload = {
                "items": items,
                "caption": existing_caption or (caption or ""),
                "finalize_at": (moment + timedelta(seconds=max(0.0, settle_seconds))).isoformat(),
            }
            expires_at = moment + timedelta(seconds=ALBUM_TTL_SECONDS)
            if state is None:
                session.add(
                    PendingState(
                        user_id=user_id,
                        key=key,
                        kind=ALBUM_KIND,
                        payload=payload,
                        expires_at=expires_at,
                    )
                )
            else:
                state.payload = payload
                state.expires_at = expires_at
            await session.flush()

    @staticmethod
    def _due_albums_query(moment: datetime):
        return (
            select(PendingState)
            .where(
                PendingState.kind == ALBUM_KIND,
                PendingState.expires_at > moment,
                func.json_extract(PendingState.payload, "$.finalize_at") <= moment.isoformat(),
            )
            .order_by(PendingState.created_at, PendingState.id)
        )

    async def claim_due_albums(self, *, now: datetime | None = None) -> list[dict]:
        """Atomically take matured albums out of the table so no instance sends them twice."""
        moment = self._now(now)
        result: list[dict] = []
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            rows = list((await session.scalars(self._due_albums_query(moment))).all())
            for row in rows:
                payload = row.payload if isinstance(row.payload, dict) else {}
                result.append({"user_id": row.user_id, "payload": payload})
                await session.delete(row)
            if rows:
                await session.flush()
        return result

    async def transfer_due_albums(
        self, *, owner_telegram_id: int, now: datetime | None = None
    ) -> list[dict]:
        """Atomically move matured albums into the captures queue.

        Creating the photo ``Capture`` rows and deleting the consumed
        ``pending_states`` rows happen in ONE SQLite transaction
        (``BEGIN IMMEDIATE``): either both commit — the album is queued
        exactly once and its pending row is gone — or neither does, so
        a crash between the two steps can no longer lose the photos.
        Empty payloads are consumed without creating a capture, exactly
        like ``claim_due_albums``. Returns per-album summaries so the
        caller can notify the owner only after the commit.
        """
        moment = self._now(now)
        transferred: list[dict] = []
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            rows = list((await session.scalars(self._due_albums_query(moment))).all())
            if not rows:
                return []
            user = await UserRepository(session).get_or_create(
                owner_telegram_id, is_owner=True
            )
            for row in rows:
                payload = row.payload if isinstance(row.payload, dict) else {}
                items = list(payload.get("items") or [])
                caption = str(payload.get("caption") or "")
                if items:
                    capture = await CaptureRepository(session).create(
                        user.id, "photo", {"images": items, "caption": caption}
                    )
                    transferred.append(
                        {
                            "user_id": row.user_id,
                            "capture_id": capture.id,
                            "count": len(items),
                            "caption": caption,
                        }
                    )
                await session.delete(row)
            await session.flush()
        return transferred

    async def prune_expired(self, *, now: datetime | None = None) -> int:
        """Drop expired pending states and remove their uploaded files."""
        moment = self._now(now)
        removed = 0
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            stale = moment - timedelta(seconds=ALBUM_TTL_SECONDS)
            condition = text(
                "(expires_at IS NOT NULL AND expires_at <= :now) OR "
                "(expires_at IS NULL AND created_at <= :stale)"
            ).params(now=moment, stale=stale)
            rows = list(
                (await session.scalars(select(PendingState).where(condition))).all()
            )
            for row in rows:
                for path in self._payload_paths(row.payload):
                    with suppress(OSError):
                        path.unlink(missing_ok=True)
                await session.delete(row)
                removed += 1
            if rows:
                await session.flush()
        return removed

    @staticmethod
    def _payload_paths(payload: dict | list | None) -> list[Path]:
        if not isinstance(payload, dict):
            return []
        paths: list[Path] = []
        for item in payload.get("items") or []:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                try:
                    paths.append(validate_capture_path(item["path"]))
                except ValueError:
                    continue
        return paths

    async def set_clarification(
        self,
        user_id: int,
        reason: str,
        *,
        original: str = "",
        now: datetime | None = None,
    ) -> None:
        moment = self._now(now)
        payload = {"reason": reason[:500], "original": original[:2000]}
        expires_at = moment + timedelta(seconds=CLARIFICATION_TTL_SECONDS)
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            state = await self._get(session, user_id, CLARIFICATION_KEY)
            if state is None:
                session.add(
                    PendingState(
                        user_id=user_id,
                        key=CLARIFICATION_KEY,
                        kind=CLARIFICATION_KIND,
                        payload=payload,
                        expires_at=expires_at,
                    )
                )
            else:
                state.kind = CLARIFICATION_KIND
                state.payload = payload
                state.expires_at = expires_at
            await session.flush()

    async def get_clarification(
        self, user_id: int, *, now: datetime | None = None
    ) -> dict | None:
        moment = self._now(now)
        async with session_scope(self.session_factory) as session:
            state = await self._get(session, user_id, CLARIFICATION_KEY)
            if state is None or state.kind != CLARIFICATION_KIND:
                return None
            if state.expires_at is not None and to_utc(state.expires_at) <= moment:
                await session.delete(state)
                await session.flush()
                return None
            return dict(state.payload) if isinstance(state.payload, dict) else {}

    async def clear_clarification(self, user_id: int) -> bool:
        async with session_scope(self.session_factory) as session:
            await self._begin_immediate(session)
            state = await self._get(session, user_id, CLARIFICATION_KEY)
            if state is None:
                return False
            await session.delete(state)
            await session.flush()
            return True
