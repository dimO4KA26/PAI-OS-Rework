"""Screen Time Reports API: ingest from iPhone Shortcut, read for Mini App and Telegram bot."""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.captures import verify_device_token
from app.config import get_settings
from app.core.time import to_local, utcnow
from app.db.engine import get_session_factory
from app.db.models import Device, ScreenTimeReport

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/screen-time/reports", tags=["screen time reports"])

settings = get_settings()


# ─── Pydantic Schemas ───


class AppUsageIn(BaseModel):
    """Individual app usage in a report."""

    name: str = Field(..., min_length=1, max_length=256)
    duration_seconds: int = Field(..., ge=0)

    @field_validator("duration_seconds")
    @classmethod
    def validate_duration(cls, v: int) -> int:
        if v < 0:
            raise ValueError("duration_seconds must be non-negative")
        return v


class ScreenTimeReportIn(BaseModel):
    """Input schema for iPhone Shortcut screen time report."""

    collected_at: str = Field(..., description="ISO 8601 timestamp with timezone")
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Local date YYYY-MM-DD")
    total_screen_time_seconds: int = Field(..., ge=0, description="Reported total from iOS")
    apps: list[AppUsageIn] = Field(..., min_length=0, description="List of app usages")

    @field_validator("collected_at")
    @classmethod
    def validate_collected_at(cls, v: str) -> str:
        # Basic validation - will be parsed in endpoint
        try:
            raw = v.strip()
            if raw.endswith("Z"):
                raw = raw[:-1] + "+00:00"
            datetime.fromisoformat(raw)
        except ValueError:
            raise ValueError("collected_at must be a valid ISO 8601 timestamp")
        return v


class ScreenTimeReportOut(BaseModel):
    """Output schema for a screen time report."""

    id: int
    device_id: int
    collected_at: str
    local_date: str
    reported_total_seconds: int
    app_duration_sum_seconds: int
    total_difference_seconds: int
    has_discrepancy: bool
    apps: list[dict[str, Any]]
    created_at: str

    class Config:
        from_attributes = True


class DailyScreenTimeOut(BaseModel):
    """Daily screen time statistics (latest snapshot per day)."""

    date: str
    reported_total_seconds: int
    app_duration_sum_seconds: int
    total_difference_seconds: int
    has_discrepancy: bool
    top_apps: list[dict[str, Any]]  # name, duration_seconds, percentage
    collected_at: str


class WeeklyComparisonOut(BaseModel):
    """Week-over-week comparison."""

    current_week: dict[str, Any]
    previous_week: dict[str, Any]
    change_pct: float | None


class AppBreakdownOut(BaseModel):
    """App-level breakdown over a period."""

    app_name: str
    total_seconds: int
    total_minutes: int
    days_present: int
    avg_daily_seconds: float


# ─── Helper Functions ───


def _parse_collected_at(value: str) -> datetime:
    """Parse ISO 8601 timestamp, preserving timezone."""
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _calculate_app_duration_sum(apps: list[AppUsageIn]) -> int:
    """Calculate sum of app durations."""
    return sum(app.duration_seconds for app in apps)


def _apps_to_json(apps: list[AppUsageIn]) -> list[dict[str, Any]]:
    """Convert apps to JSON-serializable format."""
    return [{"name": app.name, "duration_seconds": app.duration_seconds} for app in apps]


async def _get_latest_snapshot_per_day(
    session: AsyncSession,
    user_id: int,
    start_date: str,
    end_date: str,
    device_id: int | None = None,
) -> list[ScreenTimeReport]:
    """Get the latest snapshot for each day in the date range (inclusive).
    
    Strategy: For each local_date, return the report with the most recent collected_at.
    This avoids double-counting when multiple snapshots exist for the same day.
    """
    # Subquery to find max collected_at per user/device/date
    subquery = (
        select(
            ScreenTimeReport.user_id,
            ScreenTimeReport.device_id,
            ScreenTimeReport.local_date,
            func.max(ScreenTimeReport.collected_at).label("max_collected_at"),
        )
        .where(ScreenTimeReport.user_id == user_id)
        .where(ScreenTimeReport.local_date >= start_date)
        .where(ScreenTimeReport.local_date <= end_date)
        .group_by(ScreenTimeReport.user_id, ScreenTimeReport.device_id, ScreenTimeReport.local_date)
    )

    if device_id:
        subquery = subquery.where(ScreenTimeReport.device_id == device_id)

    subquery = subquery.subquery()

    # Join back to get full records
    stmt = (
        select(ScreenTimeReport)
        .join(
            subquery,
            (ScreenTimeReport.user_id == subquery.c.user_id)
            & (ScreenTimeReport.device_id == subquery.c.device_id)
            & (ScreenTimeReport.local_date == subquery.c.local_date)
            & (ScreenTimeReport.collected_at == subquery.c.max_collected_at),
        )
        .order_by(ScreenTimeReport.local_date)
    )

    result = await session.execute(stmt)
    return list(result.scalars().all())


# ─── API Endpoints ───


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_screen_time_report(
    report: ScreenTimeReportIn,
    request: Request,
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
) -> ScreenTimeReportOut:
    """Create a new screen time report from iPhone Shortcut.
    
    Idempotent: duplicate reports (same device_id + collected_at) return existing record.
    Preserves reported total and calculates app duration sum separately.
    """
    user_id, device = auth

    # Parse collected_at
    collected_at = _parse_collected_at(report.collected_at)

    # Validate date matches collected_at's local date (warning only, not strict)
    # The Shortcut provides both, we trust the provided date field

    # Calculate app duration sum
    app_duration_sum = _calculate_app_duration_sum(report.apps)
    reported_total = report.total_screen_time_seconds
    difference = reported_total - app_duration_sum
    has_discrepancy = difference != 0

    apps_json = _apps_to_json(report.apps)

    async with get_session_factory()() as session:
        # Check for existing report (idempotency)
        existing = await session.execute(
            select(ScreenTimeReport).where(
                ScreenTimeReport.device_id == device.id,
                ScreenTimeReport.collected_at == collected_at,
            )
        )
        existing_report = existing.scalar_one_or_none()

        if existing_report:
            # Return existing report (idempotent)
            logger.info(
                "Duplicate screen time report for device %s at %s, returning existing",
                device.id,
                collected_at.isoformat(),
            )
            return ScreenTimeReportOut(
                id=existing_report.id,
                device_id=existing_report.device_id,
                collected_at=existing_report.collected_at_raw,
                local_date=existing_report.local_date,
                reported_total_seconds=existing_report.reported_total_seconds,
                app_duration_sum_seconds=existing_report.app_duration_sum_seconds,
                total_difference_seconds=existing_report.total_difference_seconds,
                has_discrepancy=existing_report.has_discrepancy,
                apps=existing_report.apps_json,
                created_at=existing_report.created_at.isoformat(),
            )

        # Create new report
        new_report = ScreenTimeReport(
            user_id=user_id,
            device_id=device.id,
            collected_at=collected_at,
            collected_at_raw=report.collected_at,
            local_date=report.date,
            reported_total_seconds=reported_total,
            app_duration_sum_seconds=app_duration_sum,
            total_difference_seconds=difference,
            has_discrepancy=has_discrepancy,
            apps_json=apps_json,
        )
        session.add(new_report)
        await session.commit()
        await session.refresh(new_report)

        logger.info(
            "Created screen time report id=%s for device=%s date=%s total=%s apps=%s",
            new_report.id,
            device.id,
            report.date,
            reported_total,
            len(report.apps),
        )

        return ScreenTimeReportOut(
            id=new_report.id,
            device_id=new_report.device_id,
            collected_at=new_report.collected_at_raw,
            local_date=new_report.local_date,
            reported_total_seconds=new_report.reported_total_seconds,
            app_duration_sum_seconds=new_report.app_duration_sum_seconds,
            total_difference_seconds=new_report.total_difference_seconds,
            has_discrepancy=new_report.has_discrepancy,
            apps=new_report.apps_json,
            created_at=new_report.created_at.isoformat(),
        )


@router.get("", response_model=list[ScreenTimeReportOut])
async def list_screen_time_reports(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
    start_date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    end_date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ScreenTimeReportOut]:
    """List screen time reports for the authenticated device."""
    _user_id, device = auth

    async with get_session_factory()() as session:
        stmt = (
            select(ScreenTimeReport)
            .where(ScreenTimeReport.device_id == device.id)
            .order_by(desc(ScreenTimeReport.collected_at))
            .limit(limit)
            .offset(offset)
        )

        if start_date:
            stmt = stmt.where(ScreenTimeReport.local_date >= start_date)
        if end_date:
            stmt = stmt.where(ScreenTimeReport.local_date <= end_date)

        result = await session.execute(stmt)
        reports = list(result.scalars().all())

    return [
        ScreenTimeReportOut(
            id=r.id,
            device_id=r.device_id,
            collected_at=r.collected_at_raw,
            local_date=r.local_date,
            reported_total_seconds=r.reported_total_seconds,
            app_duration_sum_seconds=r.app_duration_sum_seconds,
            total_difference_seconds=r.total_difference_seconds,
            has_discrepancy=r.has_discrepancy,
            apps=r.apps_json,
            created_at=r.created_at.isoformat(),
        )
        for r in reports
    ]


@router.get("/daily", response_model=list[DailyScreenTimeOut])
async def get_daily_screen_time(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[DailyScreenTimeOut]:
    """Get daily screen time statistics (latest snapshot per day).
    
    Uses the latest snapshot per day to avoid double-counting.
    Returns last N days including today.
    """
    user_id, device = auth

    end_date = (utcnow()).strftime("%Y-%m-%d")
    start_dt = utcnow() - timedelta(days=days - 1)
    start_date = start_dt.strftime("%Y-%m-%d")

    async with get_session_factory()() as session:
        snapshots = await _get_latest_snapshot_per_day(
            session, user_id, start_date, end_date, device.id
        )

    daily_stats = []
    for snap in snapshots:
        # Calculate top apps for this day
        apps = snap.apps_json
        total = snap.reported_total_seconds
        top_apps = []
        for app in apps:
            pct = round((app["duration_seconds"] / total * 100), 1) if total > 0 else 0
            top_apps.append(
                {
                    "name": app["name"],
                    "duration_seconds": app["duration_seconds"],
                    "duration_minutes": round(app["duration_seconds"] / 60),
                    "percentage": pct,
                }
            )
        top_apps.sort(key=lambda x: -x["duration_seconds"])

        daily_stats.append(
            DailyScreenTimeOut(
                date=snap.local_date,
                reported_total_seconds=snap.reported_total_seconds,
                app_duration_sum_seconds=snap.app_duration_sum_seconds,
                total_difference_seconds=snap.total_difference_seconds,
                has_discrepancy=snap.has_discrepancy,
                top_apps=top_apps[:10],  # Top 10 apps
                collected_at=snap.collected_at_raw,
            )
        )

    return daily_stats


@router.get("/weekly-comparison", response_model=WeeklyComparisonOut)
async def get_weekly_comparison(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
) -> WeeklyComparisonOut:
    """Compare current week vs previous week screen time."""
    user_id, device = auth

    now = utcnow()
    today_local = to_local(now, "Europe/Chisinau")  # Use default timezone, user-specific in future
    week_start = today_local - timedelta(days=today_local.weekday())
    prev_week_start = week_start - timedelta(weeks=1)
    prev_week_end = week_start

    current_start = week_start.strftime("%Y-%m-%d")
    current_end = (week_start + timedelta(weeks=1)).strftime("%Y-%m-%d")
    prev_start = prev_week_start.strftime("%Y-%m-%d")
    prev_end = prev_week_end.strftime("%Y-%m-%d")

    async with get_session_factory()() as session:
        current_snapshots = await _get_latest_snapshot_per_day(
            session, user_id, current_start, current_end, device.id
        )
        prev_snapshots = await _get_latest_snapshot_per_day(
            session, user_id, prev_start, prev_end, device.id
        )

    def calc_week_stats(snapshots: list[ScreenTimeReport]) -> dict[str, Any]:
        total_seconds = sum(s.reported_total_seconds for s in snapshots)
        days_with_data = len(snapshots)
        avg_daily = total_seconds / days_with_data if days_with_data > 0 else 0
        # App breakdown for the week
        app_totals: dict[str, int] = {}
        for snap in snapshots:
            for app in snap.apps_json:
                app_totals[app["name"]] = app_totals.get(app["name"], 0) + app["duration_seconds"]
        top_apps = sorted(
            [{"name": k, "total_seconds": v, "total_minutes": round(v / 60)} for k, v in app_totals.items()],
            key=lambda x: -x["total_seconds"],
        )[:10]
        return {
            "total_seconds": total_seconds,
            "total_minutes": round(total_seconds / 60),
            "days_with_data": days_with_data,
            "avg_daily_seconds": round(avg_daily),
            "avg_daily_minutes": round(avg_daily / 60),
            "top_apps": top_apps,
        }

    current_week = calc_week_stats(current_snapshots)
    previous_week = calc_week_stats(prev_snapshots)

    change_pct = None
    if previous_week["total_seconds"] > 0:
        change_pct = round(
            (current_week["total_seconds"] - previous_week["total_seconds"])
            / previous_week["total_seconds"]
            * 100,
            1,
        )

    return WeeklyComparisonOut(
        current_week=current_week,
        previous_week=previous_week,
        change_pct=change_pct,
    )


@router.get("/apps", response_model=list[AppBreakdownOut])
async def get_app_breakdown(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> list[AppBreakdownOut]:
    """Get app-level breakdown over the specified period (latest snapshot per day)."""
    user_id, device = auth

    end_date = utcnow().strftime("%Y-%m-%d")
    start_dt = utcnow() - timedelta(days=days - 1)
    start_date = start_dt.strftime("%Y-%m-%d")

    async with get_session_factory()() as session:
        snapshots = await _get_latest_snapshot_per_day(
            session, user_id, start_date, end_date, device.id
        )

    app_totals: dict[str, int] = {}
    app_days: dict[str, int] = {}

    for snap in snapshots:
        seen_today = set()
        for app in snap.apps_json:
            name = app["name"]
            duration = app["duration_seconds"]
            app_totals[name] = app_totals.get(name, 0) + duration
            if name not in seen_today:
                app_days[name] = app_days.get(name, 0) + 1
                seen_today.add(name)

    breakdown = []
    for name, total_seconds in sorted(app_totals.items(), key=lambda x: -x[1]):
        days_present = app_days.get(name, 0)
        avg_daily = total_seconds / days_present if days_present > 0 else 0
        breakdown.append(
            AppBreakdownOut(
                app_name=name,
                total_seconds=total_seconds,
                total_minutes=round(total_seconds / 60),
                days_present=days_present,
                avg_daily_seconds=round(avg_daily, 1),
            )
        )

    return breakdown


@router.get("/summary/today", response_model=DailyScreenTimeOut | None)
async def get_today_screen_time(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
) -> DailyScreenTimeOut | None:
    """Get today's screen time (latest snapshot)."""
    user_id, device = auth
    today = utcnow().strftime("%Y-%m-%d")

    async with get_session_factory()() as session:
        snapshots = await _get_latest_snapshot_per_day(
            session, user_id, today, today, device.id
        )

    if not snapshots:
        return None

    snap = snapshots[0]
    apps = snap.apps_json
    total = snap.reported_total_seconds
    top_apps = []
    for app in apps:
        pct = round((app["duration_seconds"] / total * 100), 1) if total > 0 else 0
        top_apps.append(
            {
                "name": app["name"],
                "duration_seconds": app["duration_seconds"],
                "duration_minutes": round(app["duration_seconds"] / 60),
                "percentage": pct,
            }
        )
    top_apps.sort(key=lambda x: -x["duration_seconds"])

    return DailyScreenTimeOut(
        date=snap.local_date,
        reported_total_seconds=snap.reported_total_seconds,
        app_duration_sum_seconds=snap.app_duration_sum_seconds,
        total_difference_seconds=snap.total_difference_seconds,
        has_discrepancy=snap.has_discrepancy,
        top_apps=top_apps[:10],
        collected_at=snap.collected_at_raw,
    )


@router.get("/{report_id}", response_model=ScreenTimeReportOut)
async def get_screen_time_report(
    report_id: int,
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
) -> ScreenTimeReportOut:
    """Get a specific screen time report by ID."""
    _user_id, device = auth

    async with get_session_factory()() as session:
        report = await session.get(ScreenTimeReport, report_id)
        if not report or report.device_id != device.id:
            raise HTTPException(status_code=404, detail="Report not found")

    return ScreenTimeReportOut(
        id=report.id,
        device_id=report.device_id,
        collected_at=report.collected_at_raw,
        local_date=report.local_date,
        reported_total_seconds=report.reported_total_seconds,
        app_duration_sum_seconds=report.app_duration_sum_seconds,
        total_difference_seconds=report.total_difference_seconds,
        has_discrepancy=report.has_discrepancy,
        apps=report.apps_json,
        created_at=report.created_at.isoformat(),
    )


# ─── Combined (all devices) ───


class DeviceSummary(BaseModel):
    """Summary for a single device."""
    device_id: int
    device_name: str
    device_type: str
    total_seconds: int
    apps: list[dict[str, Any]]


class CombinedScreenTimeOut(BaseModel):
    """Combined screen time across all user devices."""
    date: str
    total_seconds: int
    by_device: list[DeviceSummary]
    merged_apps: list[dict[str, Any]]  # name, total_seconds, by_device


@router.get("/combined", response_model=CombinedScreenTimeOut)
async def get_combined_screen_time(
    auth: Annotated[tuple[int, Device], Depends(verify_device_token)],
    date: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
) -> CombinedScreenTimeOut:
    """Get combined screen time across all user's devices for a specific date.
    
    Uses latest snapshot per device per day.
    Merges apps by name across devices.
    """
    user_id, _ = auth
    target_date = date or datetime.now(UTC).strftime("%Y-%m-%d")

    async with get_session_factory()() as session:
        # Get all user's devices
        devices_result = await session.execute(
            select(Device).where(Device.user_id == user_id, Device.is_active.is_(True))
        )
        devices = list(devices_result.scalars().all())

        if not devices:
            return CombinedScreenTimeOut(
                date=target_date,
                total_seconds=0,
                by_device=[],
                merged_apps=[],
            )

        # Get latest report per device for the date
        by_device = []
        all_apps = defaultdict(lambda: {"total_seconds": 0, "by_device": defaultdict(int)})

        for device in devices:
            stmt = (
                select(ScreenTimeReport)
                .where(
                    ScreenTimeReport.device_id == device.id,
                    ScreenTimeReport.local_date == target_date,
                )
                .order_by(desc(ScreenTimeReport.collected_at))
                .limit(1)
            )
            result = await session.execute(stmt)
            report = result.scalar_one_or_none()

            device_total = 0
            device_apps = []

            if report:
                for app in report.apps_json:
                    name = app["name"]
                    dur = app["duration_seconds"]
                    device_total += dur
                    device_apps.append({"name": name, "duration_seconds": dur})
                    all_apps[name]["total_seconds"] += dur
                    all_apps[name]["by_device"][device.device_name] += dur

            by_device.append(
                DeviceSummary(
                    device_id=device.id,
                    device_name=device.device_name,
                    device_type=device.device_type,
                    total_seconds=device_total,
                    apps=device_apps,
                )
            )

        # Merge apps across devices
        merged = []
        for name, data in sorted(all_apps.items(), key=lambda x: -x[1]["total_seconds"]):
            merged.append(
                {
                    "name": name,
                    "total_seconds": data["total_seconds"],
                    "total_minutes": round(data["total_seconds"] / 60, 1),
                    "by_device": dict(data["by_device"]),
                }
            )

        total = sum(d.total_seconds for d in by_device)

    return CombinedScreenTimeOut(
        date=target_date,
        total_seconds=total,
        by_device=by_device,
        merged_apps=merged,
    )