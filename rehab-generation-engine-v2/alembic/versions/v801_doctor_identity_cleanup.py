"""v801: Doctor identity cleanup — move verification fields from users to doctors

Revision ID: v801_doctor_identity_cleanup
Revises: v800_complete_audit_fixes
Create Date: 2026-03-17

Moves doctor verification, profile visibility fields from `users` to `doctors`:
  - doctors: ADD is_verified, is_public_profile, verified_by_user_id; DROP clinic_id
  - users:   DROP is_verified_doctor, is_public_doctor_profile, verified_at,
                  verified_by, onboarding_completed, clinic_name
"""
from alembic import op
import sqlalchemy as sa

revision = "v801_doctor_identity_cleanup"
down_revision = "v800_complete_audit_fixes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── doctors: add new columns ──────────────────────────────────────────────
    with op.batch_alter_table("doctors", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("is_verified", sa.Boolean(), nullable=False, server_default="false")
        )
        batch_op.add_column(
            sa.Column("is_public_profile", sa.Boolean(), nullable=False, server_default="true")
        )
        batch_op.add_column(
            sa.Column(
                "verified_by_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id"),
                nullable=True,
            )
        )

    # Drop legacy clinic_id column from doctors (if exists)
    conn = op.get_bind()
    cols = [c["name"] for c in sa.inspect(conn).get_columns("doctors")]
    if "clinic_id" in cols:
        with op.batch_alter_table("doctors", schema=None) as batch_op:
            batch_op.drop_constraint("doctors_clinic_id_fkey", type_="foreignkey")
            batch_op.drop_column("clinic_id")

    # ── users: drop deprecated doctor-specific columns ────────────────────────
    user_cols = [c["name"] for c in sa.inspect(conn).get_columns("users")]
    deprecated_user_cols = [
        "is_verified_doctor",
        "is_public_doctor_profile",
        "verified_at",
        "verified_by",
        "onboarding_completed",
        "clinic_name",
    ]
    existing_deprecated = [c for c in deprecated_user_cols if c in user_cols]
    if existing_deprecated:
        with op.batch_alter_table("users", schema=None) as batch_op:
            for col in existing_deprecated:
                batch_op.drop_column(col)


def downgrade() -> None:
    # Restore columns on users
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("is_verified_doctor", sa.Boolean(), server_default="false"))
        batch_op.add_column(sa.Column("is_public_doctor_profile", sa.Boolean(), server_default="true"))
        batch_op.add_column(sa.Column("verified_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("verified_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("onboarding_completed", sa.Boolean(), server_default="false"))
        batch_op.add_column(sa.Column("clinic_name", sa.String(200), nullable=True))

    # Remove new columns from doctors
    with op.batch_alter_table("doctors", schema=None) as batch_op:
        batch_op.drop_column("verified_by_user_id")
        batch_op.drop_column("is_public_profile")
        batch_op.drop_column("is_verified")

