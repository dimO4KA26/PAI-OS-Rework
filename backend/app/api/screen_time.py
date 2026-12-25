"""Screen Time API: device report intake plus owner-only report reads.

Route order matters: every static path (``/summary/today``, ``/daily``,
``/combined``, ``/apps``, ``/weekly-comparison``) is registered strictly
BEFORE the parameterized ``/{report_id}``, so static URLs can never be
captured and validated as an integer id (422).
"""

from datetime import date as date_type
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Principal,
    get_app_settings,
    get_session,
    require_device,
    require_owner_tg,
)
from app.core.config import Settings
from app.core.time import local_today
from app.services.screen_time import ScreenTimeService, report_to_dict

router = APIRouter(prefix="/api/v1/screen-time/reports", tags=["screen-time"])


class AppDurationIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    duration_seconds: int = Field(ge=0)


class ScreenTimeReportIn(BaseModel):
    """Clean JSON body produced by the iPhone Shortcut / Windows agent."""

    collected_at: datetime
    date: date_type | None = None
    total_screen_time_seconds: int = Field(ge=0)
    apps: list[AppDurationIn] = Field(default_factory=list, max_length=200)
    platform: str | None = Field(default=None, max_length=32)


def _service(session: AsyncSession, settings: Settings) -> ScreenTimeService:
    return ScreenTimeService(session, timezone=settings.timezone)


def _validate_range(start_date: date_type | None, end_date: date_type | None) -> None:
    if start_date is not None and end_date is not None and end_date < start_date:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "end_date must not be before start_date",
        )


# ---------------------------------------------------------------------------
# POST: device intake (strict require_device + Bearer token).
# ---------------------------------------------------------------------------
@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_report(
    payload: ScreenTimeReportIn,
    principal: Principal = Depends(require_device),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    report = await _service(session, settings).create_report(principal, payload)
    return report_to_dict(report)


# ---------------------------------------------------------------------------
# Owner-only reads (strict require_owner_tg + user_id filter).
# Static routes are declared strictly before /{report_id}.
# ---------------------------------------------------------------------------
@router.get("/summary/today")
async def summary_today(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    return await _service(session, settings).today_summary(principal.user_id)


@router.get("/daily")
async def daily(
    start_date: date_type | None = None,
    end_date: date_type | None = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    _validate_range(start_date, end_date)
    return await _service(session, settings).daily(
        principal.user_id, start_date, end_date
    )


@router.get("/combined")
async def combined(
    date: date_type | None = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = _service(session, settings)
    day = date or local_today(service.timezone)
    return await service.combined(principal.user_id, day)


@router.get("/apps")
async def apps(
    start_date: date_type | None = None,
    end_date: date_type | None = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    _validate_range(start_date, end_date)
    return await _service(session, settings).apps(
        principal.user_id, start_date, end_date
    )


@router.get("/weekly-comparison")
async def weekly_comparison(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    return await _service(session, settings).weekly_comparison(principal.user_id)


# ---------------------------------------------------------------------------
# Parameterized route LAST: /{report_id} must never shadow the static paths.
# ---------------------------------------------------------------------------
@router.get("/{report_id}")
async def get_report(
    report_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    report = await _service(session, settings).get_report(
        principal.user_id, report_id
    )
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Report not found")
    return report_to_dict(report)
