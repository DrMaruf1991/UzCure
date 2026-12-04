"""v1225: the generation strategy is identity on the job row (owner experiment, 2026-10-16).

`plan_generation_jobs.generation_strategy` names the contract a job runs under
(application/generation_strategy.py): `three_stage`, the production contract, or
`single_llm`, the experiment admitted only on staging for allow-listed synthetic
patients. NULL on every row written before this revision and read as
`three_stage`; never defaulted on write, so a historical row is never rewritten
into a strategy it did not run.

Upgrade adds the nullable column and an index for the experiment's reads.
Downgrade drops both only when no recorded strategy would be lost.

Revision ID: v1225_generation_strategy_identity
Revises: v1224_job_limit_stop_is_not_transient
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v1225_generation_strategy_identity"
down_revision = "v1224_job_limit_stop_is_not_transient"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plan_generation_jobs", sa.Column("generation_strategy", sa.String(length=32), nullable=True))
    op.create_index("ix_plan_generation_jobs_generation_strategy", "plan_generation_jobs", ["generation_strategy"])


def downgrade() -> None:
    # Downgrade-only safety correction: the applied upgrade and revision chain
    # are unchanged. A recorded strategy cannot be recreated by the upgrade.
    _history().refuse_if_present(
        op.get_bind(), "plan_generation_jobs", "generation_strategy IS NOT NULL",
        "Generation strategy history must be preserved; downgrade refused",
    )
    op.drop_index("ix_plan_generation_jobs_generation_strategy", table_name="plan_generation_jobs")
    op.drop_column("plan_generation_jobs", "generation_strategy")


def _history():
    """Use the existing frozen migration history-preservation authority."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
