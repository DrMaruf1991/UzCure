"""v712: tenant domains + doctor clinic memberships + persistent doctor profile flags.

Revision ID: v712_clinic_domain
Revises: v711_add_video_status
Create Date: 2026-03-16
"""

from alembic import op
import sqlalchemy as sa


revision = "v712_clinic_domain"
down_revision = "v711_add_video_status"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(table_name: str) -> bool:
    return table_name in _inspector().get_table_names()


def _has_column(table_name: str, column_name: str) -> bool:
    cols = [c["name"] for c in _inspector().get_columns(table_name)]
    return column_name in cols


def _safe_add_column(table_name: str, column: sa.Column) -> None:
    if _has_table(table_name) and not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def _safe_create_index(index_name: str, table_name: str, columns: list[str], unique: bool = False) -> None:
    existing = {idx["name"] for idx in _inspector().get_indexes(table_name)}
    if index_name not in existing:
        op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    # User clinic context + persistent doctor profile visibility.
    _safe_add_column("users", sa.Column("clinic_id", sa.Integer(), nullable=True))
    _safe_add_column("users", sa.Column("active_clinic_id", sa.Integer(), nullable=True))
    _safe_add_column(
        "users",
        sa.Column("is_public_doctor_profile", sa.Boolean(), nullable=True, server_default=sa.text("true")),
    )

    for col in ("clinic_id", "active_clinic_id"):
        _safe_create_index(f"ix_users_{col}", "users", [col])

    # Backfill for safe rollout.
    op.execute("UPDATE users SET clinic_id = 1 WHERE clinic_id IS NULL")
    op.execute("UPDATE users SET active_clinic_id = clinic_id WHERE active_clinic_id IS NULL")
    op.execute("UPDATE users SET is_public_doctor_profile = true WHERE is_public_doctor_profile IS NULL")

    # Add clinic_id to core tenancy tables if missing.
    for table in ("patients", "rehab_plans", "doctors", "doctor_patient", "invite_tokens"):
        _safe_add_column(table, sa.Column("clinic_id", sa.Integer(), nullable=True))
        if _has_column(table, "clinic_id"):
            _safe_create_index(f"ix_{table}_clinic_id", table, ["clinic_id"])

    # Domain routing table.
    if not _has_table("clinic_domains"):
        op.create_table(
            "clinic_domains",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("domain", sa.String(length=255), nullable=False),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("domain", name="uq_clinic_domains_domain"),
        )

    # Doctor-clinic membership table for cross-clinic mobility.
    if not _has_table("doctor_clinic_memberships"):
        op.create_table(
            "doctor_clinic_memberships",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("doctor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("title", sa.String(length=100), nullable=True),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("doctor_user_id", "clinic_id", name="uq_doctor_clinic_membership"),
        )

    _safe_create_index("ix_clinic_domains_clinic_id", "clinic_domains", ["clinic_id"])
    _safe_create_index("ix_clinic_domains_domain", "clinic_domains", ["domain"], unique=True)
    _safe_create_index("ix_doctor_clinic_memberships_doctor_user_id", "doctor_clinic_memberships", ["doctor_user_id"])
    _safe_create_index("ix_doctor_clinic_memberships_clinic_id", "doctor_clinic_memberships", ["clinic_id"])

    # Seed membership from existing doctors table when possible.
    if _has_table("doctors") and _has_column("doctors", "user_id") and _has_column("doctors", "clinic_id"):
        op.execute(
            """
            INSERT INTO doctor_clinic_memberships (doctor_user_id, clinic_id, status)
            SELECT d.user_id, COALESCE(d.clinic_id, 1), 'active'
            FROM doctors d
            ON CONFLICT (doctor_user_id, clinic_id) DO NOTHING
            """
        )


def downgrade() -> None:
    if _has_table("doctor_clinic_memberships"):
        op.drop_table("doctor_clinic_memberships")
    if _has_table("clinic_domains"):
        op.drop_table("clinic_domains")

    # Keep rollout reversible for new columns only.
    for table, col in (
        ("invite_tokens", "clinic_id"),
        ("doctor_patient", "clinic_id"),
        ("doctors", "clinic_id"),
        ("rehab_plans", "clinic_id"),
        ("patients", "clinic_id"),
    ):
        if _has_table(table) and _has_column(table, col):
            op.drop_column(table, col)

    for col in ("is_public_doctor_profile", "active_clinic_id", "clinic_id"):
        if _has_table("users") and _has_column("users", col):
            op.drop_column("users", col)

