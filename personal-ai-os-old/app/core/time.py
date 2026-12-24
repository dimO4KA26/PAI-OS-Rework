"""Timezone and UTC datetime helpers."""

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Europe/Chisinau"


def now_utc() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC)


# Alias for backward compatibility
utcnow = now_utc


def ensure_utc(dt: datetime, assume_tz: str = DEFAULT_TIMEZONE) -> datetime:
    """Convert any datetime to timezone-aware UTC.

    Naive datetimes are localized to ``assume_tz`` before converting to UTC.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(assume_tz))
    return dt.astimezone(UTC)


def to_storage_utc(dt: datetime, assume_tz: str = DEFAULT_TIMEZONE) -> datetime:
    """Normalize a datetime to naive UTC for storage in SQLite DATETIME columns.

    SQLite has no timezone type and strips tzinfo without converting, so any
    aware (or naive local) datetime must be converted to UTC before persisting.
    """
    return ensure_utc(dt, assume_tz=assume_tz).replace(tzinfo=None)


def to_local(dt: datetime, tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    """Convert a datetime to the target local timezone (Europe/Chisinau by default)."""
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.astimezone(ZoneInfo(tz_name))


def to_utc(dt: datetime, tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    """Convert a local or aware datetime to UTC."""
    return ensure_utc(dt, assume_tz=tz_name)


def parse_relative_due(
    text: str,
    *,
    base_time: datetime | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
) -> datetime | None:
    """Parse Russian relative expressions like "через 2 минуты" into an aware local datetime.

    Uses the exact current time (including seconds) so short delays are not rounded away.
    Returns None when the text has no supported relative expression.
    """
    pattern = re.compile(
        r"через\s+(?:"
        r"(?P<num>\d+)\s*(?P<unit>сек(?:унд[аы]?)?|мин(?:ут[аы]?)?|час(?:а|ов)?|ч|д(?:ень|ня|ней)|недел(?:ю|и|ь)|месяц(?:а|ев)?)"
        r"|(?P<single>полчаса|минуту|час|день|неделю|месяц))"
        r"(?![а-яёa-z])",
        re.IGNORECASE,
    )
    match = pattern.search(text or "")
    if not match:
        return None

    single = (match.group("single") or "").lower()
    if single:
        deltas = {
            "полчаса": timedelta(minutes=30),
            "минуту": timedelta(minutes=1),
            "час": timedelta(hours=1),
            "день": timedelta(days=1),
            "неделю": timedelta(weeks=1),
            "месяц": timedelta(days=30),
        }
        delta = deltas[single]
    else:
        amount = int(match.group("num"))
        unit = match.group("unit").lower()
        if unit.startswith("сек"):
            delta = timedelta(seconds=amount)
        elif unit.startswith("мин"):
            delta = timedelta(minutes=amount)
        elif unit == "ч" or unit.startswith("час"):
            delta = timedelta(hours=amount)
        elif unit.startswith("д"):
            delta = timedelta(days=amount)
        elif unit.startswith("нед"):
            delta = timedelta(weeks=amount)
        elif unit.startswith("мес"):
            delta = timedelta(days=30 * amount)
        else:
            return None

    base = to_local(base_time or now_utc(), tz_name) if base_time is None else (
        to_local(base_time, tz_name) if base_time.tzinfo else base_time.replace(tzinfo=ZoneInfo(tz_name))
    )
    return (base.replace(microsecond=0) + delta).replace(microsecond=0)


def parse_iso_datetime(value: str, default_tz: str = DEFAULT_TIMEZONE) -> datetime:
    """Parse an ISO-8601 date or datetime string and return timezone-aware UTC datetime.

    Supports trailing 'Z' as UTC. Naive inputs are interpreted in ``default_tz``.
    """
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    parsed = datetime.fromisoformat(cleaned)
    return ensure_utc(parsed, assume_tz=default_tz)


def format_local(
    dt: datetime,
    tz_name: str = DEFAULT_TIMEZONE,
    *,
    with_time: bool = True,
) -> str:
    """Format a datetime for display in the user's local timezone."""
    local_dt = to_local(dt, tz_name=tz_name)
    return local_dt.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


# Alias for backwards compatibility
def format_datetime_local(dt: datetime, tz_name: str = DEFAULT_TIMEZONE) -> str:
    """Format a datetime for display in the user's local timezone (alias for format_local)."""
    return format_local(dt, tz_name, with_time=True)


def parse_datetime_flexible(value: str, default_tz: str = DEFAULT_TIMEZONE) -> datetime | None:
    """Parse a datetime from various flexible formats.
    
    Supports:
    - ISO 8601 formats (with/without timezone)
    - Relative formats like "today", "tomorrow", "in 2 hours"
    - Date formats like "2024-01-15", "15.01.2024"
    - Time formats like "10:30", "10:30:00"
    
    Returns None if parsing fails.
    """
    import re
    from datetime import timedelta
    
    value = value.strip().lower()
    if not value:
        return None
    
    now = now_utc()
    tz = ZoneInfo(default_tz)
    
    # Try ISO format first
    try:
        return parse_iso_datetime(value, default_tz)
    except (ValueError, AttributeError):
        pass
    
    # Relative keywords
    if value in ("now", "today"):
        return now
    if value == "tomorrow":
        return now + timedelta(days=1)
    if value == "yesterday":
        return now - timedelta(days=1)
    
    # "in X hours/minutes/days/weeks"
    rel_match = re.match(r"^in\s+(\d+)\s*(hour|hours|hr|hrs|minute|minutes|min|mins|day|days|week|weeks)\s*$", value)
    if rel_match:
        amount = int(rel_match.group(1))
        unit = rel_match.group(2)
        if unit.startswith("hour") or unit in ("hr", "hrs"):
            return now + timedelta(hours=amount)
        if unit.startswith("minute") or unit in ("min", "mins"):
            return now + timedelta(minutes=amount)
        if unit.startswith("day"):
            return now + timedelta(days=amount)
        if unit.startswith("week"):
            return now + timedelta(weeks=amount)
    
    # Date formats like "15.01.2024" or "15.01.24"
    date_match = re.match(r"^(\d{1,2})[./](\d{1,2})[./](\d{2,4})\s*$", value)
    if date_match:
        day, month, year = map(int, date_match.groups())
        if year < 100:
            year += 2000
        try:
            return datetime(year, month, day, tzinfo=tz).astimezone(UTC)
        except ValueError:
            pass
    
    # Date with time like "15.01.2024 10:30" or "2024-01-15 10:30"
    dt_match = re.match(r"^(\d{1,4}[-./]\d{1,2}[-./]\d{1,4})\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*$", value)
    if dt_match:
        date_part, time_part = dt_match.groups()
        try:
            parsed_date = parse_iso_datetime(date_part + "T00:00:00", default_tz)
            h, m, *s = map(int, time_part.split(":"))
            parsed_date = parsed_date.replace(hour=h, minute=m, second=s[0] if s else 0)
            return parsed_date
        except (ValueError, AttributeError):
            pass
    
    # Time only like "10:30" or "10:30:00" - assume today
    time_match = re.match(r"^(\d{1,2}:\d{2}(?::\d{2})?)\s*$", value)
    if time_match:
        try:
            h, m, *s = map(int, time_match.group(1).split(":"))
            today_local = to_local(now, default_tz)
            return datetime(today_local.year, today_local.month, today_local.day, h, m, s[0] if s else 0, tzinfo=tz).astimezone(UTC)
        except ValueError:
            pass
    
    return None
