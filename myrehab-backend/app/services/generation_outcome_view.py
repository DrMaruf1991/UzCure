"""What a settled generation job produced, for host readers (S2).

A draft is persisted `succeeded` whatever the run reached, so status cannot
say whether there is a plan. Staging 2026-10-11 (staging-probes/S2): Today's
Plan Reviews queue offered jobs 61560468 and bbc6df55 - technical stops, the
job read's own `outcome` says `technical_stop` - as "Plan awaiting approval",
and the audit activity summary counted all six jobs as `succeeded`.

The engine owns the outcome: its success write persists the typed terminal
outcome on the job row (plan_generation_jobs.outcome, v1218). Host readers read
that column through this one adapter, never the status and never a re-derivation
from the stored result (engine test_every_job_states_its_typed_outcome). Three
host states:

- COMPLETED  a plan was generated and verified: ready for the doctor's approval;
- INCOMPLETE a draft without a completed plan (a clinical question, an
             incomplete draft, or an outcome this build cannot read): the doctor
             completes it, never presented as a ready plan;
- STOPPED    a technical stop: no plan, never an approvable item.

Unknown vocabulary maps to INCOMPLETE: missing outcome is treated
conservatively, never as a ready plan.
"""

from __future__ import annotations

from typing import Optional

COMPLETED = "completed"
INCOMPLETE = "draft_incomplete"
STOPPED = "stopped_technical"

# Statuses whose job holds a settled result the doctor reviewed or can review.
SETTLED_STATUSES = frozenset({"succeeded", "approving", "approved", "rejected"})

_ENGINE_COMPLETED = frozenset({"completed_four_language"})
_ENGINE_STOPPED = frozenset({"stopped_technical"})


def draft_outcome(status: Optional[str], outcome: Optional[str]) -> Optional[str]:
    """COMPLETED / INCOMPLETE / STOPPED for a settled job, None otherwise.

    `outcome` is the job row's persisted typed outcome. A settled row without one
    (written before v1218) is INCOMPLETE: never presented as a ready plan."""
    if status not in SETTLED_STATUSES:
        return None
    if outcome in _ENGINE_COMPLETED:
        return COMPLETED
    if outcome in _ENGINE_STOPPED:
        return STOPPED
    return INCOMPLETE
