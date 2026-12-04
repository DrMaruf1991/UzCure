"""v970_rehab_plans_one_current_per_patient_clinic — enforce single current plan per partition.

Adds a partial unique index that guarantees at most one row carries
`is_current_version=true` per (patient_id, clinic_id) pair.

REQUIRED PREREQUISITE: run `python -m app.scripts.cleanup_duplicate_current_plans --apply`
BEFORE this migration. Otherwise CREATE UNIQUE INDEX fails on legacy data.

Index is created via `CREATE UNIQUE INDEX CONCURRENTLY` so the migration does
not block writes on busy production tables. CONCURRENTLY requires running
outside a transaction → wrapped in `op.get_context().autocommit_block()`.
"""
from alembic import op


revision = "v970_rehab_plans_one_current_per_patient_clinic"
down_revision = "v969_doctor_notif_tiers"
branch_labels = None
depends_on = None


INDEX_NAME = "uq_rehab_plans_one_current_per_patient_clinic"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME}
            ON rehab_plans (patient_id, clinic_id)
            WHERE is_current_version = TRUE
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
