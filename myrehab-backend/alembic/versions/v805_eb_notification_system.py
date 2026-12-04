"""v805 - Evidence-based notification system tables

Creates:
  - eb_content: DB-backed education/fear/nutrition content (replaces hardcoded dicts)
  - eb_evidence_store: Ingested PubMed evidence for doctor EB feed
  - doctor_eb_preferences: Doctor specialty/digest preferences
  - eb_doctor_updates: Delivered EB updates to doctors (audit trail)

Revision ID: v805_eb_notification_system
Revises: v804_phone_only_pending_reg
Create Date: 2026-03-22
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision = "v805_eb_notification_system"
down_revision = "v804_phone_only_pending_reg"
branch_labels = None
depends_on = None


def upgrade():
    # ═══════════════════════════════════════════════════════════════
    # 1. eb_content — DB-backed education/fear/nutrition content
    #    Replaces hardcoded EDUCATION_FACTS, FEAR_REASSURANCE_MESSAGES
    # ═══════════════════════════════════════════════════════════════
    op.create_table(
        "eb_content",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("content_type", sa.String(50), nullable=False, index=True),
        # content_type: education_micro, fear_reassurance, nutrition_tip, contextual_tip
        sa.Column("condition_category", sa.String(100), nullable=False, index=True),
        # condition_category: disc_herniation, stroke, knee_oa, cardiac, chronic_pain, default, all
        sa.Column("title_en", sa.Text(), nullable=False),
        sa.Column("title_ru", sa.Text(), nullable=True),
        sa.Column("title_uz", sa.Text(), nullable=True),
        sa.Column("body_en", sa.Text(), nullable=False),
        sa.Column("body_ru", sa.Text(), nullable=True),
        sa.Column("body_uz", sa.Text(), nullable=True),
        sa.Column("evidence_source", sa.String(500), nullable=True),
        # e.g. "Moseley 2004", "NICE NG59 2020", "JOSPT CPG 2023"
        sa.Column("evidence_level", sa.String(10), nullable=True),
        # A, B, C, Expert
        sa.Column("pmid", sa.String(20), nullable=True),
        sa.Column("sort_order", sa.Integer(), default=0),
        sa.Column("is_active", sa.Boolean(), default=True, index=True),
        sa.Column("version", sa.Integer(), default=1),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
    )
    op.create_index("ix_eb_content_type_category", "eb_content", ["content_type", "condition_category"])

    # ═══════════════════════════════════════════════════════════════
    # 2. eb_evidence_store — Ingested PubMed/guideline evidence
    #    for doctor EB feed. Populated by ingestion pipeline.
    # ═══════════════════════════════════════════════════════════════
    op.create_table(
        "eb_evidence_store",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("pmid", sa.String(20), nullable=True, unique=True, index=True),
        sa.Column("doi", sa.String(100), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("abstract_text", sa.Text(), nullable=True),
        sa.Column("study_type", sa.String(50), nullable=True),
        # rct, meta_analysis, systematic_review, guideline, practice_changing
        sa.Column("evidence_level", sa.String(10), nullable=True),
        # A, B, C
        sa.Column("sample_size", sa.Integer(), nullable=True),
        sa.Column("specialty_tags", ARRAY(sa.String(100)), nullable=True),
        # ["cardiology", "heart_failure"], ["neurology", "stroke_rehab"]
        sa.Column("condition_tags", ARRAY(sa.String(100)), nullable=True),
        sa.Column("source_society", sa.String(200), nullable=True),
        # ESC, AHA, AAN, WHO, ISPRM, etc.
        sa.Column("published_date", sa.Date(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("summary_en", sa.Text(), nullable=True),
        # Claude-generated micro-format summary
        sa.Column("summary_ru", sa.Text(), nullable=True),
        sa.Column("summary_uz", sa.Text(), nullable=True),
        sa.Column("what_changed", sa.Text(), nullable=True),
        sa.Column("why_it_matters", sa.Text(), nullable=True),
        sa.Column("action_for_doctor", sa.Text(), nullable=True),
        sa.Column("is_urgent", sa.Boolean(), default=False),
        # Major guideline change or safety issue
        sa.Column("is_retracted", sa.Boolean(), default=False),
        sa.Column("is_active", sa.Boolean(), default=True, index=True),
        sa.Column("raw_metadata", JSONB, nullable=True),
        # Full PubMed metadata for audit
    )
    op.create_index("ix_eb_evidence_specialty", "eb_evidence_store", ["specialty_tags"], postgresql_using="gin")
    op.create_index("ix_eb_evidence_study_type", "eb_evidence_store", ["study_type"])

    # ═══════════════════════════════════════════════════════════════
    # 3. doctor_eb_preferences — Doctor specialty/digest settings
    # ═══════════════════════════════════════════════════════════════
    op.create_table(
        "doctor_eb_preferences",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("doctor_id", sa.Integer(), sa.ForeignKey("doctors.id", ondelete="CASCADE"), unique=True, nullable=False, index=True),
        sa.Column("specialty", sa.String(100), nullable=True),
        # Overrides doctor.specialty if set; e.g. "neurology"
        sa.Column("subspecialties", ARRAY(sa.String(100)), nullable=True),
        # ["stroke_rehab", "ms", "vestibular"]
        sa.Column("digest_frequency", sa.String(20), default="weekly"),
        # daily, weekly, monthly
        sa.Column("include_study_types", ARRAY(sa.String(50)), nullable=True),
        # ["rct", "meta_analysis", "systematic_review", "guideline"]
        sa.Column("min_evidence_level", sa.String(10), default="B"),
        # A, B, C — filter out below this
        sa.Column("min_sample_size", sa.Integer(), default=50),
        sa.Column("notification_channel", sa.String(20), default="push"),
        # push, in_app, email
        sa.Column("is_active", sa.Boolean(), default=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()),
    )

    # ═══════════════════════════════════════════════════════════════
    # 4. eb_doctor_updates — Audit trail of delivered EB updates
    # ═══════════════════════════════════════════════════════════════
    op.create_table(
        "eb_doctor_updates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("doctor_id", sa.Integer(), sa.ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("evidence_id", sa.Integer(), sa.ForeignKey("eb_evidence_store.id", ondelete="CASCADE"), nullable=False),
        sa.Column("delivery_type", sa.String(30), nullable=False),
        # digest, urgent_alert, weekly_summary
        sa.Column("notification_id", sa.Integer(), nullable=True),
        # FK to notifications table if delivered via push
        sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expanded_at", sa.DateTime(timezone=True), nullable=True),
        # When doctor clicked "Full summary"
    )
    op.create_index("ix_eb_doctor_updates_doctor_evidence", "eb_doctor_updates", ["doctor_id", "evidence_id"], unique=True)


def downgrade():
    op.drop_table("eb_doctor_updates")
    op.drop_table("doctor_eb_preferences")
    op.drop_table("eb_evidence_store")
    op.drop_table("eb_content")
