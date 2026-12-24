"""Screen Time service: freshest snapshot per device plus report queries.

Devices send cumulative snapshots during the day, so every read path
must count only the freshest snapshot per device (``collected_at DESC``,
``id DESC``). The selection helpers live here and are shared with
``today_summary`` so the two can never drift apart.
"""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal
from app.core.screentime import categorize_apps
from app.core.time import DEFAULT_TIMEZONE, local_today, to_utc
from app.db.models import Device, ScreenTimeReport


def report_device_key(report: ScreenTimeReport) -> tuple[str, object]:
    """Group key for one physical device/source of a screen-time report."""
    if report.device_id is not None:
        return ("device", report.device_id)
    platform = (report.platform or "").strip().lower()
    if platform:
        return ("platform", platform)
    return ("unknown", None)


def latest_reports_by_device(reports: list[ScreenTimeReport]) -> list[ScreenTimeReport]:
    """Keep only the freshest report per device (collected_at DESC, id DESC).

    Devices send cumulative snapshots during the day, so summing every
    report would count the same screen time several times. When the same
    device also has ``device_id`` set, that id wins over ``platform``.
    """
    ordered = sorted(
        reports,
        key=lambda report: (to_utc(report.collected_at), report.id),
        reverse=True,
    )
    latest: dict[tuple[str, object], ScreenTimeReport] = {}
    for report in ordered:
        latest.setdefault(report_device_key(report), report)
    return sorted(latest.values(), key=lambda report: report.id)


def latest_reports_by_day(
    reports: list[ScreenTimeReport],
) -> dict[date, list[ScreenTimeReport]]:
    """Freshest snapshot per device for each local date (no double counting)."""
    by_day: dict[date, list[ScreenTimeReport]] = {}
    for report in reports:
        by_day.setdefault(report.local_date, []).append(report)
    return {
        day: latest_reports_by_device(day_reports)
        for day, day_reports in sorted(by_day.items())
    }


def apps_totals(reports: list[ScreenTimeReport]) -> list[dict]:
    """Merge app durations across reports into one sorted, categorized list."""
    totals: dict[str, int] = {}
    for report in reports:
        for app in report.apps or []:
            name = str(app.get("name", "")).strip()
            if not name:
                continue
            try:
                seconds = int(app.get("duration_seconds", 0))
            except (TypeError, ValueError):
                continue
            if seconds <= 0:
                continue
            totals[name] = totals.get(name, 0) + seconds
    merged = [
        {"name": name, "duration_seconds": seconds} for name, seconds in totals.items()
    ]
    merged.sort(key=lambda item: (-item["duration_seconds"], item["name"]))
    return categorize_apps(merged)


def report_to_dict(report: ScreenTimeReport) -> dict:
    """Public JSON shape of one stored report (apps get a category)."""
    return {
        "id": report.id,
        "user_id": report.user_id,
        "device_id": report.device_id,
        "platform": report.platform,
        "collected_at": to_utc(report.collected_at).isoformat(),
        "local_date": report.local_date.isoformat(),
        "reported_total_seconds": report.reported_total_seconds,
        "computed_apps_total_seconds": report.computed_apps_total_seconds,
        "discrepancy_seconds": report.discrepancy_seconds,
        "apps": categorize_apps(list(report.apps or [])),
    }


def device_breakdown(
    reports: list[ScreenTimeReport], device_names: dict[int, str]
) -> list[dict]:
    """Per-device rows for the freshest-snapshot responses."""
    rows: list[dict] = []
    for report in sorted(reports, key=lambda item: item.id):
        rows.append(
            {
                "device_id": report.device_id,
                "device_name": device_names.get(report.device_id)
                if report.device_id is not None
                else None,
                "platform": report.platform,
                "collected_at": to_utc(report.collected_at).isoformat(),
                "reported_total_seconds": report.reported_total_seconds,
                "computed_apps_total_seconds": report.computed_apps_total_seconds,
                "discrepancy_seconds": report.discrepancy_seconds,
                "apps": categorize_apps(list(report.apps or [])),
            }
        )
    return rows


class ScreenTimeService:
    """Reads and writes ``screen_time_reports`` for a single owner."""

    def __init__(
        self, session: AsyncSession, *, timezone: str = DEFAULT_TIMEZONE
    ) -> None:
        self.session = session
        self.timezone = timezone

    async def _user_reports(
        self,
        user_id: int,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[ScreenTimeReport]:
        query = select(ScreenTimeReport).where(ScreenTimeReport.user_id == user_id)
        if start_date is not None:
            query = query.where(ScreenTimeReport.local_date >= start_date)
        if end_date is not None:
            query = query.where(ScreenTimeReport.local_date <= end_date)
        query = query.order_by(
            ScreenTimeReport.collected_at.desc(), ScreenTimeReport.id.desc()
        )
        return list((await self.session.scalars(query)).all())

    async def _device_names(self, reports: list[ScreenTimeReport]) -> dict[int, str]:
        device_ids = {r.device_id for r in reports if r.device_id is not None}
        if not device_ids:
            return {}
        rows = list(
            (
                await self.session.scalars(
                    select(Device).where(Device.id.in_(device_ids))
                )
            ).all()
        )
        return {device.id: device.name for device in rows}

    async def create_report(
        self, principal: Principal, payload, *, timezone: str | None = None
    ) -> ScreenTimeReport:
        """Store a report without ever rejecting a sum discrepancy."""
        zone = timezone or self.timezone
        collected_at = to_utc(payload.collected_at)
        local_date = payload.date or local_today(zone, collected_at)
        computed = sum(int(app.duration_seconds) for app in payload.apps)
        reported = int(payload.total_screen_time_seconds)
        device = principal.device
        platform = (payload.platform or (device.platform if device else None) or None)
        report = ScreenTimeReport(
            user_id=principal.user_id,
            device_id=device.id if device else None,
            platform=platform,
            collected_at=collected_at,
            local_date=local_date,
            reported_total_seconds=reported,
            computed_apps_total_seconds=computed,
            discrepancy_seconds=reported - computed,
            apps=[
                {"name": app.name, "duration_seconds": int(app.duration_seconds)}
                for app in payload.apps
            ],
        )
        self.session.add(report)
        await self.session.flush()
        return report

    async def get_report(
        self, user_id: int, report_id: int
    ) -> ScreenTimeReport | None:
        """One report, strictly scoped to the user (404 for foreign rows)."""
        return await self.session.scalar(
            select(ScreenTimeReport).where(
                ScreenTimeReport.id == report_id,
                ScreenTimeReport.user_id == user_id,
            )
        )

    async def today_summary(self, user_id: int) -> dict:
        today = local_today(self.timezone)
        reports = await self._user_reports(user_id, start_date=today, end_date=today)
        freshest = latest_reports_by_device(reports)
        device_names = await self._device_names(freshest)
        return {
            "date": today.isoformat(),
            "timezone": self.timezone,
            "total_seconds": sum(r.reported_total_seconds for r in freshest),
            "reports_count": len(freshest),
            "devices": device_breakdown(freshest, device_names),
        }

    async def daily(
        self, user_id: int, start_date: date | None, end_date: date | None
    ) -> dict:
        reports = await self._user_reports(
            user_id, start_date=start_date, end_date=end_date
        )
        device_names = await self._device_names(reports)
        days: list[dict] = []
        for day, day_reports in latest_reports_by_day(reports).items():
            days.append(
                {
                    "date": day.isoformat(),
                    "total_seconds": sum(r.reported_total_seconds for r in day_reports),
                    "reports_count": len(day_reports),
                    "devices": device_breakdown(day_reports, device_names),
                }
            )
        return {
            "timezone": self.timezone,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "days": days,
        }

    async def combined(self, user_id: int, day: date) -> dict:
        reports = await self._user_reports(user_id, start_date=day, end_date=day)
        freshest = latest_reports_by_device(reports)
        device_names = await self._device_names(freshest)
        return {
            "date": day.isoformat(),
            "timezone": self.timezone,
            "total_seconds": sum(r.reported_total_seconds for r in freshest),
            "reports_count": len(freshest),
            "devices": device_breakdown(freshest, device_names),
            "top_apps": apps_totals(freshest),
        }

    async def apps(
        self, user_id: int, start_date: date | None, end_date: date | None
    ) -> dict:
        reports = await self._user_reports(
            user_id, start_date=start_date, end_date=end_date
        )
        # Aggregate over the freshest snapshot of every day and device only.
        freshest = [
            report
            for day_reports in latest_reports_by_day(reports).values()
            for report in day_reports
        ]
        return {
            "timezone": self.timezone,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "apps": apps_totals(freshest),
        }

    async def weekly_comparison(self, user_id: int) -> dict:
        today = local_today(self.timezone)
        current_start = today - timedelta(days=today.weekday())  # Monday
        previous_start = current_start - timedelta(days=7)
        previous_end = current_start - timedelta(days=1)
        reports = await self._user_reports(
            user_id, start_date=previous_start, end_date=today
        )
        by_day = latest_reports_by_day(reports)

        def total_between(start: date, end: date) -> tuple[int, int]:
            days = 0
            seconds = 0
            for day, day_reports in by_day.items():
                if start <= day <= end:
                    days += 1
                    seconds += sum(r.reported_total_seconds for r in day_reports)
            return seconds, days

        current_seconds, current_days = total_between(current_start, today)
        previous_seconds, previous_days = total_between(previous_start, previous_end)
        delta = current_seconds - previous_seconds
        delta_percent = round(delta * 100 / previous_seconds, 1) if previous_seconds else None
        return {
            "timezone": self.timezone,
            "current": {
                "start_date": current_start.isoformat(),
                "end_date": today.isoformat(),
                "total_seconds": current_seconds,
                "days": current_days,
            },
            "previous": {
                "start_date": previous_start.isoformat(),
                "end_date": previous_end.isoformat(),
                "total_seconds": previous_seconds,
                "days": previous_days,
            },
            "delta_seconds": delta,
            "delta_percent": delta_percent,
        }
