"""workout ai review columns

Revision ID: 0002_workout_ai_review
Revises: 0001_initial
Create Date: 2026-12-24 19:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.db.base

revision: str = "0002_workout_ai_review"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workout_sessions",
        sa.Column("ai_review", sa.Text(), nullable=True),
    )
    op.add_column(
        "workout_sessions",
        sa.Column("ai_model", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "workout_sessions",
        sa.Column(
            "ai_reviewed_at",
            app.db.base.UTCDateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("workout_sessions", "ai_reviewed_at")
    op.drop_column("workout_sessions", "ai_model")
    op.drop_column("workout_sessions", "ai_review")
