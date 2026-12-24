"""Pydantic schemas for Entry operations."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, HttpUrl


class EntryBase(BaseModel):
    """Base entry fields."""

    type: str = Field(..., description="Entry type (Idea, Note, Movie, etc.)")
    title: str = Field(..., min_length=1, max_length=512)
    description: str | None = None
    priority: int = Field(default=2, ge=1, le=3)
    source: str | None = None
    source_url: HttpUrl | None = None
    image_url: HttpUrl | None = None
    tags: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)
    personal_notes: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    raw_input: str | None = None


class EntryCreate(EntryBase):
    """Schema for creating an entry."""

    status_id: int | None = None
    needs_ai_processing: bool = False


class EntryUpdate(BaseModel):
    """Schema for updating an entry (all fields optional)."""

    title: str | None = Field(None, min_length=1, max_length=512)
    description: str | None = None
    status_id: int | None = None
    priority: int | None = Field(None, ge=1, le=3)
    tags: list[str] | None = None
    details: dict[str, Any] | None = None
    personal_notes: str | None = None
    image_url: HttpUrl | None = None
    confidence: float | None = Field(None, ge=0.0, le=1.0)


class EntryResponse(EntryBase):
    """Schema for entry response."""

    id: int
    user_id: int
    status_id: int | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None

    class Config:
        from_attributes = True


class EntrySearchResult(BaseModel):
    """Schema for search results with snippet."""

    entry: EntryResponse
    snippet: str | None = None
    rank: float | None = None


class EntryListResponse(BaseModel):
    """Paginated entry list response."""

    items: list[EntryResponse]
    total: int
    limit: int
    offset: int