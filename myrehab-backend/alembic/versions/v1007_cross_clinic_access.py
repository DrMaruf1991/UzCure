"""Cross-clinic access grants (audited read-across, referral model)

Adds the ``cross_clinic_access`` table: an attributable, revocable grant that
permits a VIEWING clinic to READ an ORIGIN clinic's Patient record for a shared
patient identity (same users.id).

Revision ID: v1007_cross_clinic_access
Revises: v1006_rls_stage3
"""

from alembic import op
import sqlalchemy as sa


revision = "v1007_cross_clinic_access"
down_revision = "v1006_rls_stage3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    insp = sa.inspect(bind)
    if "cross_clinic_access" in insp.get_table_names():
        return

    op.create_table(
        "cross_clinic_access",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_user_id", sa.Integer(), nullable=False),
        sa.Column("origin_clinic_id", sa.Integer(), nullable=False),
        sa.Column("origin_patient_id", sa.Integer(), nullable=False),
        sa.Column("viewing_clinic_id", sa.Integer(), nullable=False),
        sa.Column("viewing_patient_id", sa.Integer(), nullable=True),
        sa.Column("granted_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(["patient_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["origin_clinic_id"], ["clinics.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["origin_patient_id"], ["patients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["viewing_clinic_id"], ["clinics.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["viewing_patient_id"], ["patients.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["granted_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by_user_id"], ["users.id"], ondelete="SET NULL"),
    )

    op.create_index(
        "ix_cca_viewing_origin_patient",
        "cross_clinic_access",
        ["viewing_clinic_id", "origin_patient_id"],
    )
    op.create_index(
        "ix_cca_patient_user", "cross_clinic_access", ["patient_user_id"]
    )

    if dialect == "postgresql":
        op.create_index(
            "uq_cross_clinic_active_grant",
            "cross_clinic_access",
            ["patient_user_id", "origin_clinic_id", "viewing_clinic_id"],
            unique=True,
            postgresql_where=sa.text("revoked_at IS NULL"),
        )
    else:
        op.create_index(
            "uq_cross_clinic_active_grant",
            "cross_clinic_access",
            ["patient_user_id", "origin_clinic_id", "viewing_clinic_id"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "cross_clinic_access" not in insp.get_table_names():
        return
    op.drop_index("uq_cross_clinic_active_grant", table_name="cross_clinic_access")
    op.drop_index("ix_cca_patient_user", table_name="cross_clinic_access")
    op.drop_index("ix_cca_viewing_origin_patient", table_name="cross_clinic_access")
    op.drop_table("cross_clinic_access")