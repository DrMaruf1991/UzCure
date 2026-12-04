"""v963: quarantined_uploads — audit trail for failed upload safety scans.

P1-005 remediation (2026-05-11). Stores metadata about uploads rejected by
signature validation or malware scanning. File bytes are NOT stored —
only the SHA-256 digest, declared/actual MIME, verdict, and timestamps.

Net-new single table. Model lives at app/models/quarantined_upload.py.

Revision ID: v963_quarantined_uploads
Revises: v962_qty_float_to_numeric
Create Date: 2026-05-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v998_quarantined_uploads"
down_revision = "v997_float_to_numeric_clinical_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quarantined_uploads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "uploaded_by_user_id", sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "clinic_id", sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("declared_content_type", sa.String(length=120), nullable=True),
        sa.Column("actual_content_type", sa.String(length=120), nullable=True),
        sa.Column("scan_verdict", sa.String(length=40), nullable=False),
        sa.Column("scan_signature", sa.String(length=255), nullable=True),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_quarantined_uploads_uploaded_by_user_id",
        "quarantined_uploads",
        ["uploaded_by_user_id"],
    )
    op.create_index(
        "ix_quarantined_uploads_clinic_id",
        "quarantined_uploads",
        ["clinic_id"],
    )
    op.create_index(
        "ix_quarantined_uploads_scan_verdict",
        "quarantined_uploads",
        ["scan_verdict"],
    )
    op.create_index(
        "ix_quarantined_uploads_sha256",
        "quarantined_uploads",
        ["sha256"],
    )
    op.create_index(
        "ix_quarantined_uploads_created_at",
        "quarantined_uploads",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_quarantined_uploads_created_at",
        table_name="quarantined_uploads",
    )
    op.drop_index(
        "ix_quarantined_uploads_sha256",
        table_name="quarantined_uploads",
    )
    op.drop_index(
        "ix_quarantined_uploads_scan_verdict",
        table_name="quarantined_uploads",
    )
    op.drop_index(
        "ix_quarantined_uploads_clinic_id",
        table_name="quarantined_uploads",
    )
    op.drop_index(
        "ix_quarantined_uploads_uploaded_by_user_id",
        table_name="quarantined_uploads",
    )
    op.drop_table("quarantined_uploads")
