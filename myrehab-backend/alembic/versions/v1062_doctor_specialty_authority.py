"""v1062: authoritative and auditable doctor specialty classification.

Revision ID: v1062_doctor_specialty_authority
Revises: v1061_territorial_continuity
"""
import sqlalchemy as sa
from alembic import op

revision = "v1062_doctor_specialty_authority"
down_revision = "v1061_territorial_continuity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("doctors", sa.Column("subspecialties", sa.JSON(), nullable=True))
    op.add_column("doctors", sa.Column("specialty_status", sa.String(24), nullable=False, server_default="unconfirmed"))
    op.add_column("doctors", sa.Column("specialty_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("doctors", sa.Column("specialty_version", sa.Integer(), nullable=False, server_default="1"))
    op.create_index("ix_doctors_specialty_status", "doctors", ["specialty_status"])
    op.execute("UPDATE doctors SET specialty_status = CASE WHEN is_verified AND specialty NOT IN ('', 'unspecified', 'general') THEN 'verified' WHEN specialty NOT IN ('', 'unspecified', 'general') THEN 'pending' ELSE 'unconfirmed' END")
    op.create_table(
        "doctor_specialty_audits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("doctor_id", sa.Integer(), sa.ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False),
        sa.Column("changed_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("previous_specialty", sa.String(100), nullable=True),
        sa.Column("previous_subspecialties", sa.JSON(), nullable=True),
        sa.Column("requested_specialty", sa.String(100), nullable=False),
        sa.Column("requested_subspecialties", sa.JSON(), nullable=True),
        sa.Column("previous_status", sa.String(24), nullable=True),
        sa.Column("resulting_status", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_doctor_specialty_audits_doctor_id", "doctor_specialty_audits", ["doctor_id"])
    op.add_column("education_registry", sa.Column("title_uz_cyrl", sa.String(255), nullable=True))
    op.add_column("education_registry", sa.Column("content_uz_cyrl", sa.Text(), nullable=True))
    op.create_table(
        "specialty_evidence_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("specialty", sa.String(100), nullable=False),
        sa.Column("subspecialty", sa.String(100), nullable=True),
        sa.Column("organization", sa.String(240), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(40), nullable=False),
        sa.Column("publication_date", sa.Date(), nullable=True),
        sa.Column("updated_date", sa.Date(), nullable=True),
        sa.Column("jurisdiction_scope", sa.String(240), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_identifier", sa.String(240), nullable=True),
        sa.Column("applicability", sa.Text(), nullable=False),
        sa.Column("original_language", sa.String(16), nullable=False, server_default="en"),
        sa.Column("available_locales", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("superseded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("superseded_by_id", sa.Integer(), sa.ForeignKey("specialty_evidence_sources.id"), nullable=True),
        sa.Column("verification_status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("specialty", "source_url", "version", name="uq_specialty_evidence_source_version"),
    )
    op.create_index("ix_specialty_evidence_sources_specialty", "specialty_evidence_sources", ["specialty"])
    op.create_index("ix_specialty_evidence_sources_subspecialty", "specialty_evidence_sources", ["subspecialty"])
    op.create_index("ix_specialty_evidence_sources_superseded", "specialty_evidence_sources", ["superseded"])
    op.create_index("ix_specialty_evidence_sources_verification_status", "specialty_evidence_sources", ["verification_status"])
    op.create_table(
        "content_evidence_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("content_id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("specialty_evidence_sources.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("evidence_context", sa.Text(), nullable=False),
        sa.Column("agreement_status", sa.String(24), nullable=False, server_default="single_source"),
        sa.Column("comparison_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("content_type", "content_id", "source_id", name="uq_content_evidence_link"),
    )
    op.create_index("ix_content_evidence_links_content_type", "content_evidence_links", ["content_type"])
    op.create_index("ix_content_evidence_links_content_id", "content_evidence_links", ["content_id"])
    op.create_index("ix_content_evidence_links_source_id", "content_evidence_links", ["source_id"])


def downgrade() -> None:
    op.drop_table("content_evidence_links")
    op.drop_table("specialty_evidence_sources")
    op.drop_column("education_registry", "content_uz_cyrl")
    op.drop_column("education_registry", "title_uz_cyrl")
    op.drop_table("doctor_specialty_audits")
    op.drop_index("ix_doctors_specialty_status", table_name="doctors")
    op.drop_column("doctors", "specialty_version")
    op.drop_column("doctors", "specialty_confirmed_at")
    op.drop_column("doctors", "specialty_status")
    op.drop_column("doctors", "subspecialties")
