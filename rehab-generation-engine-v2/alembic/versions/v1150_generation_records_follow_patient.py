"""v1150: generation records follow their job and patient; the ledger can be erased (DB-1, E4-3).

Before this revision the generation's full prompts and responses
(`plan_generation_calls.request_json/response_json`) and its event trail named a
job only by a bare string. Retention deleted job rows and left both behind
(plan_job_retention), erasure never reached them, and
`plan_generation_jobs.patient_id ... ON DELETE SET NULL` (v943) turned a deleted
patient's encrypted job rows into ownerless orphans.

1. `plan_generation_jobs.patient_id` -> patients ON DELETE CASCADE.
2. `plan_generation_events.job_id` -> plan_generation_jobs ON DELETE CASCADE.
3. `plan_generation_calls.generation_job_id`, a stored generated column equal to
   `job_id` except for evaluation runs (`eval:<run_id>`, which by design have no
   job row, call_ledger.begin_evaluation), -> plan_generation_jobs ON DELETE
   CASCADE. A call for a job that does not exist can no longer be stored.
4. The settlement authority lets a settled event go together with its job
   (alembic/frozen/settlement_authority_20261005.py), so the cascade cannot be blocked by it.
5. `evidence_ledger.erased_at` and the erasure-aware immutability trigger
   (app/db/ledger_erasure.py): pseudonymise in place, never delete.

The two job references are checked at COMMIT (DEFERRABLE INITIALLY DEFERRED):
a job and its first event are written in one transaction and the ORM does not
order those INSERTs (the models declare these references as plain columns, the
models' convention), so only the committed state is constrained.

Rows that already reference no job are records of jobs retention deleted; they
are removed before the constraints are validated.

Revision ID: v1150_generation_records_follow_patient
Revises: v1149_settlement_authority
"""

import sqlalchemy as sa
from sqlalchemy import text

from alembic import op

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


revision = "v1150_generation_records_follow_patient"
down_revision = "v1149_settlement_authority"
branch_labels = None
depends_on = None

EVAL_PREFIX = "eval:"
GENERATED = f"CASE WHEN substr(job_id, 1, {len(EVAL_PREFIX)}) = '{EVAL_PREFIX}' THEN NULL ELSE job_id END"


def upgrade() -> None:
    _frozen_module = _frozen("ledger_erasure_20261005")
    install_ledger_erasure = _frozen_module.install_ledger_erasure
    _frozen_module = _frozen("settlement_authority_20261005")
    install_generation_settlement_authority = _frozen_module.install_generation_settlement_authority

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # ACCESS EXCLUSIVE on hot tables: fail fast instead of stalling readers (as v1132).
    bind.execute(text("SET LOCAL lock_timeout = '5s'"))

    install_generation_settlement_authority(bind)

    bind.execute(
        text(
            "DELETE FROM plan_generation_events e WHERE NOT EXISTS "
            "(SELECT 1 FROM plan_generation_jobs j WHERE j.id = e.job_id)"
        )
    )
    bind.execute(
        text(
            f"DELETE FROM plan_generation_calls c WHERE substr(c.job_id, 1, {len(EVAL_PREFIX)}) <> "
            f"'{EVAL_PREFIX}' AND NOT EXISTS (SELECT 1 FROM plan_generation_jobs j WHERE j.id = c.job_id)"
        )
    )

    op.drop_constraint("plan_generation_jobs_patient_id_fkey", "plan_generation_jobs", type_="foreignkey")
    op.create_foreign_key(
        "plan_generation_jobs_patient_id_fkey",
        "plan_generation_jobs",
        "patients",
        ["patient_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "plan_generation_events_job_id_fkey",
        "plan_generation_events",
        "plan_generation_jobs",
        ["job_id"],
        ["id"],
        ondelete="CASCADE",
        deferrable=True,
        initially="DEFERRED",
    )
    op.add_column(
        "plan_generation_calls",
        sa.Column("generation_job_id", sa.String(36), sa.Computed(GENERATED, persisted=True), nullable=True),
    )
    op.create_index("ix_plan_calls_generation_job_id", "plan_generation_calls", ["generation_job_id"])
    op.create_foreign_key(
        "plan_generation_calls_generation_job_id_fkey",
        "plan_generation_calls",
        "plan_generation_jobs",
        ["generation_job_id"],
        ["id"],
        ondelete="CASCADE",
        deferrable=True,
        initially="DEFERRED",
    )

    op.add_column("evidence_ledger", sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True))
    install_ledger_erasure(bind)


def downgrade() -> None:
    _frozen_module = _frozen("ledger_erasure_20261005")
    remove_ledger_erasure = _frozen_module.remove_ledger_erasure
    _frozen_module = _frozen("settlement_authority_20261005")
    SQL_V1149 = _frozen_module.SQL_V1149
    install_generation_settlement_authority = _frozen_module.install_generation_settlement_authority

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    remove_ledger_erasure(bind)
    # Erased rows stay erased; only the marker column goes (no row trigger fires).
    op.drop_column("evidence_ledger", "erased_at")
    op.drop_constraint(
        "plan_generation_calls_generation_job_id_fkey", "plan_generation_calls", type_="foreignkey"
    )
    op.drop_index("ix_plan_calls_generation_job_id", table_name="plan_generation_calls")
    op.drop_column("plan_generation_calls", "generation_job_id")
    op.drop_constraint("plan_generation_events_job_id_fkey", "plan_generation_events", type_="foreignkey")
    op.drop_constraint("plan_generation_jobs_patient_id_fkey", "plan_generation_jobs", type_="foreignkey")
    op.create_foreign_key(
        "plan_generation_jobs_patient_id_fkey",
        "plan_generation_jobs",
        "patients",
        ["patient_id"],
        ["id"],
        ondelete="SET NULL",
    )
    install_generation_settlement_authority(bind, SQL_V1149)
