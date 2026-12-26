"""Application settings and secret discovery for log masking."""

import os
from functools import lru_cache
from pathlib import Path
from typing import get_args

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _numeric_field(annotation: object) -> bool:
    if annotation in (int, float):
        return True
    return any(_numeric_field(argument) for argument in get_args(annotation))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    timezone: str = "Europe/Chisinau"
    public_base_url: str | None = None
    cors_origins: str | None = None
    database_url: str = "sqlite+aiosqlite:///./data/pai-os.db"
    backup_dir: str = "./data/backups"

    telegram_bot_token: str | None = Field(default=None, repr=False)
    owner_telegram_id: int | None = None
    webhook_secret: str | None = Field(default=None, repr=False)
    init_data_max_age_seconds: int = Field(default=86_400, ge=1)
    init_data_future_skew_seconds: int = Field(default=60, ge=0)

    ai_text_provider: str = "gemini"
    ai_text_model: str = "gemini-flash-latest"
    ai_audio_provider: str = "groq"
    ai_audio_model: str = "whisper-large-v3-turbo"
    ai_vision_provider: str = "gemini"
    ai_vision_model: str = "gemini-flash-latest"
    ai_search_provider: str = "gemini"
    ai_search_model: str = "gemini-flash-latest"
    ai_fallback_provider: str = "openrouter"
    ai_fallback_base_url: str | None = None
    ai_fallback_api_key: str | None = Field(default=None, repr=False)
    ai_fallback_model: str | None = None
    ai_text_fallback_model: str | None = None
    ai_audio_fallback_model: str | None = None
    ai_vision_fallback_model: str | None = None
    ai_search_fallback_model: str | None = None
    ai_retry_max_attempts: int = Field(default=3, ge=1)
    ai_retry_backoff_seconds: float = Field(default=1, ge=0)
    ai_request_timeout_seconds: float = Field(default=30, gt=0)
    gemini_api_key: str | None = Field(default=None, repr=False)
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    groq_api_key: str | None = Field(default=None, repr=False)
    groq_base_url: str = "https://api.groq.com/openai/v1"
    openrouter_api_key: str | None = Field(default=None, repr=False)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    omniroute_api_key: str | None = Field(default=None, repr=False)
    omniroute_base_url: str | None = None

    worker_poll_interval_seconds: float = Field(default=2, gt=0)
    capture_processing_timeout_seconds: int = Field(default=1800, ge=1)
    scheduler_tick_seconds: int = Field(default=60, ge=60, le=60)
    video_concurrency: int = Field(default=1, ge=1, le=1)
    video_frame_scan_enabled: bool = False
    # Comments are best-effort only: disabled by default so a video card
    # never pays for an extra yt-dlp request (or its memory) on the 1 GB VM.
    video_comments_enabled: bool = False
    # Optional Netscape cookies.txt for YouTube on the server. The path is
    # a server-side secret location: never logged, never stored in metadata.
    ytdlp_cookies_file: str = Field(default="", repr=False)
    video_temp_dir: str = "./data/tmp/video"
    video_fallback_api_key: str | None = Field(default=None, repr=False)
    video_fallback_api_url: str | None = None
    tmdb_api_key: str | None = Field(default=None, repr=False)

    api_base_url: str | None = None
    device_token: str | None = Field(default=None, repr=False)

    @model_validator(mode="before")
    @classmethod
    def normalize_names(cls, values: object) -> object:
        if not isinstance(values, dict):
            return values
        normalized = {}
        for key, value in values.items():
            name = key.lower() if isinstance(key, str) else key
            field = cls.model_fields.get(name) if isinstance(name, str) else None
            if field and isinstance(value, str) and not value.strip():
                if _numeric_field(field.annotation):
                    value = field.default if not field.is_required() else None
                elif type(None) in get_args(field.annotation):
                    value = None
            normalized[name] = value
        return normalized


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def get_secret_values(settings: Settings | None = None) -> tuple[str, ...]:
    """Return configured secrets, including fallback keys, without exposing their names."""
    settings = settings or get_settings()
    values: set[str] = set()
    for name in type(settings).model_fields:
        if name.endswith(("_key", "_token", "_secret", "_password")):
            value = getattr(settings, name)
            if isinstance(value, str) and value:
                values.add(value)
    # The yt-dlp cookies file path must never reach logs either: treat the
    # configured location itself as a secret value for masking purposes.
    cookies_file = getattr(settings, "ytdlp_cookies_file", "")
    if isinstance(cookies_file, str) and cookies_file:
        values.add(cookies_file)
    for name, value in os.environ.items():
        upper = name.upper()
        if value and (upper.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
                      or upper == "YTDLP_COOKIES_FILE"):
            values.add(value)
    return tuple(sorted(values, key=lambda value: (-len(value), value)))
