"""Pydantic schemas for Task operations."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TaskBase(BaseModel):
    """Base task fields."""

    title: str = Field(..., min_length=1, max_length=512)
    description: str | None = None
    project_id: int | None = None
    priority: int = Field(default=2, ge=1, le=3)
    due_at: datetime | None = None
    recurrence_rule: str | None = None
    reminder_mode: str = Field(default="auto", pattern="^(auto|manual|off)$")


class TaskCreate(TaskBase):
    """Schema for creating a task."""

    status: str = Field(default="todo")


class TaskUpdate(BaseModel):
    """Schema for updating a task."""

    title: str | None = Field(None, min_length=1, max_length=512)
    description: str | None = None
    project_id: int | None = None
    status: str | None = None
    priority: int | None = Field(None, ge=1, le=3)
    due_at: datetime | None = None
    recurrence_rule: str | None = None
    reminder_mode: str | None = Field(None, pattern="^(auto|manual|off)$")


class TaskResponse(TaskBase):
    """Schema for task response."""

    id: int
    user_id: int
    status: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    deleted_at: datetime | None = None

    class Config:
        from_attributes = True


class TaskListResponse(BaseModel):
    """Paginated task list response."""

    items: list[TaskResponse]
    total: int
    limit: int
    offset: int