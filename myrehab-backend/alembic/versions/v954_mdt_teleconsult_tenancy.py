"""v954: tenancy denorm on restored MDT + teleconsult tables.

After v953 recreated mdt_* and teleconsult_* tables, they need clinic_id
denorm to match the rest of the schema (per v945–v947 batch policy).

`mdt_teams` and `teleconsult_sessions` are the parents that hold patient_id
or doctor_id, so they get clinic_id directly. Children inherit via the
parent FK and a future read-path enforces tenancy through the parent.

Revision ID: v954_mdt_teleconsult_tenancy
Revises: v953_restore_mdt_teleconsult
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v954_mdt_teleconsult_tenancy"
down_revision = "v953_restore_mdt_teleconsult"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # mdt_teams has patient_id → backfill from patients.clinic_id.
    op.add_column("mdt_teams", sa.Column("clinic_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "mdt_teams_clinic_id_fkey",
        "mdt_teams",
        "clinics",
        ["clinic_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_mdt_teams_clinic_id", "mdt_teams", ["clinic_id"])
    op.execute(
        sa.text(
            """
            UPDATE mdt_teams t
               SET clinic_id = p.clinic_id
              FROM patients p
             WHERE t.patient_id = p.id
               AND t.clinic_id IS NULL
            """
        )
    )

    # teleconsult_sessions has patient_id → backfill via patients.
    op.add_column(
        "teleconsult_sessions", sa.Column("clinic_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "teleconsult_sessions_clinic_id_fkey",
        "teleconsult_sessions",
        "clinics",
        ["clinic_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_teleconsult_sessions_clinic_id",
        "teleconsult_sessions",
        ["clinic_id"],
    )
    op.execute(
        sa.text(
            """
            UPDATE teleconsult_sessions t
               SET clinic_id = p.clinic_id
              FROM patients p
             WHERE t.patient_id = p.id
               AND t.clinic_id IS NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_teleconsult_sessions_clinic_id", table_name="teleconsult_sessions"
    )
    op.drop_constraint(
        "teleconsult_sessions_clinic_id_fkey",
        "teleconsult_sessions",
        type_="foreignkey",
    )
    op.drop_column("teleconsult_sessions", "clinic_id")

    op.drop_index("ix_mdt_teams_clinic_id", table_name="mdt_teams")
    op.drop_constraint("mdt_teams_clinic_id_fkey", "mdt_teams", type_="foreignkey")
    op.drop_column("mdt_teams", "clinic_id")
