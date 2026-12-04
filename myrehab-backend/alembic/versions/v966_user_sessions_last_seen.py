"""v966: add user_sessions.last_seen_at.

Backs the "Last active X ago" indicator on the clinic admin Settings page.
The column is touched on each authenticated request; nullable so existing rows
stay valid until they're refreshed.

Revision ID: v966_user_sessions_last_seen
Revises: v965_clinic_profile_fields
Create Date: 2026-05-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v966_user_sessions_last_seen"
down_revision = "v965_clinic_profile_fields"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_sessions",
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_sessions", "last_seen_at")
