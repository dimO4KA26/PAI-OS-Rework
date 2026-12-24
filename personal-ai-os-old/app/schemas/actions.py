"""Pydantic schemas for Action Log and Undo operations."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ActionLogResponse(BaseModel):
    """Schema for action log response."""

    id: int
    correlation_id: str
    action_type: str
    entity_type: str
    entity_id: int
    before_json: dict[str, Any] | None = None
    after_json: dict[str, Any] | None = None
    actor: str
    created_at: datetime
    reversed_at: datetime | None = None

    class Config:
        from_attributes = True


class UndoRequest(BaseModel):
    """Schema for undo request."""

    action_id: int | None = None
    correlation_id: str | None = None
    confirm: bool = False


class UndoResponse(BaseModel):
    """Schema for undo response."""

    success: bool
    message: str
    reversed_count: int = 0