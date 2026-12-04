"""v920: Drop Jitsi residue from teleconsult_sessions

Jitsi is no longer used by the platform. This migration:
1. Backfills rows where platform='jitsi' to NULL (callers now explicitly
   set 'zoom' or another provider; rows with 'jitsi' are legacy artefacts).
2. Removes the server_default value of 'jitsi' from the platform column so
   new rows that omit the field get NULL instead of a stale provider name.

Note: provider-agnostic columns (`platform`, `room_url`) are intentionally
kept — they are used by non-Jitsi providers (zoom, teams, custom). Only the
Jitsi-specific default/backfill is removed here.

Revision ID: v920_drop_jitsi_residue
Revises: 3836af455cd2
Create Date: 2026-04-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision: str = "v920_drop_jitsi_residue"
down_revision: Union[str, None] = "3836af455cd2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if "teleconsult_sessions" not in inspector.get_table_names():
        return

    columns = {c["name"]: c for c in inspector.get_columns("teleconsult_sessions")}
    if "platform" not in columns:
        return

    # 1. Backfill legacy 'jitsi' rows to NULL so the value no longer appears
    #    anywhere in the dataset. Idempotent — if already NULL, this is a no-op.
    op.execute(
        text(
            "UPDATE teleconsult_sessions "
            "SET platform = NULL "
            "WHERE platform = 'jitsi'"
        )
    )

    # 2. Drop the server_default so new rows that omit `platform` get NULL.
    op.alter_column(
        "teleconsult_sessions",
        "platform",
        existing_type=sa.String(length=50),
        server_default=None,
        existing_nullable=True,
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if "teleconsult_sessions" not in inspector.get_table_names():
        return

    columns = {c["name"]: c for c in inspector.get_columns("teleconsult_sessions")}
    if "platform" not in columns:
        return

    # Restore the previous 'jitsi' default (no data backfill — we have no way
    # to know which rows originally held 'jitsi' vs another provider).
    op.alter_column(
        "teleconsult_sessions",
        "platform",
        existing_type=sa.String(length=50),
        server_default="jitsi",
        existing_nullable=True,
    )
