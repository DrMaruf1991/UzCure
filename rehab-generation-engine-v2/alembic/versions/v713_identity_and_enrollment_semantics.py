"""v713: align identity, doctor profile, patient enrollment, and rehab assignment semantics.

Revision ID: v713_identity_enroll
Revises: v712_clinic_domain
Create Date: 2026-03-16
"""

from alembic import op
import sqlalchemy as sa


revision = "v713_identity_enroll"
down_revision = "v712_clinic_domain"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def _has_index(table_name: str, index_name: str) -> bool:
    return index_name in {idx["name"] for idx in _inspector().get_indexes(table_name)}


def _safe_add_column(table_name: str, column: sa.Column) -> None:
    if _has_table(table_name) and not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def _safe_create_index(index_name: str, table_name: str, columns: list[str], unique: bool = False) -> None:
    if _has_table(table_name) and not _has_index(table_name, index_name):
        op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    # Global doctor profile fields.
    _safe_add_column("doctors", sa.Column("public_slug", sa.String(length=120), nullable=True))
    _safe_add_column("doctors", sa.Column("bio", sa.Text(), nullable=True))
    _safe_add_column("doctors", sa.Column("experience_years", sa.Integer(), nullable=True))
    _safe_add_column("doctors", sa.Column("portfolio_summary", sa.Text(), nullable=True))
    _safe_add_column("doctors", sa.Column("review_count", sa.Integer(), nullable=True, server_default="0"))
    _safe_add_column("doctors", sa.Column("rating_avg", sa.Float(), nullable=True))
    _safe_add_column("doctors", sa.Column("last_clinical_activity_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctors", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("doctors", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    op.execute("UPDATE doctors SET review_count = 0 WHERE review_count IS NULL")
    op.execute("UPDATE doctors SET public_slug = CONCAT('doctor-', user_id) WHERE public_slug IS NULL")
    _safe_create_index("ix_doctors_public_slug", "doctors", ["public_slug"], unique=True)

    # Clinic-scoped patient enrollment lifecycle.
    _safe_add_column("patients", sa.Column("enrollment_status", sa.String(length=20), nullable=True, server_default="active"))
    _safe_add_column("patients", sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("patients", sa.Column("discharged_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("patients", sa.Column("external_patient_code", sa.String(length=100), nullable=True))
    op.execute("UPDATE patients SET enrollment_status = 'active' WHERE enrollment_status IS NULL")
    _safe_create_index("ix_patients_enrollment_status", "patients", ["enrollment_status"])

    # Temporary rehab assignment lifecycle.
    _safe_add_column("doctor_patient", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("doctor_patient", sa.Column("episode_started_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("episode_ended_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("ended_reason", sa.String(length=100), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("assigned_by_user_id", sa.Integer(), nullable=True))
    op.execute("UPDATE doctor_patient SET assigned_at = created_at WHERE assigned_at IS NULL")

    # Doctor-clinic employment metadata.
    _safe_add_column("doctor_clinic_memberships", sa.Column("employment_type", sa.String(length=30), nullable=True, server_default="employee"))
    _safe_add_column("doctor_clinic_memberships", sa.Column("is_primary_membership", sa.Boolean(), nullable=True, server_default=sa.text("false")))
    _safe_add_column("doctor_clinic_memberships", sa.Column("invited_by_user_id", sa.Integer(), nullable=True))
    op.execute("UPDATE doctor_clinic_memberships SET employment_type = 'employee' WHERE employment_type IS NULL")
    op.execute("UPDATE doctor_clinic_memberships SET is_primary_membership = false WHERE is_primary_membership IS NULL")


def downgrade() -> None:
    for table_name, index_name in (("doctors", "ix_doctors_public_slug"), ("patients", "ix_patients_enrollment_status")):
        if _has_table(table_name) and _has_index(table_name, index_name):
            op.drop_index(index_name, table_name=table_name)

    for table_name, column_name in (
        ("doctor_clinic_memberships", "invited_by_user_id"),
        ("doctor_clinic_memberships", "is_primary_membership"),
        ("doctor_clinic_memberships", "employment_type"),
        ("doctor_patient", "assigned_by_user_id"),
        ("doctor_patient", "ended_reason"),
        ("doctor_patient", "episode_ended_at"),
        ("doctor_patient", "episode_started_at"),
        ("doctor_patient", "assigned_at"),
        ("patients", "external_patient_code"),
        ("patients", "discharged_at"),
        ("patients", "enrolled_at"),
        ("patients", "enrollment_status"),
        ("doctors", "updated_at"),
        ("doctors", "created_at"),
        ("doctors", "last_clinical_activity_at"),
        ("doctors", "rating_avg"),
        ("doctors", "review_count"),
        ("doctors", "portfolio_summary"),
        ("doctors", "experience_years"),
        ("doctors", "bio"),
        ("doctors", "public_slug"),
    ):
        if _has_table(table_name) and _has_column(table_name, column_name):
            op.drop_column(table_name, column_name)

