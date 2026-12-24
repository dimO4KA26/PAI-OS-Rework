"""Telegram WebApp initData verification for the Mini App API."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Annotated, Any
from urllib.parse import parse_qsl

from fastapi import Header, HTTPException, status

from app.config import get_settings


def validate_telegram_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age_seconds: int = 86400,
    now: float | None = None,
) -> dict[str, Any]:
    """Validate Telegram Mini App initData and return parsed user info.

    Implements https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    Raises ValueError when the payload is missing, malformed, forged or expired.
    """
    if not init_data or not init_data.strip():
        raise ValueError("missing initData")

    pairs = parse_qsl(init_data, keep_blank_values=True)
    data: dict[str, str] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate key in initData")
        data[key] = value

    received_hash = data.pop("hash", "")
    if not received_hash:
        raise ValueError("missing hash")

    data_check_string = "\n".join(f"{key}={data[key]}" for key in sorted(data))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed_hash, received_hash.lower()):
        raise ValueError("invalid signature")

    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError as exc:
        raise ValueError("invalid auth_date") from exc

    now_ts = time.time() if now is None else now
    if auth_date <= 0:
        raise ValueError("missing auth_date")
    if now_ts - auth_date > max_age_seconds:
        raise ValueError("initData expired")
    if auth_date - now_ts > 300:
        raise ValueError("auth_date is in the future")

    try:
        user = json.loads(data.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise ValueError("invalid user payload") from exc

    if not isinstance(user, dict) or not user.get("id"):
        raise ValueError("user payload has no id")

    return {"user": user, "auth_date": auth_date, "data": data}


async def get_current_user_id(
    x_telegram_init_data: Annotated[str | None, Header(alias="X-Telegram-Init-Data")] = None,
) -> int:
    """FastAPI dependency: returns the owner's Telegram ID or raises 401/403."""
    settings = get_settings()
    if not x_telegram_init_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram authorization required",
        )

    try:
        parsed = validate_telegram_init_data(
            x_telegram_init_data,
            settings.bot_token,
            max_age_seconds=settings.MINIAPP_AUTH_MAX_AGE_SECONDS,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Telegram authorization: {exc}",
        ) from exc

    try:
        user_id = int(parsed["user"]["id"])
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Telegram user id",
        ) from exc

    if user_id != settings.OWNER_TELEGRAM_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied",
        )

    return user_id
