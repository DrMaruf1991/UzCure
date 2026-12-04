"""Whether a translation refresh of the current master would be admitted: ONE rule.

THE DEFECT (independent audit ASTRA-03, 2026-10-09). The web decided whether to
offer "Prepare plan translations" from the read contract's `authority`
provenance label, while admission (infrastructure/presentation_refresh.
enqueue_presentation_refresh) compared the current master with the master the
generation signed. A doctor who changed a sentence and then restored it left
`authority: doctor_edit` on a master whose revision is again the generation's
own: the web offered a refresh the server refused with
PRESENTATION_REFRESH_NOT_ALLOWED.

Admission and the read contract now call this one function. The read states
`{"eligible": bool, "reason": <code or None>}`; the web renders only that.
Admission still re-checks under the job lock, so a stale read can never admit.

Reasons, in the order they are decided (eligible is False exactly when a
reason is given):
- NOT_CURRENT_DRAFT   the job is not the current unapproved draft
- NO_MASTER           no versioned English master to refresh
- PRESENTATIONS_CURRENT  every language already materializes against this
                      master and no localized edit is pending: nothing to do,
                      so nothing is spent
- GENERATED_MASTER    languages are missing, and the master is the one the
                      generation signed: its languages come only from its own
                      three calls (owner: no paid translation outside them),
                      so the plan is held, never refreshed
"""

from __future__ import annotations

from typing import Any

NOT_CURRENT_DRAFT = "NOT_CURRENT_DRAFT"
NO_MASTER = "NO_MASTER"
GENERATED_MASTER = "GENERATED_MASTER"
PRESENTATIONS_CURRENT = "PRESENTATIONS_CURRENT"
REASONS = (NOT_CURRENT_DRAFT, NO_MASTER, GENERATED_MASTER, PRESENTATIONS_CURRENT)


def refresh_refusal(result: Any, *, job_current: bool) -> str | None:
    """The reason a refresh of `result`'s current master is not admitted, or None."""
    from .plan_presentations import pending_localized_edit
    from .presentation_authority import active_contract, presentation_blocker

    if not job_current:
        return NOT_CURRENT_DRAFT
    contract = active_contract(result) if isinstance(result, dict) else None
    if contract is None:
        return NO_MASTER
    master, _views = contract
    from .plan_presentations import pending_attestation

    if pending_attestation(master):
        # B2: the doctor's sentences for a refused language await their ONE independent check; the
        # generated master buys no translation (propagate never translates in this mode).
        return None
    if not pending_localized_edit(master) and presentation_blocker(result) is None:
        return PRESENTATIONS_CURRENT
    generated = (((result.get("__meta") or {}).get("artifact") or {}).get("clinical_master"))
    if isinstance(generated, dict) and generated.get("revision") == master.get("revision"):
        return GENERATED_MASTER
    return None


def refresh_eligibility(result: Any, *, job_current: bool) -> dict[str, Any]:
    """The read contract's statement of `refresh_refusal`."""
    reason = refresh_refusal(result, job_current=job_current)
    return {"eligible": reason is None, "reason": reason}


def job_is_current_draft(status: Any, episode_status: Any) -> bool:
    """The read's view of infrastructure/presentation_refresh._current.

    `episode_status` is job_repo's EFFECTIVE status (`_episode_status_projection`):
    `open` exactly when `_episode_still_answers_the_question()` holds, None for a
    job with no episode. Admission evaluates the same SQL predicate itself.
    """
    return status == "succeeded" and episode_status in (None, "open")
