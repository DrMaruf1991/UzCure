"""v1132: row-level security on the five plan-generation tables (A-ISO-2).

plan_generation_jobs and llm_usage_logs carry clinic_id; evidence_ledger
carries patient_id; plan_generation_calls and plan_generation_events carry only
job_id and take their clinic from the job. Each gets the policy family every
other tenant table has, permissive or strict with the rls_strict flag like the
rest (app/db/rls.py). Background sessions are unaffected: an unset clinic
allows all under the permissive policy and gets the bypass under the strict
one (app/db/rls_session.py:189-201). Legacy usage rows first take their job's
clinic (BACKFILL_USAGE_CLINIC).

Revision ID: v1132_plan_generation_ledger_rls
Revises: v1130_patient_single_flight
"""

from alembic import op
from sqlalchemy import text

def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


_frozen_module = _frozen("rls_20261005")
_JOB_SCOPED_POLICY_SUFFIX = _frozen_module._JOB_SCOPED_POLICY_SUFFIX
_PATIENT_SCOPED_POLICY_SUFFIX = _frozen_module._PATIENT_SCOPED_POLICY_SUFFIX
_POLICY_SUFFIX = _frozen_module._POLICY_SUFFIX
_patient_scoped_policy_sql = _frozen_module._patient_scoped_policy_sql
_policy_sql = _frozen_module._policy_sql

revision = "v1132_plan_generation_ledger_rls"
down_revision = "v1130_patient_single_flight"
branch_labels = None
depends_on = None

CLINIC_TABLES = ("plan_generation_jobs", "llm_usage_logs")
PATIENT_TABLES = ("evidence_ledger",)
JOB_TABLES = ("plan_generation_calls", "plan_generation_events")

# Usage rows written before the model declared clinic_id carry NULL
# (app/models/llm_usage_log.py). The clinic policy hides a NULL-clinic row from
# every clinic, so a patient's erasure, and the worker's upsert of an earlier
# call, would no longer reach it. A row with a job takes the job's clinic first;
# one without stays platform spend. A correlated UPDATE, so SQLite runs it too.
BACKFILL_USAGE_CLINIC = (
    "UPDATE llm_usage_logs SET clinic_id = ("
    "SELECT plan_generation_jobs.clinic_id FROM plan_generation_jobs "
    "WHERE plan_generation_jobs.id = llm_usage_logs.job_id) "
    "WHERE llm_usage_logs.clinic_id IS NULL AND EXISTS ("
    "SELECT 1 FROM plan_generation_jobs WHERE plan_generation_jobs.id = llm_usage_logs.job_id)"
)


def _statements():
    for table in CLINIC_TABLES:
        yield from _policy_sql(table)
    for table in PATIENT_TABLES:
        yield from _patient_scoped_policy_sql(table)
    for table in JOB_TABLES:
        yield from _patient_scoped_policy_sql(
            table,
            fk_column="job_id",
            parent_table="plan_generation_jobs",
            suffix=_JOB_SCOPED_POLICY_SUFFIX,
        )


def upgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        # The ALTERs take ACCESS EXCLUSIVE on five hot tables. Queued behind one
        # long transaction, they would stall every reader queued behind them;
        # failing the migration after 5 s is the cheaper outcome. SET LOCAL lasts
        # until the transaction ends, and alembic/env.py runs every pending
        # revision in ONE transaction, so it also binds any later revision in the
        # same run.
        bind.execute(text("SET LOCAL lock_timeout = '5s'"))
    bind.execute(text(BACKFILL_USAGE_CLINIC))
    if not postgres:
        return
    # Every table exists at this head. A missing one is schema drift and must
    # fail visibly, as in v1112.
    for statement in _statements():
        bind.execute(text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for tables, suffix in (
        (CLINIC_TABLES, _POLICY_SUFFIX),
        (PATIENT_TABLES, _PATIENT_SCOPED_POLICY_SUFFIX),
        (JOB_TABLES, _JOB_SCOPED_POLICY_SUFFIX),
    ):
        for table in tables:
            bind.execute(text(f"DROP POLICY IF EXISTS {table}_{suffix} ON {table}"))
            bind.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            bind.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
