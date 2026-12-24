"""Security helpers: owner verification and secret redaction."""

import re
from collections.abc import Iterable

_TELEGRAM_BOT_TOKEN_PATTERN = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b")


class PermissionDeniedError(PermissionError):
    """Raised when an unauthorized Telegram user or client attempts access."""


def is_owner(telegram_user_id: int | None, owner_id: int) -> bool:
    """Verify strictly that the numeric Telegram user ID matches OWNER_TELEGRAM_ID."""
    if isinstance(telegram_user_id, bool) or not isinstance(telegram_user_id, int):
        return False
    if isinstance(owner_id, bool) or not isinstance(owner_id, int):
        return False
    return telegram_user_id > 0 and owner_id > 0 and telegram_user_id == owner_id


def assert_owner(telegram_user_id: int | None, owner_id: int) -> None:
    """Raise PermissionDeniedError if caller is not the configured owner."""
    if not is_owner(telegram_user_id, owner_id):
        raise PermissionDeniedError("Access denied: unauthorized user")


def redact_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Replace known secrets and Telegram bot token patterns with [REDACTED]."""
    masked = _TELEGRAM_BOT_TOKEN_PATTERN.sub("[REDACTED_BOT_TOKEN]", text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            masked = masked.replace(secret, "[REDACTED]")
    return masked


def check_owner_access(telegram_user_id: int | None) -> bool:
    """Check if the given Telegram user ID is the owner."""
    from app.config import get_settings
    settings = get_settings()
    return is_owner(telegram_user_id, settings.OWNER_TELEGRAM_ID)
