"""v1155: one row per generation checkpoint entry (DB-2, W6-f, OM-23/24, F-07, L-35, HX L-34).

The checkpoint was one encrypted document on plan_generation_jobs.candidate_checkpoint_json,
decrypted, merged and re-encrypted whole under the job's row lock at every stage, and decrypted whole
by every poll. Decision (ledger/decisions.md DB-2): per-stage rows; polls never decrypt stage payloads.
The job column keeps the identity header; each entry is a row with a plaintext structural key and
state and its own encrypted value. Additive: existing documents keep their entries in the column and
the application reads both.

Row-level security follows plan_generation_calls (job-scoped, its clinic from the job).

Downgrade drops the table only when it is empty: rows hold the entries of checkpoints written under
this revision, and dropping them would lose a running or failed job's record of paid dispatches. A
non-empty table makes the downgrade refuse; drain or finish those jobs first.

Revision ID: v1155_plan_generation_checkpoint_entries
Revises: v1154_plan_rows_without_safety_case_text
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


revision = "v1155_plan_generation_checkpoint_entries"
down_revision = "v1154_plan_rows_without_safety_case_text"
branch_labels = None
depends_on = None

TABLE = "plan_generation_checkpoint_entries"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column(
            "job_id",
            sa.String(36),
            sa.ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entry_key", sa.String(255), nullable=False),
        sa.Column("state", sa.String(40), nullable=True),
        # EncryptedJSON stores its ciphertext as LargeBinary.
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("job_id", "entry_key", name="uq_plan_checkpoint_entry_key"),
    )
    op.create_index("ix_plan_generation_checkpoint_entries_job_id", TABLE, ["job_id"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        _frozen_module = _frozen("rls_20261005")
        _JOB_SCOPED_POLICY_SUFFIX = _frozen_module._JOB_SCOPED_POLICY_SUFFIX
        _patient_scoped_policy_sql = _frozen_module._patient_scoped_policy_sql

        for statement in _patient_scoped_policy_sql(
            TABLE, fk_column="job_id", parent_table="plan_generation_jobs", suffix=_JOB_SCOPED_POLICY_SUFFIX
        ):
            bind.execute(text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    remaining = bind.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar()
    if remaining:
        raise RuntimeError(
            f"{TABLE} holds {remaining} checkpoint entries; downgrading would lose recorded paid "
            "dispatches. Finish or drain those generations first."
        )
    if bind.dialect.name == "postgresql":
        _frozen_module = _frozen("rls_20261005")
        _JOB_SCOPED_POLICY_SUFFIX = _frozen_module._JOB_SCOPED_POLICY_SUFFIX

        bind.execute(text(f"DROP POLICY IF EXISTS {TABLE}_{_JOB_SCOPED_POLICY_SUFFIX} ON {TABLE}"))
    op.drop_index("ix_plan_generation_checkpoint_entries_job_id", table_name=TABLE)
    op.drop_table(TABLE)
