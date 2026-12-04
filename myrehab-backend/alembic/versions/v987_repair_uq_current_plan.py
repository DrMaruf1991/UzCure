"""v987_repair_uq_current_plan — repair the single-current-plan unique index.

v970 created `uq_rehab_plans_one_current_per_patient_clinic` via
`CREATE UNIQUE INDEX CONCURRENTLY` and documented a REQUIRED prerequisite:
run `app.scripts.cleanup_duplicate_current_plans --apply` first. The deploy
entrypoint (`start.sh`) never ran it, so on prod the index build hit a live
duplicate (`patient_id=2, clinic_id=1`) and failed. A concurrent index build
that fails leaves an INVALID index behind; the deploy retry then matched it by
name via `IF NOT EXISTS`, skipped creation, and alembic marked v970 done — so
the invariant was silently NOT enforced and the duplicate stayed live.

This migration drops whatever index exists under that name (valid or invalid)
and recreates a clean valid one. `start.sh` now runs the dedupe script BEFORE
`alembic upgrade`, so by the time this runs the partition duplicates are gone
and the unique build succeeds. CONCURRENTLY requires running outside a
transaction -> `autocommit_block`.

Idempotent: on environments where v970 already produced a valid index, the
drop+recreate is a no-op flip with no data change.
"""
from alembic import op


revision = "v987_repair_uq_current_plan"
down_revision = "v986_retraction_watch_table"
branch_labels = None
depends_on = None


INDEX_NAME = "uq_rehab_plans_one_current_per_patient_clinic"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        op.execute(
            f"""
            CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME}
            ON rehab_plans (patient_id, clinic_id)
            WHERE is_current_version = TRUE
            """
        )


def downgrade() -> None:
    # Leave the index in place — v970 owns its lifecycle. This migration only
    # repairs an invalid build; there is nothing to reverse.
    pass
