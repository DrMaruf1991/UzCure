"""v946: tenancy denormalization batch 2 of 3.

Continues v945 for the next 15 patient-scoped tables. Same shape:
nullable clinic_id + FK + index + backfill via patients join.

Tables in batch 2:
  daily_tasks, daily_log_history, caregiver_alerts, caregiver_links,
  caregiver_observations, compliance_logs, dpi_assessments,
  evidence_ledger, medication_schedules, nurse_visits,
  outcome_assessments, plan_visibility_rules, plan_expiration,
  plan_lineage, point_transactions

Revision ID: v946_tenancy_denorm_batch2
Revises: v945_tenancy_denorm_batch1
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v946_tenancy_denorm_batch2"
down_revision = "v945_tenancy_denorm_batch1"
branch_labels = None
depends_on = None


_BATCH_TABLES = (
    "daily_tasks",
    "daily_log_history",
    "caregiver_alerts",
    "caregiver_links",
    "caregiver_observations",
    "compliance_logs",
    "dpi_assessments",
    "evidence_ledger",
    "medication_schedules",
    "nurse_visits",
    "outcome_assessments",
    "plan_visibility_rules",
    "plan_expiration",
    "plan_lineage",
    "point_transactions",
)


# Tables protected by immutability triggers — skip backfill (column add only).
# New rows must populate clinic_id at INSERT time.
_BACKFILL_BLOCKED = frozenset({"evidence_ledger"})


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
        if "patient_id" in cols and tbl not in _BACKFILL_BLOCKED:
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
