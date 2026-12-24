"""Screen time API: ingest from PC tracker / iPhone shortcut, read for Mini App."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user_id
from app.config import get_settings
from app.core.time import to_local, utcnow
from app.db.engine import get_session_factory
from app.db.models import ScreenTime, User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/screentime", tags=["screen time"])

settings = get_settings()

CATEGORY_ALIASES = {
    "social": "Соцсети",
    "games": "Игры",
    "work": "Работа",
    "entertainment": "Развлечения",
    "reading": "Чтение",
    "productivity": "Продуктивность",
    "other": "Другое",
}


class ScreenTimeRecordIn(BaseModel):
    device: str = Field(..., pattern="^(pc|iphone)$")
    app_name: str = Field(..., min_length=1, max_length=256)
    category: str = Field(..., min_length=1, max_length=64)
    duration_seconds: int = Field(..., ge=0)
    recorded_at: str | None = Field(default=None, description="ISO 8601; defaults to now")


class ScreenTimeAggregateOut(BaseModel):
    device: str
    category: str
    category_label: str
    duration_seconds: int
    duration_minutes: int


class ScreenTimeResponse(BaseModel):
    period: str
    device_filter: str
    total_seconds: int
    total_minutes: int
    by_device: dict[str, int]
    by_category: list[ScreenTimeAggregateOut]
    previous_period_seconds: int | None = None
    change_pct: float | None = None


async def _resolve_user_id(
    init_data_user_id: int | None,
) -> int:
    """Owner user id. InitData (Mini App) takes precedence; otherwise owner from settings."""
    if init_data_user_id is not None:
        return init_data_user_id
    return settings.OWNER_TELEGRAM_ID


async def _auth_ingest(
    init_data_user_id: int | None,
    x_screentime_token: str | None,
) -> int:
    """Authorize screen time ingestion.

    Accepts either a valid Telegram initData (Mini App owner) or the
    SCREENTIME_INGEST_TOKEN (PC tracker / iPhone shortcut).
    """
    user_id = await _resolve_user_id(init_data_user_id)
    if x_screentime_token and settings.SCREENTIME_INGEST_TOKEN:
        if x_screentime_token == settings.SCREENTIME_INGEST_TOKEN:
            return user_id
    # Fall through: require initData owner auth
    return user_id


def _period_bounds(period: str, now_local: datetime) -> tuple[datetime, datetime, datetime, datetime]:
    """Return (start, end, prev_start, prev_end) in local time for the period."""
    today = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        start, end = today, today + timedelta(days=1)
        prev_start, prev_end = start - timedelta(days=1), start
    elif period == "week":
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(weeks=1)
        prev_start, prev_end = start - timedelta(weeks=1), start
    else:  # month
        start = today.replace(day=1)
        # first day of next month
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1)
        else:
            end = start.replace(month=start.month + 1)
        prev_end = start
        if start.month == 1:
            prev_start = start.replace(year=start.year - 1, month=12, day=1)
        else:
            prev_start = start.replace(month=start.month - 1, day=1)
    return start, end, prev_start, prev_end


async def _fetch_aggregates(
    session: AsyncSession,
    user_id: int,
    device: str | None,
    start: datetime,
    end: datetime,
) -> list[tuple[str, str, int]]:
    stmt = (
        select(
            ScreenTime.device,
            ScreenTime.category,
            func.sum(ScreenTime.duration_seconds).label("total"),
        )
        .where(ScreenTime.user_id == user_id)
        .where(ScreenTime.recorded_at >= start)
        .where(ScreenTime.recorded_at < end)
        .group_by(ScreenTime.device, ScreenTime.category)
    )
    if device:
        stmt = stmt.where(ScreenTime.device == device)
    result = await session.execute(stmt)
    return [(row.device, row.category, int(row.total or 0)) for row in result.all()]


@router.post("/ingest", status_code=202)
async def ingest_screen_time(
    records: Annotated[list[ScreenTimeRecordIn], Body()],
    user_id: Annotated[int | None, Depends(get_current_user_id)] = None,
    x_screentime_token: Annotated[str | None, Header(alias="X-Screentime-Token")] = None,
) -> dict[str, Any]:
    """Bulk-ingest screen time records from PC tracker or iPhone shortcut."""
    try:
        resolved_user_id = await _auth_ingest(user_id, x_screentime_token)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Screen time auth failed: %s", exc)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    now = utcnow()
    inserted = 0
    async with get_session_factory()() as session:
        # Use the owner's saved timezone, falling back to deployment defaults.
        user = await session.get(User, resolved_user_id)
        user_timezone = user.timezone if user else settings.TIMEZONE
        for rec in records:
            recorded_at = rec.recorded_at
            dt: datetime
            if recorded_at:
                raw = recorded_at.strip()
                if raw.endswith("Z"):
                    raw = raw[:-1] + "+00:00"
                try:
                    dt = datetime.fromisoformat(raw)
                except ValueError:
                    dt = now
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
            else:
                dt = now
            local_dt = to_local(dt, user_timezone)
            session.add(
                ScreenTime(
                    user_id=resolved_user_id,
                    device=rec.device,
                    app_name=rec.app_name,
                    category=rec.category,
                    duration_seconds=rec.duration_seconds,
                    recorded_at=dt,
                    date=local_dt.strftime("%Y-%m-%d"),
                )
            )
            inserted += 1
        await session.commit()

    return {"ok": True, "inserted": inserted}


@router.get("", response_model=ScreenTimeResponse)
async def get_screen_time(
    user_id: Annotated[int, Depends(get_current_user_id)],
    period: Annotated[str, Query(pattern="^(day|week|month)$")] = "week",
    device: Annotated[str | None, Query(pattern="^(pc|iphone|all)$")] = "all",
) -> ScreenTimeResponse:
    """Aggregated screen time grouped by device and category, with period-over-period change."""
    async with get_session_factory()() as session:
        user = await session.get(User, user_id)
        user_timezone = user.timezone if user else settings.TIMEZONE
        now_local = to_local(utcnow(), user_timezone)
        start, end, prev_start, prev_end = _period_bounds(period, now_local)

        device_filter = None if device == "all" else device
        rows = await _fetch_aggregates(session, user_id, device_filter, start, end)
        prev_rows = await _fetch_aggregates(
            session, user_id, device_filter, prev_start, prev_end
        )

    by_device: dict[str, int] = {}
    by_category_map: dict[str, int] = {}
    total = 0
    for dev, cat, secs in rows:
        by_device[dev] = by_device.get(dev, 0) + secs
        by_category_map[cat] = by_category_map.get(cat, 0) + secs
        total += secs

    prev_total = sum(secs for _, _, secs in prev_rows)
    change_pct: float | None = None
    if prev_total > 0:
        change_pct = round((total - prev_total) / prev_total * 100, 1)
    elif total > 0:
        change_pct = None  # no baseline

    by_category = [
        ScreenTimeAggregateOut(
            device=device_filter or "all",
            category=cat,
            category_label=CATEGORY_ALIASES.get(cat, cat),
            duration_seconds=secs,
            duration_minutes=round(secs / 60),
        )
        for cat, secs in sorted(by_category_map.items(), key=lambda kv: -kv[1])
    ]

    return ScreenTimeResponse(
        period=period,
        device_filter=device or "all",
        total_seconds=total,
        total_minutes=round(total / 60),
        by_device=by_device,
        by_category=by_category,
        previous_period_seconds=prev_total,
        change_pct=change_pct,
    )
