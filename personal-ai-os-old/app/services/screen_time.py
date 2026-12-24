"""Screen Time service for statistics and Telegram bot integration."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Device, ScreenTimeReport


class ScreenTimeService:
    """Service for screen time statistics and reporting."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _get_user_device(self, user_id: int) -> Device | None:
        """Get the user's active iPhone device."""
        stmt = select(Device).where(
            Device.user_id == user_id,
            Device.is_active == True,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def _get_latest_snapshot_per_day(
        self,
        user_id: int,
        start_date: str,
        end_date: str,
        device_id: int | None = None,
    ) -> list[ScreenTimeReport]:
        """Get the latest snapshot for each day in the date range."""
        subquery = (
            select(
                ScreenTimeReport.user_id,
                ScreenTimeReport.device_id,
                ScreenTimeReport.local_date,
                func.max(ScreenTimeReport.collected_at).label("max_collected_at"),
            )
            .where(ScreenTimeReport.user_id == user_id)
            .where(ScreenTimeReport.local_date >= start_date)
            .where(ScreenTimeReport.local_date < end_date)
            .group_by(ScreenTimeReport.user_id, ScreenTimeReport.device_id, ScreenTimeReport.local_date)
        )

        if device_id:
            subquery = subquery.where(ScreenTimeReport.device_id == device_id)

        subquery = subquery.subquery()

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

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_today_stats(self, user_id: int) -> dict[str, Any] | None:
        """Get today's screen time statistics (latest snapshot)."""
        device = await self._get_user_device(user_id)
        if not device:
            return None

        today = datetime.now(UTC).strftime("%Y-%m-%d")
        snapshots = await self._get_latest_snapshot_per_day(
            user_id, today, today, device.id
        )

        if not snapshots:
            return None

        snap = snapshots[0]
        return self._format_snapshot(snap)

    async def get_weekly_comparison(self, user_id: int) -> dict[str, Any]:
        """Get week-over-week comparison."""
        device = await self._get_user_device(user_id)
        if not device:
            return self._empty_weekly_comparison()

        now = datetime.now(UTC)
        today_local = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = today_local - timedelta(days=today_local.weekday())
        prev_week_start = week_start - timedelta(weeks=1)
        prev_week_end = week_start

        current_start = week_start.strftime("%Y-%m-%d")
        current_end = (week_start + timedelta(weeks=1)).strftime("%Y-%m-%d")
        prev_start = prev_week_start.strftime("%Y-%m-%d")
        prev_end = prev_week_end.strftime("%Y-%m-%d")

        current_snapshots = await self._get_latest_snapshot_per_day(
            user_id, current_start, current_end, device.id
        )
        prev_snapshots = await self._get_latest_snapshot_per_day(
            user_id, prev_start, prev_end, device.id
        )

        current_week = self._calc_week_stats(current_snapshots, current_start)
        previous_week = self._calc_week_stats(prev_snapshots, prev_start)

        change_pct = None
        if previous_week["total_seconds"] > 0:
            change_pct = round(
                (current_week["total_seconds"] - previous_week["total_seconds"])
                / previous_week["total_seconds"]
                * 100,
                1,
            )

        return {
            "current_week": current_week,
            "previous_week": previous_week,
            "change_pct": change_pct,
        }

    async def get_app_breakdown(self, user_id: int, days: int = 30) -> list[dict[str, Any]]:
        """Get app-level breakdown over the specified period."""
        device = await self._get_user_device(user_id)
        if not device:
            return []

        end_date = datetime.now(UTC).strftime("%Y-%m-%d")
        start_dt = datetime.now(UTC) - timedelta(days=days - 1)
        start_date = start_dt.strftime("%Y-%m-%d")

        snapshots = await self._get_latest_snapshot_per_day(
            user_id, start_date, end_date, device.id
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
                {
                    "app_name": name,
                    "total_seconds": total_seconds,
                    "total_minutes": round(total_seconds / 60),
                    "days_present": days_present,
                    "avg_daily_seconds": round(avg_daily, 1),
                }
            )

        return breakdown

    def _format_snapshot(self, snap: ScreenTimeReport) -> dict[str, Any]:
        """Format a snapshot for display."""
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

        return {
            "date": snap.local_date,
            "reported_total_seconds": snap.reported_total_seconds,
            "app_duration_sum_seconds": snap.app_duration_sum_seconds,
            "total_difference_seconds": snap.total_difference_seconds,
            "has_discrepancy": snap.has_discrepancy,
            "top_apps": top_apps,
            "collected_at": snap.collected_at.isoformat(),
        }

    def _calc_week_stats(self, snapshots: list[ScreenTimeReport], week_start: str) -> dict[str, Any]:
        """Calculate statistics for a week of snapshots."""
        total_seconds = sum(s.reported_total_seconds for s in snapshots)
        days_with_data = len(snapshots)
        avg_daily = total_seconds / days_with_data if days_with_data > 0 else 0

        app_totals: dict[str, int] = {}
        for snap in snapshots:
            for app in snap.apps_json:
                app_totals[app["name"]] = app_totals.get(app["name"], 0) + app["duration_seconds"]

        top_apps = sorted(
            [
                {"name": k, "total_seconds": v, "total_minutes": round(v / 60)}
                for k, v in app_totals.items()
            ],
            key=lambda x: -x["total_seconds"],
        )[:10]

        return {
            "week_start": week_start,
            "total_seconds": total_seconds,
            "total_minutes": round(total_seconds / 60),
            "days_with_data": days_with_data,
            "avg_daily_seconds": round(avg_daily),
            "avg_daily_minutes": round(avg_daily / 60),
            "top_apps": top_apps,
        }

    def _empty_weekly_comparison(self) -> dict[str, Any]:
        """Return empty weekly comparison structure."""
        empty_week = {
            "week_start": "",
            "total_seconds": 0,
            "total_minutes": 0,
            "days_with_data": 0,
            "avg_daily_seconds": 0,
            "avg_daily_minutes": 0,
            "top_apps": [],
        }
        return {
            "current_week": empty_week,
            "previous_week": empty_week,
            "change_pct": None,
        }