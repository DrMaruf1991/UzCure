"""The typed terminal outcome of a stored generation result, frozen 2026-10-11 for v1218 (DD-9).

A structural copy of app/features/plan_generation/application/generation_outcome.terminal_outcome
at the revision that introduced `plan_generation_jobs.outcome`. Live code may change; this file
may not (tests/migrations/test_no_new_migration_imports_live_app_code.py pins it), and
tests/unit/test_every_job_states_its_typed_outcome.py holds it equal to the live derivation on
every stored-result shape the engine writes.

- a doctor draft (`__meta.safety.doctor_draft.cause`): a cause in the service -> stopped_technical,
  the case's own question / an empty evidence search / a verified remainder -> draft_incomplete;
- a non-abstaining plan with phases whose stamped completion (`__meta.generation_completion.state`,
  written by the success write) is `complete` -> completed_four_language;
- anything else, an unreadable result included -> draft_incomplete (never a completed plan).
"""

from __future__ import annotations

from typing import Any, Mapping

COMPLETED_FOUR_LANGUAGE = "completed_four_language"
DRAFT_INCOMPLETE = "draft_incomplete"
STOPPED_TECHNICAL = "stopped_technical"
SETTLED_STATUSES = ("succeeded", "approving", "approved", "rejected")

# doctor_draft causes that are NOT a technical stop (doctor_draft.is_technical_cause on 2026-10-11).
# Every other cause, an unclassified one included, is technical.
_NON_TECHNICAL_CAUSES = frozenset(
    {
        "GENERATION_DRAFT_CLINICAL_QUESTION",
        "GENERATION_DRAFT_ACUTE_UNDER_PRIVACY",
        "GENERATION_DRAFT_EVIDENCE_UNAVAILABLE",
        "GENERATION_DRAFT_PLAN_INCOMPLETE",
    }
)
_PLAN_VERDICTS = frozenset({"proceed", "caution"})


def terminal_outcome(result: Any) -> str:
    meta = result.get("__meta") if isinstance(result, Mapping) else None
    safety = meta.get("safety") if isinstance(meta, Mapping) else None
    draft = safety.get("doctor_draft") if isinstance(safety, Mapping) else None
    if isinstance(draft, Mapping) and draft.get("cause"):
        return DRAFT_INCOMPLETE if str(draft["cause"]) in _NON_TECHNICAL_CAUSES else STOPPED_TECHNICAL
    if not isinstance(result, Mapping) or result.get("verdict") not in _PLAN_VERDICTS:
        return DRAFT_INCOMPLETE
    phases = result.get("phases")
    if not isinstance(phases, list) or not any(isinstance(p, Mapping) and p for p in phases):
        return DRAFT_INCOMPLETE
    completion = meta.get("generation_completion") if isinstance(meta, Mapping) else None
    if isinstance(completion, Mapping) and completion.get("state") == "complete":
        return COMPLETED_FOUR_LANGUAGE
    return DRAFT_INCOMPLETE
