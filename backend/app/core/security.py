"""Telegram, webhook and device-token security helpers."""

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qsl

from app.core.config import get_secret_values
from app.core.time import utc_now

__all__ = [
    "TelegramAuthError",
    "TelegramIdentity",
    "generate_device_token",
    "get_secret_values",
    "hash_device_token",
    "verify_telegram_init_data",
    "verify_webhook_secret",
]


class TelegramAuthError(ValueError):
    """Raised when Telegram initData cannot be trusted."""


@dataclass(frozen=True)
class TelegramIdentity:
    telegram_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None


def generate_device_token() -> str:
    return secrets.token_urlsafe(32)


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_webhook_secret(provided: str | None, expected: str | None) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def verify_telegram_init_data(
    raw: str | None,
    bot_token: str | None,
    *,
    max_age_seconds: int = 86_400,
    future_skew_seconds: int = 60,
    now: datetime | None = None,
) -> TelegramIdentity:
    """Verify Telegram WebApp initData using its documented HMAC algorithm."""
    if not raw or not bot_token:
        raise TelegramAuthError("Telegram authentication is not configured")
    raw = raw.removeprefix("?")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise TelegramAuthError("Malformed Telegram initData") from exc
    values: dict[str, str] = {}
    for key, value in pairs:
        if key in values:
            raise TelegramAuthError("Duplicate Telegram initData field")
        values[key] = value
    signature = values.pop("hash", "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
        raise TelegramAuthError("Missing or malformed Telegram signature")
    if not values.get("auth_date") or not values.get("user"):
        raise TelegramAuthError("Telegram initData is incomplete")
    try:
        auth_date = int(values["auth_date"])
    except ValueError as exc:
        raise TelegramAuthError("Invalid Telegram auth date") from exc
    current = int((now or utc_now()).timestamp())
    if auth_date > current + future_skew_seconds or current - auth_date > max_age_seconds:
        raise TelegramAuthError("Telegram initData has expired")

    data_check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(secret_key, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, signature.lower()):
        raise TelegramAuthError("Invalid Telegram signature")

    try:
        user = json.loads(values["user"])
    except (json.JSONDecodeError, TypeError) as exc:
        raise TelegramAuthError("Invalid Telegram user") from exc
    if not isinstance(user, dict) or type(user.get("id")) is not int or user["id"] <= 0:
        raise TelegramAuthError("Invalid Telegram user ID")
    if user.get("is_bot") is True:
        raise TelegramAuthError("Bot users cannot own the application")
    return TelegramIdentity(
        telegram_id=user["id"],
        username=user.get("username") if isinstance(user.get("username"), str) else None,
        first_name=user.get("first_name") if isinstance(user.get("first_name"), str) else None,
        last_name=user.get("last_name") if isinstance(user.get("last_name"), str) else None,
    )
