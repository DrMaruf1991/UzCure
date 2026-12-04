"""v805: align DB schema with identity/enrollment semantics from current models.

Revision ID: v805_semantic_model_alignment
Revises: v804_phone_only_pending_reg
Create Date: 2026-03-21
"""

from alembic import op
import sqlalchemy as sa


revision = "v805_semantic_model_alignment"
down_revision = "v804_phone_only_pending_reg"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return column_name in {c["name"] for c in _inspector().get_columns(table_name)}


def _has_index(table_name: str, index_name: str) -> bool:
    if not _has_table(table_name):
        return False
    return index_name in {idx["name"] for idx in _inspector().get_indexes(table_name)}


def _safe_add_column(table_name: str, column: sa.Column) -> None:
    if _has_table(table_name) and not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def _safe_create_index(index_name: str, table_name: str, columns: list[str], unique: bool = False) -> None:
    if _has_table(table_name) and not _has_index(table_name, index_name):
        op.create_index(index_name, table_name, columns, unique=unique)


def _ensure_default_clinic() -> None:
    if not _has_table("clinics"):
        return
    op.execute(
        sa.text(
            """
            INSERT INTO clinics (id, name, slug, country, plan_tier)
            VALUES (1, 'Default Clinic', 'default', 'UZ', 'standard')
            ON CONFLICT (id) DO NOTHING
            """
        )
    )


def _align_doctor_columns() -> None:
    # Global doctor profile fields (from semantic branch) + strict defaults.
    _safe_add_column("doctors", sa.Column("public_slug", sa.String(length=120), nullable=True))
    _safe_add_column("doctors", sa.Column("bio", sa.Text(), nullable=True))
    _safe_add_column("doctors", sa.Column("experience_years", sa.Integer(), nullable=True))
    _safe_add_column("doctors", sa.Column("portfolio_summary", sa.Text(), nullable=True))
    _safe_add_column("doctors", sa.Column("review_count", sa.Integer(), nullable=True, server_default="0"))
    _safe_add_column("doctors", sa.Column("rating_avg", sa.Float(), nullable=True))
    _safe_add_column("doctors", sa.Column("last_clinical_activity_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctors", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctors", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("doctors", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))

    if _has_column("doctors", "review_count"):
        op.execute(sa.text("UPDATE doctors SET review_count = 0 WHERE review_count IS NULL"))
        with op.batch_alter_table("doctors") as batch_op:
            batch_op.alter_column("review_count", existing_type=sa.Integer(), nullable=False, server_default="0")

    if _has_column("doctors", "created_at"):
        op.execute(sa.text("UPDATE doctors SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
        with op.batch_alter_table("doctors") as batch_op:
            batch_op.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)

    if _has_column("doctors", "updated_at"):
        op.execute(sa.text("UPDATE doctors SET updated_at = CURRENT_TIMESTAMP WHERE updated_at IS NULL"))
        with op.batch_alter_table("doctors") as batch_op:
            batch_op.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)

    if _has_column("doctors", "public_slug"):
        op.execute(sa.text("UPDATE doctors SET public_slug = 'doctor-' || CAST(user_id AS TEXT) WHERE public_slug IS NULL"))
        _safe_create_index("ix_doctors_public_slug", "doctors", ["public_slug"], unique=True)


def _align_patient_enrollment_columns() -> None:
    _safe_add_column("patients", sa.Column("enrollment_status", sa.String(length=20), nullable=True, server_default="active"))
    _safe_add_column("patients", sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("patients", sa.Column("discharged_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("patients", sa.Column("external_patient_code", sa.String(length=100), nullable=True))

    if _has_column("patients", "enrollment_status"):
        op.execute(sa.text("UPDATE patients SET enrollment_status = 'active' WHERE enrollment_status IS NULL"))
        with op.batch_alter_table("patients") as batch_op:
            batch_op.alter_column("enrollment_status", existing_type=sa.String(length=20), nullable=False, server_default="active")
        _safe_create_index("ix_patients_enrollment_status", "patients", ["enrollment_status"])

    if _has_column("patients", "enrolled_at"):
        op.execute(sa.text("UPDATE patients SET enrolled_at = CURRENT_TIMESTAMP WHERE enrolled_at IS NULL"))
        with op.batch_alter_table("patients") as batch_op:
            batch_op.alter_column("enrolled_at", existing_type=sa.DateTime(timezone=True), nullable=False)


def _align_assignment_columns() -> None:
    _safe_add_column("doctor_patient", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))
    _safe_add_column("doctor_patient", sa.Column("episode_started_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("episode_ended_at", sa.DateTime(timezone=True), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("ended_reason", sa.String(length=100), nullable=True))
    _safe_add_column("doctor_patient", sa.Column("assigned_by_user_id", sa.Integer(), nullable=True))

    if _has_column("doctor_patient", "assigned_at") and _has_column("doctor_patient", "created_at"):
        op.execute(sa.text("UPDATE doctor_patient SET assigned_at = created_at WHERE assigned_at IS NULL"))
        with op.batch_alter_table("doctor_patient") as batch_op:
            batch_op.alter_column("assigned_at", existing_type=sa.DateTime(timezone=True), nullable=False)


def _enforce_clinic_scope_non_null() -> None:
    _ensure_default_clinic()

    if _has_column("patients", "clinic_id"):
        op.execute(sa.text("UPDATE patients SET clinic_id = 1 WHERE clinic_id IS NULL"))
        with op.batch_alter_table("patients") as batch_op:
            batch_op.alter_column("clinic_id", existing_type=sa.Integer(), nullable=False)
        _safe_create_index("ix_patients_clinic_id", "patients", ["clinic_id"])

    if _has_column("doctor_patient", "clinic_id"):
        op.execute(sa.text("UPDATE doctor_patient SET clinic_id = 1 WHERE clinic_id IS NULL"))
        with op.batch_alter_table("doctor_patient") as batch_op:
            batch_op.alter_column("clinic_id", existing_type=sa.Integer(), nullable=False)
        _safe_create_index("ix_doctor_patient_clinic_id", "doctor_patient", ["clinic_id"])


def _ensure_clinic_routing_and_membership_tables() -> None:
    if not _has_table("clinic_domains"):
        op.create_table(
            "clinic_domains",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("domain", sa.String(length=255), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("domain", name="uq_clinic_domains_domain"),
        )

    if not _has_table("doctor_clinic_memberships"):
        op.create_table(
            "doctor_clinic_memberships",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("doctor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("title", sa.String(length=100), nullable=True),
            sa.Column("employment_type", sa.String(length=30), nullable=False, server_default="employee"),
            sa.Column("is_primary_membership", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("invited_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("doctor_user_id", "clinic_id", name="uq_doctor_clinic_membership"),
        )

    _safe_add_column("doctor_clinic_memberships", sa.Column("employment_type", sa.String(length=30), nullable=True, server_default="employee"))
    _safe_add_column("doctor_clinic_memberships", sa.Column("is_primary_membership", sa.Boolean(), nullable=True, server_default=sa.text("false")))
    _safe_add_column("doctor_clinic_memberships", sa.Column("invited_by_user_id", sa.Integer(), nullable=True))

    if _has_column("doctor_clinic_memberships", "employment_type"):
        op.execute(sa.text("UPDATE doctor_clinic_memberships SET employment_type = 'employee' WHERE employment_type IS NULL"))
        with op.batch_alter_table("doctor_clinic_memberships") as batch_op:
            batch_op.alter_column("employment_type", existing_type=sa.String(length=30), nullable=False, server_default="employee")
    if _has_column("doctor_clinic_memberships", "is_primary_membership"):
        op.execute(sa.text("UPDATE doctor_clinic_memberships SET is_primary_membership = false WHERE is_primary_membership IS NULL"))
        with op.batch_alter_table("doctor_clinic_memberships") as batch_op:
            batch_op.alter_column("is_primary_membership", existing_type=sa.Boolean(), nullable=False, server_default=sa.text("false"))

    _safe_create_index("ix_clinic_domains_clinic_id", "clinic_domains", ["clinic_id"])
    _safe_create_index("ix_clinic_domains_domain", "clinic_domains", ["domain"], unique=True)
    _safe_create_index("ix_doctor_clinic_memberships_doctor_user_id", "doctor_clinic_memberships", ["doctor_user_id"])
    _safe_create_index("ix_doctor_clinic_memberships_clinic_id", "doctor_clinic_memberships", ["clinic_id"])


def _ensure_semantic_event_and_review_tables() -> None:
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


def upgrade() -> None:
    _align_doctor_columns()
    _align_patient_enrollment_columns()
    _align_assignment_columns()
    _enforce_clinic_scope_non_null()
    _ensure_clinic_routing_and_membership_tables()
    _ensure_semantic_event_and_review_tables()


def downgrade() -> None:
    # Intentionally conservative: this revision consolidates missed semantic migrations.
    # Rolling back may delete production data created by semantic tables.
    pass
