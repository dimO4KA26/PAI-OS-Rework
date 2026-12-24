"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Telegram
    BOT_TOKEN: SecretStr = Field(..., description="Telegram Bot API token")
    OWNER_TELEGRAM_ID: int = Field(..., gt=0, description="Numeric Telegram ID of the sole owner")

    # Cloud AI Gateway (OpenAI-compatible or "gemini" for Google Interactions API)
    AI_PROVIDER: str = Field(default="openai_compatible")
    AI_BASE_URL: str = Field(default="https://api.openai.com/v1")
    AI_API_KEY: SecretStr | None = Field(default=None)
    AI_MODEL: str = Field(default="gpt-4o-mini")
    AI_VISION_MODEL: str = Field(default="gpt-4o-mini")
    AI_AUDIO_MODEL: str = Field(default="whisper-1")
    AI_FALLBACK_MODEL: str = Field(default="")
    AI_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    AI_MAX_RETRIES: int = Field(default=2, ge=0, le=5)

    # External Search (optional)
    SEARCH_API_KEY: SecretStr | None = Field(default=None)
    SEARCH_PROVIDER: str = Field(default="")

    # Storage & Timezone
    DATABASE_PATH: Path = Field(default=Path("data/personal_ai_os.db"))
    TIMEZONE: str = Field(default="Europe/Chisinau")

    # Temporary assets & Backups
    TEMP_ASSET_DIR: Path = Field(default=Path("data/tmp"))
    TEMP_ASSET_TTL_HOURS: int = Field(default=24, ge=1, le=720)
    BACKUP_DIR: Path = Field(default=Path("data/backups"))
    MAX_LOCAL_BACKUPS: int = Field(default=14, ge=1, le=100)

    # Screen time ingest token (for PC tracker script + iPhone shortcut).
    # When set, POST /api/screentime/ingest accepts X-Screentime-Token header.
    SCREENTIME_INGEST_TOKEN: str = Field(default="", description="Ingest token for screen time script/shortcut")

    # Capture settings (iPhone Quick Capture)
    CAPTURE_STORAGE_DIR: Path = Field(default=Path("data/captures"))
    CAPTURE_MAX_UPLOAD_MB: int = Field(default=25, ge=1, le=500)
    CAPTURE_MAX_DURATION_SECONDS: int = Field(default=300, ge=10, le=3600)
    CAPTURE_AUTO_CREATE_MIN_CONFIDENCE: float = Field(default=0.85, ge=0.0, le=1.0)
    CAPTURE_WORKER_POLL_SECONDS: int = Field(default=10, ge=1, le=300)
    CAPTURE_MAX_RETRIES: int = Field(default=5, ge=0, le=20)
    CAPTURE_DEVICE_AUTH_ENABLED: bool = Field(default=True)

    # Video link processing settings
    VIDEO_MAX_DOWNLOAD_MB: int = Field(default=100, ge=10, le=2000, description="Max video download size in MB")
    VIDEO_MAX_DURATION_SECONDS: int = Field(default=600, ge=60, le=7200, description="Max video duration for transcription in seconds")
    VIDEO_CHUNK_DURATION_SECONDS: int = Field(default=300, ge=60, le=600, description="Chunk duration for long audio transcription in seconds")
    VIDEO_CHUNK_OVERLAP_SECONDS: int = Field(default=5, ge=0, le=60, description="Overlap between audio chunks in seconds")
    VIDEO_MAX_CONCURRENT_CHUNKS: int = Field(default=3, ge=1, le=10, description="Max concurrent transcription chunks")
    VIDEO_THUMBNAIL_DIR: Path = Field(default=Path("data/thumbnails"), description="Directory for cached thumbnails")
    VIDEO_THUMBNAIL_MAX_WIDTH: int = Field(default=480, ge=100, le=1920, description="Max thumbnail width")
    VIDEO_THUMBNAIL_MAX_SIZE_MB: float = Field(default=0.5, ge=0.05, le=10.0, description="Max thumbnail size in MB")
    
    # Video fallback provider (for transcription/summarization when primary fails)
    VIDEO_FALLBACK_BASE_URL: str = Field(default="", description="Fallback provider base URL")
    VIDEO_FALLBACK_MODEL: str = Field(default="", description="Fallback provider model name")
    VIDEO_FALLBACK_API_KEY: SecretStr | None = Field(default=None, description="Fallback provider API key")
    VIDEO_FALLBACK_TIMEOUT_SECONDS: float = Field(default=60.0, ge=5.0, le=300.0, description="Fallback provider timeout")
    
    # yt-dlp settings
    YTDLP_PATH: str = Field(default="yt-dlp", description="Path to yt-dlp executable")
    YTDLP_UPDATE_LOCK_SECONDS: int = Field(default=3600, ge=60, le=86400, description="Min seconds between yt-dlp self-updates")
    YTDLP_COOKIES_ENABLED: bool = Field(default=False, description="Enable cookies for yt-dlp")
    YTDLP_COOKIES_FILE: str = Field(default="", description="Path to cookies file for yt-dlp")
    YTDLP_JS_RUNTIME: str = Field(default="", description="Path to deno executable for JS challenge solving (e.g. bin/deno.exe)")
    YTDLP_FFMPEG_LOCATION: str = Field(default="", description="Path to ffmpeg directory for yt-dlp")
    
    # Video OCR settings
    VIDEO_OCR_MAX_FRAMES: int = Field(default=20, ge=1, le=100, description="Max frames to extract for OCR")
    VIDEO_OCR_MAX_CONCURRENT: int = Field(default=3, ge=1, le=10, description="Max concurrent OCR requests")

    # HTTP Server & Scheduler
    HOST: str = Field(default="127.0.0.1")
    PORT: int = Field(default=8000, ge=1, le=65535)
    # Public HTTPS base URL for the Telegram Mini App (e.g. https://89-168-122-242.sslip.io)
    PUBLIC_URL: str = Field(default="")
    MINIAPP_AUTH_MAX_AGE_SECONDS: int = Field(default=86400, ge=300, le=604800)
    AUTO_IMAGE_FETCH: bool = Field(default=True)
    SCHEDULER_POLL_SECONDS: int = Field(default=15, ge=5, le=300)
    LOG_LEVEL: str = Field(default="INFO")

    @field_validator("TIMEZONE")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Ensure the configured timezone is a valid IANA timezone."""
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown timezone: {value}") from exc
        return value

    @field_validator("AI_BASE_URL")
    @classmethod
    def normalize_base_url(cls, value: str) -> str:
        """Strip trailing slashes from AI base URL."""
        return value.strip().rstrip("/")

    @property
    def bot_token(self) -> str:
        """Return the raw Telegram bot token."""
        return self.BOT_TOKEN.get_secret_value()

    @property
    def ai_api_key(self) -> str | None:
        """Return the raw AI API key, if configured."""
        if self.AI_API_KEY is None:
            return None
        value = self.AI_API_KEY.get_secret_value().strip()
        return value or None

    @property
    def video_fallback_api_key(self) -> str | None:
        """Return the raw video fallback API key, if configured."""
        if self.VIDEO_FALLBACK_API_KEY is None:
            return None
        value = self.VIDEO_FALLBACK_API_KEY.get_secret_value().strip()
        return value or None

    @property
    def video_fallback_configured(self) -> bool:
        """Return True if video fallback provider is configured."""
        return bool(self.VIDEO_FALLBACK_BASE_URL.strip() and self.video_fallback_api_key)

    @property
    def ai_base_url(self) -> str:
        """Return the OpenAI-compatible base URL."""
        return self.AI_BASE_URL

    @property
    def ai_model(self) -> str:
        """Return the text model name."""
        return self.AI_MODEL

    @property
    def zoneinfo(self) -> ZoneInfo:
        """Return the ZoneInfo object for the configured timezone."""
        return ZoneInfo(self.TIMEZONE)

    @property
    def database_url(self) -> str:
        """Return the database URL for SQLAlchemy."""
        return f"sqlite+aiosqlite:///{self.DATABASE_PATH}"

    @property
    def database_echo(self) -> bool:
        """Return True if SQLAlchemy should echo SQL statements."""
        return self.LOG_LEVEL.upper() == "DEBUG"

    @property
    def ai_configured(self) -> bool:
        """Return True if at least an AI model and API key/base URL are configured."""
        return bool(self.AI_MODEL.strip() and self.AI_BASE_URL.strip())

    def get_secret_values(self) -> list[str]:
        """Return non-empty secret strings for log redaction."""
        secrets: list[str] = []
        for secret in (self.BOT_TOKEN, self.AI_API_KEY, self.SEARCH_API_KEY, self.VIDEO_FALLBACK_API_KEY):
            if secret is not None:
                raw = secret.get_secret_value().strip()
                if raw:
                    secrets.append(raw)
        return secrets

    def ensure_runtime_dirs(self) -> None:
        """Create required runtime directories for database, temp files, backups, and captures."""
        self.DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.TEMP_ASSET_DIR.mkdir(parents=True, exist_ok=True)
        self.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        self.CAPTURE_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        self.VIDEO_THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
