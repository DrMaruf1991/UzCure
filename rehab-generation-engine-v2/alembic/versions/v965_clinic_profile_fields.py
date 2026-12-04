"""v965: add clinic profile fields (website, founded_year).

Adds two optional columns to `clinics` to back the clinic admin Settings page.
Both are nullable so existing rows stay valid; no backfill needed.

Revision ID: v965_clinic_profile_fields
Revises: v964_otp_phone_hash
Create Date: 2026-05-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v965_clinic_profile_fields"
down_revision = "v964_otp_phone_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "clinics",
        sa.Column("website", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "clinics",
        sa.Column("founded_year", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("clinics", "founded_year")
    op.drop_column("clinics", "website")
