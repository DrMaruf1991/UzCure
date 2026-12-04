"""v947: tenancy denormalization batch 3 of 3 — last patient-scoped tables.

Closes the tenancy denorm work. After v947, every patient-scoped table has
its own clinic_id column. App code must transition queries to direct
clinic_id filtering. NOT NULL is applied in a future migration once all
read paths are confirmed migrated (out of scope here).

Tables in batch 3:
  progress_snapshots, rehab_progress, rehab_phases, plan_exercises,
  plan_delivery_confirmation, mdt_teams, ai_consents, alerts,
  doctor_actions, daily_logs (already had clinic_id — no-op),
  pilot_study_participants, task_schedules, teleconsult_sessions,
  universal_assessments, adverse_event_feedback, adverse_events,
  active_plan_mutex

Revision ID: v947_tenancy_denorm_batch3
Revises: v946_tenancy_denorm_batch2
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v947_tenancy_denorm_batch3"
down_revision = "v946_tenancy_denorm_batch2"
branch_labels = None
depends_on = None


_BATCH_TABLES = (
    "progress_snapshots",
    "rehab_progress",
    "rehab_phases",
    "plan_exercises",
    "plan_delivery_confirmation",
    "ai_consents",
    "alerts",
    "doctor_actions",
    "pilot_study_participants",
    "task_schedules",
    "teleconsult_sessions",
    "universal_assessments",
    "adverse_event_feedback",
    "adverse_events",
    "active_plan_mutex",
    "patient_badges",
    "patient_points",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for tbl in _BATCH_TABLES:
        if tbl not in existing_tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(tbl)}
        if "clinic_id" in cols:
            continue
        op.add_column(tbl, sa.Column("clinic_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            f"{tbl}_clinic_id_fkey",
            tbl,
            "clinics",
            ["clinic_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(f"ix_{tbl}_clinic_id", tbl, ["clinic_id"])
        if "patient_id" in cols:
            op.execute(
                sa.text(
                    f"""
                    UPDATE {tbl} t
                       SET clinic_id = p.clinic_id
                      FROM patients p
                     WHERE t.patient_id = p.id
                       AND t.clinic_id IS NULL
                    """
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for tbl in reversed(_BATCH_TABLES):
        if tbl not in existing_tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(tbl)}
        if "clinic_id" not in cols:
            continue
        op.drop_index(f"ix_{tbl}_clinic_id", table_name=tbl)
        op.drop_constraint(f"{tbl}_clinic_id_fkey", tbl, type_="foreignkey")
        op.drop_column(tbl, "clinic_id")
