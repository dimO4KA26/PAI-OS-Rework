"""Atomic capture claiming and status transitions."""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import mask_secrets
from app.core.time import utc_now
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

    async def release(self, capture_id: int) -> bool:
        capture = await self.session.get(Capture, capture_id)
        if capture is None or capture.status != "processing":
            return False
        capture.status = "pending"
        capture.started_at = None
        await self.session.flush()
        return True

    async def mark_done(self, capture_id: int, result: dict | None = None) -> bool:
        capture = await self.session.get(Capture, capture_id)
        if capture is None or capture.status != "processing":
            return False
        if result is not None:
            capture.payload = {**(capture.payload or {}), "result": result}
        capture.status = "done"
        capture.error = None
        capture.finished_at = utc_now()
        await self.session.flush()
        return True

    async def mark_failed(self, capture_id: int, error: Exception | str) -> bool:
        capture = await self.session.get(Capture, capture_id)
        if capture is None or capture.status != "processing":
            return False
        capture.status = "failed"
        capture.error = mask_secrets(str(error))[:2000]
        capture.finished_at = utc_now()
        await self.session.flush()
        return True
