"""v714: add lifecycle event and doctor review models for PDF-aligned semantics.

Revision ID: v714_semantic_events
Revises: v713_identity_enroll
Create Date: 2026-03-17
"""

from alembic import op
import sqlalchemy as sa


revision = "v714_semantic_events"
down_revision = "v713_identity_enroll"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_index(table_name: str, index_name: str) -> bool:
    return index_name in {idx["name"] for idx in _inspector().get_indexes(table_name)}


def _safe_create_index(index_name: str, table_name: str, columns: list[str], unique: bool = False) -> None:
    if _has_table(table_name) and not _has_index(table_name, index_name):
        op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    if not _has_table("patient_enrollment_events"):
        op.create_table(
            "patient_enrollment_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("event_type", sa.String(length=40), nullable=False),
            sa.Column("old_status", sa.String(length=20), nullable=True),
            sa.Column("new_status", sa.String(length=20), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
            sa.Column("happened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    if not _has_table("doctor_patient_assignment_events"):
        op.create_table(
            "doctor_patient_assignment_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("doctor_patient.id", ondelete="CASCADE"), nullable=False),
            sa.Column("doctor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("event_type", sa.String(length=40), nullable=False),
            sa.Column("old_status", sa.String(length=20), nullable=True),
            sa.Column("new_status", sa.String(length=20), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
            sa.Column("happened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    if not _has_table("doctor_reviews"):
        op.create_table(
            "doctor_reviews",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("doctor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="SET NULL"), nullable=True),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="SET NULL"), nullable=True),
            sa.Column("rating", sa.Integer(), nullable=False),
            sa.Column("review_text", sa.Text(), nullable=True),
            sa.Column("feedback_summary", sa.String(length=300), nullable=True),
            sa.Column("is_anonymized", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("source", sa.String(length=30), nullable=False, server_default="in_app"),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("rating >= 1 AND rating <= 5", name="ck_doctor_reviews_rating_1_5"),
        )

    _safe_create_index("ix_patient_enrollment_events_patient_id", "patient_enrollment_events", ["patient_id"])
    _safe_create_index("ix_patient_enrollment_events_clinic_id", "patient_enrollment_events", ["clinic_id"])
    _safe_create_index("ix_patient_enrollment_events_actor_user_id", "patient_enrollment_events", ["actor_user_id"])
    _safe_create_index("ix_patient_enrollment_events_event_type", "patient_enrollment_events", ["event_type"])

    _safe_create_index("ix_doctor_patient_assignment_events_assignment_id", "doctor_patient_assignment_events", ["assignment_id"])
    _safe_create_index("ix_doctor_patient_assignment_events_doctor_id", "doctor_patient_assignment_events", ["doctor_id"])
    _safe_create_index("ix_doctor_patient_assignment_events_patient_id", "doctor_patient_assignment_events", ["patient_id"])
    _safe_create_index("ix_doctor_patient_assignment_events_clinic_id", "doctor_patient_assignment_events", ["clinic_id"])
    _safe_create_index("ix_doctor_patient_assignment_events_actor_user_id", "doctor_patient_assignment_events", ["actor_user_id"])
    _safe_create_index("ix_doctor_patient_assignment_events_event_type", "doctor_patient_assignment_events", ["event_type"])

    _safe_create_index("ix_doctor_reviews_doctor_user_id", "doctor_reviews", ["doctor_user_id"])
    _safe_create_index("ix_doctor_reviews_patient_id", "doctor_reviews", ["patient_id"])
    _safe_create_index("ix_doctor_reviews_clinic_id", "doctor_reviews", ["clinic_id"])


def downgrade() -> None:
    for table_name, index_name in (
        ("doctor_reviews", "ix_doctor_reviews_clinic_id"),
        ("doctor_reviews", "ix_doctor_reviews_patient_id"),
        ("doctor_reviews", "ix_doctor_reviews_doctor_user_id"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_event_type"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_actor_user_id"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_clinic_id"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_patient_id"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_doctor_id"),
        ("doctor_patient_assignment_events", "ix_doctor_patient_assignment_events_assignment_id"),
        ("patient_enrollment_events", "ix_patient_enrollment_events_event_type"),
        ("patient_enrollment_events", "ix_patient_enrollment_events_actor_user_id"),
        ("patient_enrollment_events", "ix_patient_enrollment_events_clinic_id"),
        ("patient_enrollment_events", "ix_patient_enrollment_events_patient_id"),
    ):
        if _has_table(table_name) and _has_index(table_name, index_name):
            op.drop_index(index_name, table_name=table_name)

    if _has_table("doctor_reviews"):
        op.drop_table("doctor_reviews")
    if _has_table("doctor_patient_assignment_events"):
        op.drop_table("doctor_patient_assignment_events")
    if _has_table("patient_enrollment_events"):
        op.drop_table("patient_enrollment_events")

