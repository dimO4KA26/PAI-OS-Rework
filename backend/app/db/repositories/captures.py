"""Atomic capture claiming and status transitions."""

from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import mask_secrets
from app.core.time import to_utc, utc_now
from app.db.models import Capture


class CaptureRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user_id: int, source: str, payload: dict | None = None) -> Capture:
        capture = Capture(user_id=user_id, source=source, payload=payload or {})
        self.session.add(capture)
        await self.session.flush()
        return capture

    async def get(self, capture_id: int) -> Capture | None:
        return await self.session.get(Capture, capture_id)

    async def attach_status_message(
        self, capture_id: int, chat_id: int, message_id: int
    ) -> bool:
        capture = await self.session.get(Capture, capture_id, populate_existing=True)
        if capture is None:
            return False
        payload = dict(capture.payload or {})
        if payload.get("status_message_id") is not None:
            return False
        payload["status_chat_id"] = chat_id
        payload["status_message_id"] = message_id
        capture.payload = payload
        await self.session.flush()
        return True

    async def claim_next(self, *, video: bool) -> Capture | None:
        source_filter = Capture.source == "video" if video else Capture.source != "video"
        candidate = (
            select(Capture.id)
            .where(Capture.status == "pending", source_filter)
            .order_by(Capture.created_at, Capture.id)
            .limit(1)
            .scalar_subquery()
        )
        statement = (
            update(Capture)
            .where(Capture.id == candidate, Capture.status == "pending")
            .values(status="processing", started_at=utc_now(), attempts=Capture.attempts + 1)
            .returning(Capture.id)
            .execution_options(synchronize_session=False)
        )
        capture_id = (await self.session.execute(statement)).scalar_one_or_none()
        if capture_id is None:
            return None
        return await self.session.get(Capture, capture_id, populate_existing=True)

    async def reset_stale_processing(
        self, timeout_seconds: float = 1800, *, now: datetime | None = None
    ) -> int:
        if timeout_seconds < 0:
            raise ValueError("Capture processing timeout cannot be negative")
        cutoff = to_utc(now or utc_now()) - timedelta(seconds=timeout_seconds)
        statement = (
            update(Capture)
            .where(
                Capture.status == "processing",
                or_(Capture.started_at.is_(None), Capture.started_at <= cutoff),
            )
            .values(status="pending", started_at=None, finished_at=None, error=None)
            .execution_options(synchronize_session=False)
        )
        return (await self.session.execute(statement)).rowcount

    def _processing_conditions(self, capture_id: int, expected_attempts: int | None) -> list:
        conditions = [Capture.id == capture_id, Capture.status == "processing"]
        if expected_attempts is not None:
            conditions.append(Capture.attempts == expected_attempts)
        return conditions

    async def release(self, capture_id: int, *, expected_attempts: int | None = None) -> bool:
        statement = (
            update(Capture)
            .where(*self._processing_conditions(capture_id, expected_attempts))
            .values(status="pending", started_at=None, finished_at=None, error=None)
            .execution_options(synchronize_session=False)
        )
        return (await self.session.execute(statement)).rowcount == 1

    async def mark_done(
        self, capture_id: int, result: dict | None = None, *, expected_attempts: int | None = None
    ) -> bool:
        values: dict = {"status": "done", "error": None, "finished_at": utc_now()}
        if result is not None:
            capture = await self.session.get(Capture, capture_id, populate_existing=True)
            if capture is None or capture.status != "processing":
                return False
            if expected_attempts is not None and capture.attempts != expected_attempts:
                return False
            values["payload"] = {**(capture.payload or {}), "result": result}
        statement = (
            update(Capture)
            .where(*self._processing_conditions(capture_id, expected_attempts))
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return (await self.session.execute(statement)).rowcount == 1

    async def mark_failed(
        self, capture_id: int, error: Exception | str, *, expected_attempts: int | None = None
    ) -> bool:
        statement = (
            update(Capture)
            .where(*self._processing_conditions(capture_id, expected_attempts))
            .values(
                status="failed",
                error=mask_secrets(str(error))[:2000],
                finished_at=utc_now(),
            )
            .execution_options(synchronize_session=False)
        )
        return (await self.session.execute(statement)).rowcount == 1
