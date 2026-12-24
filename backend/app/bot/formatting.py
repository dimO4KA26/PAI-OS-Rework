"""HTML escaping helpers for every Telegram HTML message."""

from html import escape as _escape

__all__ = ["bold", "code", "esc", "format_duration"]


def esc(value: object) -> str:
    """Escape any user-supplied or dynamic value for Telegram parse_mode=HTML."""
    return _escape(str(value), quote=True)


def bold(value: object) -> str:
    return f"<b>{esc(value)}</b>"


def code(value: object) -> str:
    return f"<code>{esc(value)}</code>"


def format_duration(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours} ч {minutes} мин"
    if minutes:
        return f"{minutes} мин {secs} с"
    return f"{secs} с"
