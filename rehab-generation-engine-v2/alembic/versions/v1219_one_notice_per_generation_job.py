"""v1219: a generation job's historical notices fold into its one notice (ROOT-LEDGER S3).

Root. queue_completion_notices staged two notices for an escalated job -
plan_pending_approval under `job:<id>` and plan_requires_review under
`job:<id>:safety_gate` - and announced every saved draft, a technical stop included,
as "plan ready". Staging 2026-10-11: 12 unresolved notices for 6 jobs; job 61560468
(a provider quota stop) "plan ready" (staging-probes/S3-engine, S2-engine). The
emitter now writes one notice per job under `job:<id>`; this revision brings the
rows already written to the same shape, idempotently:

- per (recipient, job) the strongest row is kept (plan_requires_review over the
  others), keyed `job:<id>`; every other row of that job is resolved (never deleted:
  its read and acknowledgement history stays);
- a job whose persisted outcome (v1218) is stopped_technical keeps one
  plan_generation_failed notice - no "plan ready", no tier-1 acknowledgement clock;
- a plan_pending_approval notice of a job that is not completed_four_language reads
  as a draft to complete (template plan_draft_incomplete), never "plan ready".

Notices are not clinical history; downgrade leaves the corrected rows as they are.

Revision ID: v1219_one_notice_per_generation_job
Revises: v1218_plan_job_terminal_outcome
"""

from __future__ import annotations

import logging
import re

import sqlalchemy as sa
from alembic import op

revision = "v1219_one_notice_per_generation_job"
down_revision = "v1218_plan_job_terminal_outcome"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_TYPES = ("plan_pending_approval", "plan_requires_review", "plan_generation_failed")
_RANK = {"plan_pending_approval": 1, "plan_generation_failed": 1, "plan_requires_review": 2}
_KEY = re.compile(r"^job:(?P<job>[0-9A-Za-z_-]{1,64})(?::(?:safety_gate|failed))?$")
# The stored English fallback of the two templates (app/services/notification_templates.py on
# 2026-10-11); readers re-render template_key in the reader's language.
_STOPPED = ("plan_generation_failed", "high", "plan_generation_failed", "Plan generation stopped",
            "A rehabilitation plan could not be generated. Open the job to see why and what you can do.")
_DRAFT_TITLE = "Rehabilitation draft needs completion"
_DRAFT_BODY = ("The generated draft is incomplete. Open it to see what is missing and complete it "
               "before approval.")


def fold(bind) -> dict:
    """Bring every job's notices to one unresolved row. Returns counts."""
    types = ", ".join(f"'{t}'" for t in _TYPES)
    rows = bind.execute(sa.text(
        f"SELECT id, user_id, dedup_key, notification_type, template_key FROM notifications "
        f"WHERE notification_type IN ({types}) AND dedup_key LIKE 'job:%' AND is_resolved = :f "
        f"ORDER BY id"), {"f": False}).fetchall()
    groups: dict[tuple, list] = {}
    for row in rows:
        match = _KEY.match(row.dedup_key or "")
        if match:
            groups.setdefault((row.user_id, match.group("job")), []).append(row)
    outcomes = dict(bind.execute(sa.text(
        "SELECT id, outcome FROM plan_generation_jobs WHERE outcome IS NOT NULL")).fetchall())
    counts = {"jobs": 0, "resolved": 0, "stopped": 0, "drafts": 0}
    for (_, job_id), notices in groups.items():
        keeper = max(notices, key=lambda n: (_RANK.get(n.notification_type, 0), -n.id))
        outcome = outcomes.get(job_id)
        others = [n.id for n in notices if n.id != keeper.id]
        if others:
            bind.execute(sa.text(
                "UPDATE notifications SET is_resolved = :t, resolved_at = CURRENT_TIMESTAMP "
                "WHERE id IN (" + ", ".join(str(int(i)) for i in others) + ")"), {"t": True})
            counts["resolved"] += len(others)
        bind.execute(sa.text("UPDATE notifications SET dedup_key = :k WHERE id = :i"),
                     {"k": f"job:{job_id}", "i": keeper.id})
        if outcome == "stopped_technical" and (keeper.notification_type, keeper.template_key) != (_STOPPED[0], _STOPPED[2]):
            kind, priority, template, title, body = _STOPPED
            bind.execute(sa.text(
                "UPDATE notifications SET notification_type = :n, priority = :p, template_key = :t, "
                "title = :ti, body = :b, escalation_deadline_at = NULL WHERE id = :i"),
                {"n": kind, "p": priority, "t": template, "ti": title, "b": body, "i": keeper.id})
            counts["stopped"] += 1
        elif (outcome not in (None, "completed_four_language", "stopped_technical")
              and keeper.notification_type == "plan_pending_approval"
              and keeper.template_key == "plan_pending_ai_approval"):
            bind.execute(sa.text(
                "UPDATE notifications SET template_key = 'plan_draft_incomplete', title = :ti, body = :b "
                "WHERE id = :i"), {"ti": _DRAFT_TITLE, "b": _DRAFT_BODY, "i": keeper.id})
            counts["drafts"] += 1
        counts["jobs"] += 1
    return counts


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if not {"notifications", "plan_generation_jobs"} <= tables:
        return
    if bind.dialect.name == "postgresql":
        # A system rewrite: under the strict policy an unset clinic sees nothing.
        bind.execute(sa.text("SET LOCAL app.bypass_rls = 'on'"))
    counts = fold(bind)
    logger.info("v1219: notices folded %s", counts)


def downgrade() -> None:
    # Data correction only: a resolved duplicate is not re-opened.
    pass
