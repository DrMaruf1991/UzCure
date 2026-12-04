"""v707: DB consolidation — condition_system_map + icd10_keyword_map

Revision ID: v707_db_consolidation
Revises: v706_merge_heads
Create Date: 2026-03-06
"""
from alembic import op
import sqlalchemy as sa

revision = "v707_db_consolidation"
down_revision = "v706_merge_heads"
branch_labels = None
depends_on = None


def upgrade():
    # 6.2: Condition → body_system mapping
    op.create_table(
        "condition_system_map",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column("keyword", sa.String(255), nullable=False, index=True, unique=True),
        sa.Column("body_system", sa.String(50), nullable=False, index=True),
        sa.Column("priority", sa.Float(), default=1.0),
        sa.Column("language", sa.String(5), default="en"),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("source", sa.String(50), default="seed"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # 6.5a: ICD-10 keyword mapping
    op.create_table(
        "icd10_keyword_map",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column("keyword", sa.String(255), nullable=False, index=True, unique=True),
        sa.Column("icd10_code", sa.String(10), nullable=False, index=True),
        sa.Column("display_en", sa.String(255), nullable=True),
        sa.Column("display_ru", sa.String(255), nullable=True),
        sa.Column("display_uz", sa.String(255), nullable=True),
        sa.Column("language", sa.String(5), default="en"),
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("source", sa.String(50), default="seed"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("icd10_keyword_map")
    op.drop_table("condition_system_map")
