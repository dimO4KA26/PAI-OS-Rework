"""reminder claimed_at for the sending-claim recovery flow

Revision ID: 0003_reminder_claimed_at
Revises: 0002_workout_ai_review
Create Date: 2026-12-25 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import app.db.base

revision: str = "0003_reminder_claimed_at"
down_revision: str | Sequence[str] | None = "0002_workout_ai_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reminders",
        sa.Column(
            "claimed_at",
            app.db.base.UTCDateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("reminders", "claimed_at")
