"""v1224: a saved stop at the job's own bound is not a transient failure (silent-roots I5).

Root. generation_outcome._TRANSIENT_STOP_CAUSES listed GENERATION_DRAFT_JOB_LIMIT, whose
causes are the job's own bounds (deadline, physical-call cap, spend cap) that every other
classifier treats as final for the job (generation_episode._CODE_TO_CLASS validation,
failure_policy._DRAFT_CODES, ai_service_wait never waits them out). Rows settled by that
code kept failure_class 'transient' with retryable false (staging 706f, 61b8 on 4a69ef3).
The writer is corrected in engine 4a69ef3; this corrects the rows it wrote before.

Upgrade (idempotent, scoped): status 'succeeded', outcome 'stopped_technical', error_code
'GENERATION_DRAFT_JOB_LIMIT', failure_class 'transient' -> 'validation'. Nothing is decrypted
and no other column or row changes. Downgrade is the exact inverse for those rows, which is
what the code before 4a69ef3 wrote for them.

Revision ID: v1224_job_limit_stop_is_not_transient
Revises: v1223_doctor_catalogue_preview
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "v1224_job_limit_stop_is_not_transient"
down_revision = "v1223_doctor_catalogue_preview"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_SCOPE = ("status = 'succeeded' AND outcome = 'stopped_technical' "
          "AND error_code = 'GENERATION_DRAFT_JOB_LIMIT'")


def correct(bind) -> int:
    count = bind.execute(sa.text(
        f"UPDATE plan_generation_jobs SET failure_class = 'validation' "
        f"WHERE {_SCOPE} AND failure_class = 'transient'"
    )).rowcount
    logger.info("v1224: %d job-limit stops reclassified validation", count)
    return count


def upgrade() -> None:
    correct(op.get_bind())


def downgrade() -> None:
    op.get_bind().execute(sa.text(
        f"UPDATE plan_generation_jobs SET failure_class = 'transient' "
        f"WHERE {_SCOPE} AND failure_class = 'validation'"
    ))
