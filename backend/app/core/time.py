"""UTC-aware datetime helpers and the default local timezone."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

UTC = UTC
DEFAULT_TIMEZONE = "Europe/Chisinau"


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_utc(value: datetime) -> datetime:
    """Normalize aware datetimes to UTC; interpret naive values as UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def local_today(zone: str = DEFAULT_TIMEZONE, now: datetime | None = None) -> date:
    return to_utc(now or utc_now()).astimezone(ZoneInfo(zone)).date()


def start_of_local_day(day: date, zone: str = DEFAULT_TIMEZONE) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ZoneInfo(zone)).astimezone(UTC)
