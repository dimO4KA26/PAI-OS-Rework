"""Pydantic schemas for AI operations (Intent classification, Extraction, Clarification)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, HttpUrl


class IntentType(str, Enum):
    """Types of user intents."""

    CREATE_TASK = "create_task"
    CREATE_ENTRY = "create_entry"
    UPDATE_ENTITY = "update_entity"
    DELETE_ENTITY = "delete_entity"
    SEARCH = "search"
    LIST_TASKS = "list_tasks"
    LIST_ENTRIES = "list_entries"
    TODAY = "today"
    INBOX = "inbox"
    UNDO = "undo"
    BACKUP = "backup"
    HELP = "help"
    SETTINGS = "settings"
    CHAT = "chat"
    UNKNOWN = "unknown"


class EntityKind(str, Enum):
    """Entity kinds that can be manipulated."""

    TASK = "task"
    ENTRY = "entry"
    PROJECT = "project"
    MEMORY = "memory"


class IntentResult(BaseModel):
    """Result of intent classification."""

    intent: IntentType
    confidence: float = Field(..., ge=0.0, le=1.0)
    entities: dict[str, Any] = Field(default_factory=dict)
    needs_clarification: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    raw_text: str
    response_text: str | None = None


class ExtractedCard(BaseModel):
    """Extracted structured data from user input (text, URL, photo, voice)."""

    # Core fields
    type: str = Field(..., description="Entry type: Idea, Note, Movie, Series, Video, Product, Place, Recipe, Goal, etc.")
    title: str = Field(..., min_length=1, max_length=512)
    description: str | None = None

    # Classification
    status: str | None = Field(None, description="Status: New, In Progress, Done, Archived, Rejected")
    priority: int = Field(default=2, ge=1, le=3, description="1=high, 2=medium, 3=low")

    # Source tracking
    source: str | None = Field(None, description="telegram, web, voice, manual")
    source_url: HttpUrl | None = None
    image_url: HttpUrl | None = None

    # Flexible structured data
    tags: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict, description="Type-specific structured data")
    personal_notes: str | None = None

    # AI metadata
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    needs_ai_processing: bool = False
    raw_input: str | None = None

    # Task-specific fields (when type implies task)
    is_task: bool = False
    due_at: datetime | None = None
    recurrence_rule: str | None = None
    reminder_mode: str = Field(default="auto")


class ClarifyQuestion(BaseModel):
    """A clarification question from AI to user."""

    question: str
    field: str = Field(..., description="Field this question relates to")
    options: list[str] = Field(default_factory=list, description="Suggested options if applicable")


class ClarifyResponse(BaseModel):
    """Response to clarification questions."""

    answers: dict[str, str] = Field(..., description="Field -> answer mapping")


class AIInboxItem(BaseModel):
    """Item in the AI inbox queue."""

    id: int
    raw_input: str
    input_type: str = Field(..., pattern="^(text|url|photo|voice|forward)$")
    telegram_message_id: int | None = None
    status: str = Field(default="pending", pattern="^(pending|processing|done|failed)$")
    extracted_card: ExtractedCard | None = None
    error: str | None = None
    created_at: datetime
    processed_at: datetime | None = None


class AIProviderRequest(BaseModel):
    """Request to AI provider for chat completion."""

    messages: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = None
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2000)
    response_format: dict[str, Any] | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None


class AIProviderResponse(BaseModel):
    """Response from AI provider."""

    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    finish_reason: str | None = None
    usage: dict[str, int] | None = None
    model: str | None = None


class AISettings(BaseModel):
    """AI-related settings."""

    enabled: bool = True
    provider: str = Field(default="openai_compatible", description="openai_compatible, omniroute")
    model: str = Field(default="gpt-4o-mini")
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2000)
    timeout_seconds: int = Field(default=30)
    fallback_enabled: bool = True