"""v1181: two plain projections of the job result that readers need without the plan (HX L-36, F-08).

* `escalation_level`: the doctor's job queue (`GET /plans/jobs`, up to 100 rows a
  page) shows each job's verdict and escalation level. `verdict` is a plain column;
  the level lived only inside the encrypted `result_json`, so the queue decrypted the
  whole result of every row on the page to read one word (`routine` / `escalated`).
* `media_registry_ids`: an unchanged poll of a finished plan must check the current
  media authority of the registry videos the plan binds. Naming them needed the
  plan, so every such poll decrypted the whole plan before it could answer 304.

Neither is clinical content (a level word; registry keys). Every result writer now
stamps both beside the result. Rows written before keep NULL and are read through
the result as before (bounded and shrinking: every new result is stamped).
Downgrade drops both; nothing is lost (each value is a copy).

Revision ID: v1181_plan_job_escalation_level
Revises: v1180_registry_semantic_retrieval
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision = "v1181_plan_job_escalation_level"
down_revision = "v1180_registry_semantic_retrieval"
branch_labels = None
depends_on = None

TABLE = "plan_generation_jobs"
COLUMNS = {
    "escalation_level": sa.String(length=16),
    "media_registry_ids": sa.JSON(),
}


def _present(bind) -> set[str]:
    return {c["name"] for c in inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    present = _present(op.get_bind())
    for name, type_ in COLUMNS.items():
        if name not in present:
            op.add_column(TABLE, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    present = _present(op.get_bind())
    doomed = [name for name in COLUMNS if name in present]
    if doomed:
        with op.batch_alter_table(TABLE) as batch:
            for name in doomed:
                batch.drop_column(name)
