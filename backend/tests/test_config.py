"""Configuration defaults and strict video concurrency."""

import pytest
from pydantic import ValidationError

from app.core.config import PROJECT_ROOT, Settings


def test_defaults_and_uppercase_names():
    settings = Settings(OWNER_TELEGRAM_ID=123, TELEGRAM_BOT_TOKEN="token")
    assert settings.owner_telegram_id == 123
    assert settings.telegram_bot_token == "token"
    assert settings.timezone == "Europe/Chisinau"
    assert settings.video_concurrency == 1
    assert settings.video_frame_scan_enabled is False
    with pytest.raises(ValidationError):
        Settings(video_concurrency=2)


def test_empty_numeric_values_use_none_or_defaults(tmp_path, monkeypatch):
    for name in (
        "OWNER_TELEGRAM_ID",
        "PORT",
        "AI_RETRY_MAX_ATTEMPTS",
        "WORKER_POLL_INTERVAL_SECONDS",
        "CAPTURE_PROCESSING_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "OWNER_TELEGRAM_ID=\nPORT=\nAI_RETRY_MAX_ATTEMPTS=\n"
        "WORKER_POLL_INTERVAL_SECONDS=\nCAPTURE_PROCESSING_TIMEOUT_SECONDS=\n"
    )
    settings = Settings(_env_file=env)
    assert settings.owner_telegram_id is None
    assert settings.port == 8000
    assert settings.ai_retry_max_attempts == 3
    assert settings.worker_poll_interval_seconds == 2
    assert settings.capture_processing_timeout_seconds == 1800
    assert Settings(OWNER_TELEGRAM_ID="").owner_telegram_id is None
    with pytest.raises(ValidationError):
        Settings(owner_telegram_id="not-a-number")


def test_env_example_loads_without_errors(monkeypatch):
    for name in (
        "OWNER_TELEGRAM_ID",
        "PORT",
        "VIDEO_CONCURRENCY",
        "AI_RETRY_MAX_ATTEMPTS",
        "AI_TEXT_MODEL",
        "AI_AUDIO_MODEL",
        "CAPTURE_PROCESSING_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=PROJECT_ROOT / ".env.example")
    assert settings.owner_telegram_id is None
    assert settings.port == 8000
    assert settings.video_concurrency == 1
    assert settings.capture_processing_timeout_seconds == 1800
    assert settings.ai_text_model == "gemini-flash-latest"
    assert settings.ai_audio_model == "whisper-large-v3-turbo"
