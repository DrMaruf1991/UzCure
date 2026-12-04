"""v1217: a daily log carries its patient's clinic (RC-033).

Root. v106_multi_tenancy added `daily_logs.clinic_id` with server_default '1'
(and an FK to clinics) while the DailyLog model never wrote the column, so every
check-in day row was stamped clinic 1 whatever the patient's clinic, and in a
database without clinic 1 every check-in failed on daily_logs_clinic_id_fkey.

Fix, in the owner layer (the database):
1. Every existing row is mapped from its owning patient by a deterministic join
   (daily_logs.patient_id -> patients.id -> patients.clinic_id). A row whose
   patient or patient clinic cannot be found is NOT guessed: the migration fails
   with the count, and nothing is written.
2. The DEFAULT 1 is dropped, the column becomes NOT NULL, and its FK to clinics
   is created if missing.
3. PostgreSQL: a BEFORE INSERT/UPDATE trigger sets clinic_id from the patient on
   every write and refuses a row whose patient has no clinic, so no writer
   (ORM, raw SQL, a future path) can stamp another clinic.

Measured read-only on staging 2026-10-09: 0 daily_logs rows (0 to map, 0
conflicts). The same v106 DEFAULT 1 remains on ai_audit_logs,
baseline_assessments, invite_tokens, patients and rehab_plans (reported, not
changed here).
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "v1217_daily_log_clinic_follows_patient"
down_revision = "v1216_retire_non_exercise_registry_rows"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

FUNCTION = """
CREATE OR REPLACE FUNCTION daily_log_clinic_follows_patient() RETURNS TRIGGER AS $$
DECLARE patient_clinic INTEGER;
BEGIN
    SELECT clinic_id INTO patient_clinic FROM patients WHERE id = NEW.patient_id;
    IF patient_clinic IS NULL THEN
        RAISE EXCEPTION 'daily_logs: patient % has no clinic; clinic_id is never guessed', NEW.patient_id;
    END IF;
    NEW.clinic_id := patient_clinic;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
TRIGGER = """
DROP TRIGGER IF EXISTS trg_daily_log_clinic_follows_patient ON daily_logs;
CREATE TRIGGER trg_daily_log_clinic_follows_patient BEFORE INSERT OR UPDATE OF patient_id, clinic_id
ON daily_logs FOR EACH ROW EXECUTE FUNCTION daily_log_clinic_follows_patient();
"""

_PATIENT_CLINIC = "(SELECT p.clinic_id FROM patients p WHERE p.id = daily_logs.patient_id)"


def _suspend_rls(bind, name):
    # The migration owner is NOBYPASSRLS and patients is FORCE RLS: a
    # tenant-filtered read would see no patient and fail every row (or, worse,
    # map none). Restored below; rolled back with the migration on failure.
    if bind.dialect.name != "postgresql":
        return False
    enabled = bind.execute(
        sa.text("SELECT relrowsecurity FROM pg_class WHERE oid = CAST(:n AS regclass)"), {"n": name}
    ).scalar_one()
    if enabled:
        bind.exec_driver_sql(f"ALTER TABLE {name} DISABLE ROW LEVEL SECURITY")
    return enabled


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "clinic_id" not in {c["name"] for c in inspector.get_columns("daily_logs")}:
        raise RuntimeError("v1217 requires daily_logs.clinic_id (v106)")
    suspended = [t for t in ("patients", "daily_logs") if _suspend_rls(bind, t)]

    unmapped = bind.execute(
        sa.text(f"SELECT count(*) FROM daily_logs WHERE {_PATIENT_CLINIC} IS NULL")
    ).scalar_one()
    if unmapped:
        raise RuntimeError(
            f"v1217: {unmapped} daily_logs rows have no owning patient clinic; "
            "clinic_id is never guessed. Resolve these rows, then re-run."
        )
    changed = bind.execute(
        sa.text(f"UPDATE daily_logs SET clinic_id = {_PATIENT_CLINIC} WHERE clinic_id IS DISTINCT FROM {_PATIENT_CLINIC}")
        if bind.dialect.name == "postgresql"
        else sa.text(f"UPDATE daily_logs SET clinic_id = {_PATIENT_CLINIC} WHERE clinic_id IS NOT {_PATIENT_CLINIC}")
    ).rowcount
    logger.info("v1217: daily_logs clinic_id remapped from the owning patient on %s rows", changed)

    if bind.dialect.name == "postgresql":
        op.alter_column("daily_logs", "clinic_id", server_default=None, nullable=False)
        has_fk = any(
            fk.get("referred_table") == "clinics" and fk.get("constrained_columns") == ["clinic_id"]
            for fk in inspector.get_foreign_keys("daily_logs")
        )
        if not has_fk:
            op.create_foreign_key("daily_logs_clinic_id_fkey", "daily_logs", "clinics", ["clinic_id"], ["id"])
        op.execute(FUNCTION)
        op.execute(TRIGGER)
    # SQLite (tests only; refused in every real deployment) keeps the column as
    # created; the model's before_insert hook stamps the patient's clinic there.
    for table in suspended:
        bind.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_daily_log_clinic_follows_patient ON daily_logs")
        op.execute("DROP FUNCTION IF EXISTS daily_log_clinic_follows_patient()")
    # The DEFAULT 1 is not restored: it is the defect this revision removed.
    op.alter_column("daily_logs", "clinic_id", nullable=True, existing_type=sa.Integer())
