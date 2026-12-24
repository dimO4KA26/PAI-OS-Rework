"""Telegram HMAC, webhook and logging security."""

from datetime import timedelta

import pytest

from app.core.config import Settings, get_secret_values
from app.core.logging import mask_secrets
from app.core.security import TelegramAuthError, verify_telegram_init_data, verify_webhook_secret
from app.core.time import utc_now


def test_telegram_hmac_rejects_tampering_and_expiry(sign_init_data):
    raw = sign_init_data("bot-token", 123)
    identity = verify_telegram_init_data(raw, "bot-token")
    assert identity.telegram_id == 123
    with pytest.raises(TelegramAuthError):
        verify_telegram_init_data(
            raw.replace("query_id=test-query", "query_id=changed"), "bot-token"
        )
    expired = sign_init_data("bot-token", 123, auth_date=utc_now() - timedelta(days=2))
    with pytest.raises(TelegramAuthError):
        verify_telegram_init_data(expired, "bot-token")
    with pytest.raises(TelegramAuthError):
        verify_telegram_init_data(None, "bot-token")


def test_webhook_secret_is_fail_closed():
    assert not verify_webhook_secret(None, "secret")
    assert not verify_webhook_secret("secret", None)
    assert not verify_webhook_secret("wrong", "secret")
    assert verify_webhook_secret("secret", "secret")


def test_all_configured_secrets_are_masked():
    settings = Settings(
        telegram_bot_token="telegram-secret",
        webhook_secret="webhook-secret",
        gemini_api_key="gemini-secret",
        groq_api_key="groq-secret",
        openrouter_api_key="openrouter-secret",
        omniroute_api_key="omniroute-secret",
        ai_fallback_api_key="fallback-secret",
        video_fallback_api_key="video-secret",
        tmdb_api_key="tmdb-secret",
        device_token="device-secret",
    )
    values = get_secret_values(settings)
    assert {"fallback-secret", "video-secret", "tmdb-secret", "device-secret"} <= set(values)
    message = " ".join(values) + " Bearer dynamic-token api_key=dynamic-key"
    masked = mask_secrets(message, values)
    assert all(value not in masked for value in values)
    assert "dynamic-token" not in masked
    assert "dynamic-key" not in masked
