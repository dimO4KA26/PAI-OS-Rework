"""Tests for configuration, timezone helpers, owner security, and log secret redaction."""

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.core.logging import SecretRedactingFilter
from app.core.security import PermissionDeniedError, assert_owner, is_owner, redact_secrets
from app.core.time import format_local, parse_iso_datetime, to_local, to_utc


def test_settings_loads_valid_values_and_masks_secrets(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        BOT_TOKEN="12345678:AABBCCDDEEFFGGHHIIJJKKLLMMNNOOPP",
        OWNER_TELEGRAM_ID=987654321,
        AI_API_KEY="sk-test-secret-key-999",
        AI_BASE_URL="https://example.com/v1/",
        DATABASE_PATH=tmp_path / "db.sqlite",
        TEMP_ASSET_DIR=tmp_path / "tmp",
        BACKUP_DIR=tmp_path / "backups",
    )
    assert settings.TIMEZONE == "Europe/Chisinau"
    assert settings.AI_BASE_URL == "https://example.com/v1"
    assert "AABBCCDDEEFF" not in repr(settings)
    assert "sk-test-secret-key-999" not in repr(settings)
    assert settings.get_secret_values() == [
        "12345678:AABBCCDDEEFFGGHHIIJJKKLLMMNNOOPP",
        "sk-test-secret-key-999",
    ]
    settings.ensure_runtime_dirs()
    assert settings.TEMP_ASSET_DIR.is_dir()
    assert settings.BACKUP_DIR.is_dir()


def test_settings_rejects_invalid_timezone_and_owner_id() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, BOT_TOKEN="123:abc", OWNER_TELEGRAM_ID=1, TIMEZONE="Invalid/Zone")

    with pytest.raises(ValidationError):
        Settings(_env_file=None, BOT_TOKEN="123:abc", OWNER_TELEGRAM_ID=0)


def test_timezone_conversion_chisinau_winter_and_summer() -> None:
    # Winter in Europe/Chisinau is UTC+2
    utc_winter = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    local_winter = to_local(utc_winter, "Europe/Chisinau")
    assert local_winter.hour == 12
    assert format_local(utc_winter) == "15.01.2026 12:00"

    # Summer in Europe/Chisinau is UTC+3 (EEST)
    utc_summer = datetime(2026, 7, 15, 10, 0, tzinfo=UTC)
    local_summer = to_local(utc_summer, "Europe/Chisinau")
    assert local_summer.hour == 13

    # Naive input parsed as Europe/Chisinau converts accurately to UTC
    parsed = parse_iso_datetime("2026-07-15T18:00:00", default_tz="Europe/Chisinau")
    assert parsed == datetime(2026, 7, 15, 15, 0, tzinfo=UTC)
    assert to_utc(datetime(2026, 1, 15, 12, 0), "Europe/Chisinau") == utc_winter


def test_owner_check_strictness() -> None:
    assert is_owner(12345, 12345) is True
    assert is_owner(99999, 12345) is False
    assert is_owner(None, 12345) is False
    assert is_owner(True, 1) is False
    assert is_owner(0, 0) is False

    assert_owner(12345, 12345)
    with pytest.raises(PermissionDeniedError):
        assert_owner(54321, 12345)


def test_secret_redaction_and_logging_filter() -> None:
    bot_token = "12345678:AABBCCDDEEFFGGHHIIJJKKLLMMNNOOPP"
    api_key = "sk-supersecret-12345"
    raw = f"Calling https://api.telegram.org/bot{bot_token}/getMe with {api_key}"
    cleaned = redact_secrets(raw, [bot_token, api_key])
    assert bot_token not in cleaned
    assert api_key not in cleaned

    filt = SecretRedactingFilter([bot_token, api_key])
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed request token=%s key=%s",
        args=(bot_token, api_key),
        exc_info=None,
    )
    assert filt.filter(record) is True
    formatted = record.getMessage()
    assert bot_token not in formatted
    assert api_key not in formatted
