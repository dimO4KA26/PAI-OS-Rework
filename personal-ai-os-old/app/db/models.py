"""SQLAlchemy ORM models for the Personal AI OS database schema."""
from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.time import utcnow


class Base(DeclarativeBase):
    """Base class with common utilities."""

    def to_dict(self) -> dict[str, Any]:
        """Convert model instance to dictionary (for JSON serialization)."""
        result = {}
        for c in self.__table__.columns:  # type: ignore[attr-defined]
            value = getattr(self, c.name)
            # Convert datetime to ISO format string for JSON serialization
            if isinstance(value, datetime):
                result[c.name] = value.isoformat()
            else:
                result[c.name] = value
        return result


class EntityType(str, enum.Enum):
    """Supported entity types for action_log."""

    ENTRY = "entry"
    TASK = "task"
    PROJECT = "project"
    HABIT = "habit"
    MEMORY = "memory"
    REMINDER = "reminder"


class ActionType(str, enum.Enum):
    """Action types for action_log."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    RESTORE = "restore"


class ActorType(str, enum.Enum):
    """Actor types for action_log."""

    USER = "user"
    AI = "ai"
    SYSTEM = "system"


class ReminderStatus(str, enum.Enum):
    """Reminder statuses."""

    PENDING = "pending"
    SENT = "sent"
    CANCELLED = "cancelled"
    FAILED = "failed"


class MediaType(str, enum.Enum):
    """Temporary asset media types."""

    PHOTO = "photo"
    VOICE = "voice"
    DOCUMENT = "document"


class AssetStatus(str, enum.Enum):
    """Temporary asset processing statuses."""

    PENDING = "pending"
    PROCESSED = "processed"
    FAILED = "failed"


# ─── Core Tables ───


class User(Base):
    """Bot owner/user (single-user system, but extensible)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False, index=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Chisinau", nullable=False)
    settings_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    entries: Mapped[list[Entry]] = relationship(back_populates="user", cascade="all, delete-orphan")
    tasks: Mapped[list[Task]] = relationship(back_populates="user", cascade="all, delete-orphan")
    projects: Mapped[list[Project]] = relationship(back_populates="user", cascade="all, delete-orphan")
    memories: Mapped[list[AIMemory]] = relationship(back_populates="user", cascade="all, delete-orphan")
    reminders: Mapped[list[Reminder]] = relationship(back_populates="user", cascade="all, delete-orphan")
    assets: Mapped[list[TemporaryAsset]] = relationship(back_populates="user", cascade="all, delete-orphan")
    captures: Mapped[list[Capture]] = relationship(back_populates="user", cascade="all, delete-orphan")
    devices: Mapped[list[Device]] = relationship(back_populates="user", cascade="all, delete-orphan")
    screen_time: Mapped[list[ScreenTime]] = relationship(back_populates="user", cascade="all, delete-orphan")
    screen_time_reports: Mapped[list[ScreenTimeReport]] = relationship(back_populates="user", cascade="all, delete-orphan")


class StatusOption(Base):
    """Configurable status options for entries/tasks/projects."""

    __tablename__ = "status_options"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # entry, task, project
    title: Mapped[str] = mapped_column(String(64), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (
        UniqueConstraint("entity_type", "title", name="uq_status_type_title"),
        Index("ix_status_type_active_order", "entity_type", "active", "sort_order"),
    )


class Project(Base):
    """User projects (container for tasks, goals)."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)  # active, archived, completed
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False)  # 1=high, 2=medium, 3=low
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="projects")
    tasks: Mapped[list[Task]] = relationship(back_populates="project", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_project_user_deleted", "user_id", "deleted_at"),
        Index("ix_project_status_priority", "status", "priority"),
    )


# ─── Entries (Universal Cards) ───


class EntryType(str, enum.Enum):
    """Types of universal entries/cards."""

    IDEA = "Idea"
    NOTE = "Note"
    MOVIE = "Movie"
    SERIES = "Series"
    VIDEO = "Video"
    PRODUCT = "Product"
    PLACE = "Place"
    RECIPE = "Recipe"
    GOAL = "Goal"
    CONTACT = "Contact"
    BOOK = "Book"
    ARTICLE = "Article"
    TASK = "Task"
    EVENT = "Event"
    CUSTOM = "Custom"


class Entry(Base):
    """Universal entry/card: ideas, notes, media, products, places, etc."""

    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # EntryType value
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    status_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("status_options.id", ondelete="SET NULL"), nullable=True, index=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False)  # 1=high, 2=medium, 3=low

    source: Mapped[str | None] = mapped_column(String(64), nullable=True)  # telegram, web, voice, manual
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Flexible JSON fields
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    details_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)  # type-specific structured data
    personal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    confidence: Mapped[float] = mapped_column(default=1.0, nullable=False)  # AI confidence 0..1
    needs_ai_processing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    raw_input: Mapped[str | None] = mapped_column(Text, nullable=True)  # Original unprocessed input

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="entries")
    status: Mapped[StatusOption | None] = relationship()

    __table_args__ = (
        Index("ix_entry_user_type_deleted", "user_id", "type", "deleted_at"),
        Index("ix_entry_status_priority", "status_id", "priority"),
        Index("ix_entry_needs_ai", "needs_ai_processing", "created_at"),
        Index("ix_entry_created", "created_at"),
    )


# FTS5 virtual table for full-text search (created via migration)
# entries_fts(title, description, tags_text, personal_notes, details_text, entry_id UNINDEXED)


# ─── Tasks ───


class TaskStatus(str, enum.Enum):
    """Task statuses."""

    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"


class ReminderMode(str, enum.Enum):
    """Reminder modes for tasks."""

    AUTO = "auto"
    MANUAL = "manual"
    OFF = "off"


class Task(Base):
    """Tasks with deadlines, priorities, recurrence."""

    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )

    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(32), default=TaskStatus.TODO.value, nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False)  # 1=high, 2=medium, 3=low

    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    recurrence_rule: Mapped[str | None] = mapped_column(Text, nullable=True)  # RRULE string
    reminder_mode: Mapped[str] = mapped_column(
        String(16), default=ReminderMode.AUTO.value, nullable=False
    )  # auto, manual, off

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="tasks")
    project: Mapped[Project | None] = relationship(back_populates="tasks", lazy="selectin")
    reminders: Mapped[list[Reminder]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        primaryjoin="and_(foreign(Reminder.entity_id) == Task.id, foreign(Reminder.entity_type) == 'task')",
    )

    __table_args__ = (
        Index("ix_task_user_status_due", "user_id", "status", "due_at"),
        Index("ix_task_project", "project_id"),
        Index("ix_task_deleted", "deleted_at"),
    )


# ─── Reminders ───


class Reminder(Base):
    """Scheduled reminders (independent of AI)."""

    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)  # task, habit, custom
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)

    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    status: Mapped[str] = mapped_column(
        String(16), default=ReminderStatus.PENDING.value, nullable=False, index=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    user: Mapped[User] = relationship(back_populates="reminders")
    task: Mapped[Task | None] = relationship(
        back_populates="reminders",
        foreign_keys=[entity_id],
        primaryjoin="and_(Task.id == foreign(Reminder.entity_id), foreign(Reminder.entity_type) == 'task')",
    )

    __table_args__ = (
        Index("ix_reminder_status_scheduled", "status", "scheduled_at"),
        Index("ix_reminder_entity", "entity_type", "entity_id"),
    )


# ─── AI Memory ───


class MemoryType(str, enum.Enum):
    """Types of long-term AI memory."""

    GOAL = "goal"
    PROJECT = "project"
    PREFERENCE = "preference"
    FACT = "fact"
    DECISION = "decision"


class AIMemory(Base):
    """Long-term memory for AI context (facts, preferences, goals)."""

    __tablename__ = "ai_memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    memory_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # MemoryType value
    content: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(default=1.0, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="memories")

    __table_args__ = (
        Index("ix_memory_user_type_active", "user_id", "memory_type", "active"),
        Index("ix_memory_deleted", "deleted_at"),
    )


# ─── Action Log (Undo/History) ───


class ActionLog(Base):
    """Immutable log of all mutations for undo/history."""

    __tablename__ = "action_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # Group related actions
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)  # ActionType value
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # EntityType value
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)

    before_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    actor: Mapped[str] = mapped_column(String(16), nullable=False)  # ActorType value

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    __table_args__ = (
        Index("ix_action_log_reversed_created", "reversed_at", "created_at"),
        Index("ix_action_log_entity", "entity_type", "entity_id"),
        Index("ix_action_log_correlation", "correlation_id"),
    )


# ─── Temporary Assets ───


class TemporaryAsset(Base):
    """Downloaded media files with TTL for cleanup."""

    __tablename__ = "temporary_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    telegram_file_id: Mapped[str] = mapped_column(String(256), nullable=False)
    local_path: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(String(16), nullable=False)  # MediaType value

    status: Mapped[str] = mapped_column(String(16), default=AssetStatus.PENDING.value, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="assets")

    __table_args__ = (
        Index("ix_asset_expires_deleted", "expires_at", "deleted_at"),
        Index("ix_asset_user_status", "user_id", "status"),
    )


# ─── Captures (iPhone Quick Capture) ───


class CaptureStatus(str, enum.Enum):
    """Capture processing status."""

    PENDING = "pending"           # Registered, waiting for upload
    UPLOADED = "uploaded"         # Original file uploaded
    TRANSCRIBING = "transcribing" # Audio transcription in progress
    EXTRACTING = "extracting"     # AI extraction in progress
    VALIDATING = "validating"     # Smart validation / confidence check
    CREATING = "creating"         # Creating Entry/Task/Inbox item
    COMPLETED = "completed"       # Successfully processed
    FAILED = "failed"             # Processing failed (retryable)
    REVIEW = "review"             # Needs manual review (low confidence)
    ARCHIVED = "archived"         # Archived, no further processing

    # ─── Video link processing statuses ───
    VIDEO_EXTRACTING = "video_extracting"     # yt-dlp metadata extraction
    VIDEO_DOWNLOADING = "video_downloading"   # Audio download in progress
    VIDEO_TRANSCRIBING = "video_transcribing" # Chunked audio transcription
    VIDEO_OCR = "video_ocr"                   # Frame extraction + OCR
    VIDEO_SUMMARIZING = "video_summarizing"   # AI summary generation
    VIDEO_RETRYING = "video_retrying"         # Queued for retry after failure
    VIDEO_UNAVAILABLE = "video_unavailable"   # Extraction/auth unavailable
    VIDEO_REJECTED = "video_rejected"         # Hard limits exceeded (duration/size)


class CaptureSource(str, enum.Enum):
    """Capture source type."""

    VOICE = "voice"
    TEXT = "text"
    VIDEO = "video"  # Video link submitted via text capture


class Capture(Base):
    """iPhone Quick Capture - original audio/text from device."""

    __tablename__ = "captures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    uuid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)  # Client-generated UUID
    device_id: Mapped[int] = mapped_column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True, index=True)

    source: Mapped[str] = mapped_column(String(16), nullable=False)  # CaptureSource value
    status: Mapped[str] = mapped_column(String(16), default=CaptureStatus.PENDING.value, nullable=False, index=True)

    # Original file (preserved forever)
    original_filename: Mapped[str | None] = mapped_column(String(256), nullable=True)
    original_path: Mapped[str | None] = mapped_column(String(512), nullable=True)  # Relative to CAPTURE_STORAGE_DIR
    original_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mime_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(nullable=True)

    # Text content (for text captures or transcribed audio)
    text_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)

    # Processing
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processing_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # ─── Video link processing fields ───
    video_url: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)        # Original video URL
    video_platform: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)  # youtube, tiktok, ...
    video_external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)  # Platform video ID
    video_title: Mapped[str | None] = mapped_column(Text, nullable=True)                  # Original video title
    video_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)    # Video duration in seconds
    thumbnail_url: Mapped[str | None] = mapped_column(Text, nullable=True)                # Thumbnail reference (URL or local path)
    ai_title: Mapped[str | None] = mapped_column(Text, nullable=True)                     # AI-generated short title
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)                   # AI-generated short summary
    full_transcript: Mapped[str | None] = mapped_column(Text, nullable=True)              # Merged transcript
    transcript_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)    # Provider that transcribed
    # Enhanced metadata from yt-dlp
    video_description: Mapped[str | None] = mapped_column(Text, nullable=True)            # Video description
    video_tags: Mapped[str | None] = mapped_column(Text, nullable=True)                   # JSON list of tags/hashtags
    video_comment_count: Mapped[int | None] = mapped_column(Integer, nullable=True)       # Number of comments
    video_like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)          # Number of likes
    video_upload_date: Mapped[str | None] = mapped_column(String(8), nullable=True)       # Upload date YYYYMMDD
    # OCR fields
    video_path: Mapped[str | None] = mapped_column(Text, nullable=True)                   # Downloaded video file for OCR
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)                     # Combined OCR text from frames
    ocr_frames_processed: Mapped[int | None] = mapped_column(Integer, nullable=True)      # Total frames processed
    ocr_frames_with_text: Mapped[int | None] = mapped_column(Integer, nullable=True)      # Frames containing text

    # Timestamps
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)  # Device timestamp
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    # Relationships
    user: Mapped[User] = relationship(back_populates="captures")
    device: Mapped[Device | None] = relationship(back_populates="captures")
    entity_links: Mapped[list[CaptureEntityLink]] = relationship(back_populates="capture", cascade="all, delete-orphan")
    processing_runs: Mapped[list[CaptureProcessingRun]] = relationship(back_populates="capture", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_capture_device_status", "device_id", "status"),
        Index("ix_capture_captured_at", "captured_at"),
        Index("ix_capture_sha256_status", "original_sha256", "status"),
    )


class DeviceType(str, enum.Enum):
    """Type of registered device."""
    IPHONE = "iphone"
    PC = "pc"


class Device(Base):
    """Registered devices (iPhone, PC) for data upload."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(128), nullable=False)  # User-friendly name
    device_type: Mapped[str] = mapped_column(String(16), nullable=False, default=DeviceType.IPHONE.value)  # iphone, pc
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)  # SHA256(token)
    token_prefix: Mapped[str] = mapped_column(String(8), nullable=False, index=True)  # First 8 chars for identification

    # Registration flow (one-time code)
    pending_code: Mapped[str | None] = mapped_column(String(12), nullable=True, unique=True, index=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    user: Mapped[User] = relationship(back_populates="devices")
    captures: Mapped[list[Capture]] = relationship(back_populates="device")
    screen_time_reports: Mapped[list[ScreenTimeReport]] = relationship()


class CaptureEntityLink(Base):
    """Links captures to created entities (Entry/Task/Inbox)."""

    __tablename__ = "capture_entity_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capture_id: Mapped[int] = mapped_column(Integer, ForeignKey("captures.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)  # entry, task, inbox
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    capture: Mapped[Capture] = relationship(back_populates="entity_links")

    __table_args__ = (
        UniqueConstraint("capture_id", "entity_type", "entity_id", name="uq_capture_entity"),
        Index("ix_capture_entity_link_entity", "entity_type", "entity_id"),
    )


class CaptureProcessingRun(Base):
    """Record of each processing attempt for a capture."""

    __tablename__ = "capture_processing_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capture_id: Mapped[int] = mapped_column(Integer, ForeignKey("captures.id", ondelete="CASCADE"), nullable=False, index=True)
    run_number: Mapped[int] = mapped_column(Integer, nullable=False)

    stage: Mapped[str] = mapped_column(String(32), nullable=False)  # transcribe, extract, validate, create, notify
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # started, completed, failed
    input_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    capture: Mapped[Capture] = relationship(back_populates="processing_runs")

    __table_args__ = (
        UniqueConstraint("capture_id", "run_number", name="uq_capture_run"),
        Index("ix_capture_run_status", "status"),
    )


# ─── Screen Time (PC + iPhone) ───


class ScreenTimeSource(str, enum.Enum):
    """Source device for screen time records."""

    PC = "pc"
    IPHONE = "iphone"


class ScreenTime(Base):
    """Screen time record: time spent in an app on a given device."""

    __tablename__ = "screen_time"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # pc | iphone
    app_name: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # social, games, work, other
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)  # YYYY-MM-DD (local)

    # Relationships
    user: Mapped[User] = relationship(back_populates="screen_time")

    __table_args__ = (
        Index("ix_screen_time_user_device_date", "user_id", "device", "date"),
        Index("ix_screen_time_category_date", "category", "date"),
    )


class ScreenTimeReport(Base):
    """Daily screen time report from iPhone Shortcut.
    
    Stores a complete daily snapshot including the reported total from iOS
    and the calculated sum of individual app durations for discrepancy tracking.
    Multiple reports per day are supported (snapshots at different times).
    Daily statistics use the latest snapshot (most recent collected_at).
    """

    __tablename__ = "screen_time_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    collected_at_raw: Mapped[str] = mapped_column(String(32), nullable=False)  # Original ISO string with timezone
    local_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)  # YYYY-MM-DD
    reported_total_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    app_duration_sum_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    total_difference_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    has_discrepancy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    apps_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    user: Mapped[User] = relationship(back_populates="screen_time_reports")
    device: Mapped[Device] = relationship()

    __table_args__ = (
        # Idempotency: one report per device per collected_at timestamp
        UniqueConstraint("device_id", "collected_at", name="uq_screen_time_report_device_collected"),
        Index("ix_screen_time_reports_user_date", "user_id", "local_date"),
        Index("ix_screen_time_reports_user_device_date", "user_id", "device_id", "local_date"),
    )


class HabitNoteRecord(Base):
    """A user's habit journal note, synchronized across clients."""

    __tablename__ = "habit_notes"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    habit_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    __table_args__ = (Index("ix_habit_notes_user_habit_created", "user_id", "habit_id", "created_at"),)


class UserPreference(Base):
    """Per-user customization shared across devices."""

    __tablename__ = "user_preferences"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class WorkoutSessionRecord(Base):
    """Server-side workout history and AI evaluation for one user's session."""

    __tablename__ = "workout_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    bodyweight: Mapped[float] = mapped_column(nullable=False)
    sets_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    ai_evaluation_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(128), nullable=True)

    __table_args__ = (Index("ix_workout_sessions_user_created", "user_id", "created_at"),)


# ─── Schema Migrations & Settings ───


class SchemaMigration(Base):
    """Track applied schema migrations."""

    __tablename__ = "schema_migrations"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Setting(Base):
    """Key-value settings store."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# ─── Event Listeners for Updated_At ───


def _set_updated_at(mapper, connection, target):
    """Auto-update updated_at on modification."""
    if hasattr(target, "updated_at"):
        target.updated_at = utcnow()


# Register for models that have updated_at
for model in [Project, Entry, Task, AIMemory, Setting, Capture]:
    event.listen(model, "before_update", _set_updated_at)