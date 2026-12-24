"""Pydantic schemas for the Mini App REST API."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

TaskStatusLiteral = Literal["todo", "in_progress", "done", "cancelled", "blocked"]
ReminderModeLiteral = Literal["auto", "manual", "off"]


class TaskCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=5000)
    due_at: str | None = None
    priority: int = Field(default=2, ge=1, le=3)
    reminder_mode: ReminderModeLiteral = "auto"

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title cannot be empty")
        return cleaned


class TaskUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=5000)
    due_at: str | None = None
    priority: int | None = Field(default=None, ge=1, le=3)
    status: TaskStatusLiteral | None = None
    reminder_mode: ReminderModeLiteral | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title cannot be empty")
        return cleaned


def _validate_image_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("image_url must start with http:// or https://")
    return cleaned


class EntryCreateIn(BaseModel):
    type: str = Field(default="Note", min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=10000)
    priority: int = Field(default=2, ge=1, le=3)
    tags: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    personal_notes: str | None = Field(default=None, max_length=10000)
    status_title: str | None = None
    image_url: str | None = Field(default=None, max_length=1024)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title cannot be empty")
        return cleaned

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, value: str | None) -> str | None:
        return _validate_image_url(value)


class EntryUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    description: str | None = Field(default=None, max_length=10000)
    priority: int | None = Field(default=None, ge=1, le=3)
    tags: list[str] | None = None
    details: dict[str, Any] | None = None
    personal_notes: str | None = Field(default=None, max_length=10000)
    status_title: str | None = None
    image_url: str | None = Field(default=None, max_length=1024)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title cannot be empty")
        return cleaned

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, value: str | None) -> str | None:
        return _validate_image_url(value)


class ReminderCreateIn(BaseModel):
    message_text: str = Field(min_length=1, max_length=1000)
    scheduled_at: str

    @field_validator("message_text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("message_text cannot be empty")
        return cleaned
