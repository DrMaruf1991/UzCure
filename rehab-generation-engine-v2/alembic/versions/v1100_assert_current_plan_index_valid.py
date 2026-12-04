"""v1100_assert_current_plan_index_valid — a concurrent index build that failed
must fail the migration, not be inherited as an invalid index.

v970 created `uq_rehab_plans_one_current_per_patient_clinic` with
`CREATE UNIQUE INDEX CONCURRENTLY`. That build hit a live duplicate on
production, which leaves an INVALID index behind; the deploy retry matched it
by name through `IF NOT EXISTS`, skipped creation, and alembic marked the
revision done. The invariant — one current plan per patient per clinic — was
therefore not enforced at all, and nothing in the system said so. v987 was
written to repair exactly that, and repeated the same unguarded pattern.

This migration closes the pattern rather than the instance:
  * drop any INVALID index of that name (a valid one is left untouched),
  * create it if it is missing,
  * then ASSERT `pg_index.indisvalid`. A failed build now fails the migration
    loudly, so a deploy cannot continue with the invariant unenforced.

The runtime half is `app/db/critical_invariants.py`, which the probed /health
reports on every request, so an index that stops enforcing after this point is
visible without waiting for the next deploy.
"""
from alembic import op

revision = "v1100_assert_current_plan_index_valid"
down_revision = "v1099_plan_generation_calls"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_rehab_plans_one_current_per_patient_clinic"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        # Drop ONLY an invalid build; a healthy index is not disturbed.
        #
        # DD-9 (Codex PG16 probe): this used to EXECUTE the DROP ... CONCURRENTLY
        # inside a DO block. A DO block is a function body, and PostgreSQL refuses
        # CONCURRENTLY there ("cannot be executed from a function"), so the one
        # case this branch exists for -- an INVALID index left by a failed build
        # -- failed the migration instead of repairing it. The validity is read
        # here and the DROP is a top-level statement in the autocommit block.
        invalid = bind.exec_driver_sql(
            "SELECT NOT i.indisvalid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
            f"WHERE c.relname = '{INDEX_NAME}'"
        ).scalar()
        if invalid:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        op.execute(
            f"""
            CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME}
            ON rehab_plans (patient_id, clinic_id)
            WHERE is_current_version = TRUE
            """
        )
        # THE ASSERTION IS THE POINT OF THIS MIGRATION.
        op.execute(
            f"""
            DO $$
            DECLARE v boolean; r boolean;
            BEGIN
                SELECT i.indisvalid, i.indisready INTO v, r
                FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
                WHERE c.relname = '{INDEX_NAME}';
                IF v IS NULL THEN
                    RAISE EXCEPTION
                        'index {INDEX_NAME} is missing after creation: the single-current-plan invariant is not enforced';
                END IF;
                IF v = false OR r = false THEN
                    RAISE EXCEPTION
                        'index {INDEX_NAME} exists but is INVALID: duplicate current plans exist. Run app.scripts.cleanup_duplicate_current_plans --apply, then re-run this migration';
                END IF;
            END $$;
            """
        )


def downgrade() -> None:
    # Nothing to reverse: this migration only proves an existing invariant.
    pass
