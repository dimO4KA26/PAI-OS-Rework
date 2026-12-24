"""Configuration defaults and strict video concurrency."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_and_uppercase_names():
    settings = Settings(OWNER_TELEGRAM_ID=123, TELEGRAM_BOT_TOKEN="token")
    assert settings.owner_telegram_id == 123
    assert settings.telegram_bot_token == "token"
    assert settings.timezone == "Europe/Chisinau"
    assert settings.video_concurrency == 1
    assert settings.video_frame_scan_enabled is False
    with pytest.raises(ValidationError):
        Settings(video_concurrency=2)
