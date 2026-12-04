"""Every reason approval would refuse a job, in the order approval checks them.

ONE SOURCE FOR THE APPROVE GATE AND THE REVIEW SCREEN (audit F01 / P24).
`ApprovePlanUseCase.execute` raised its preconditions one by one inside its own
body, so the only way to learn what blocked a plan was to press Approve. The
review screen rebuilt a readiness list of its own from the result and omitted
the timeline, disclosure, source-preparation, self-check and acute gates the
use case refused with (approval_use_case.py gates, web workspace :860-874): the
screen offered Approve on plans the server refused.

`approval_blockers` evaluates the gates the use case evaluates, in the same
order, and returns them all. The use case raises the first one
(`raise_first`), and the job read publishes the list (`review.readiness`), so
the two cannot disagree: they are the same call.

Decision-time inputs are parameters. The read passes what an Approve request
with an empty body would carry for the revision it shows (`expected_edit_count`
= the current revision, no critical acknowledgement, no finding dispositions),
so a blocker the approval request itself resolves is listed with
`resolution == "approval_request"` and never hidden.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Literal

from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal, state_reason

# The critical drug-interaction acknowledgement refusal
# (domain/errors.CriticalAckRequired): its own outer code, kept for clients that
# read only the code, and the same value as its envelope `reason`. Not an
# ApprovalRefusal member; resolved by the approval request.
CRITICAL_ACK_REQUIRED = "CRITICAL_ACK_REQUIRED"

Resolution = Literal["job_state", "reload", "edit", "review_record", "approval_request"]

# How the doctor (or nobody) can clear each blocker. Machine values; the client
# localizes them. "job_state": nothing on this job clears it.
RESOLUTION: dict[str, Resolution] = {
    ApprovalRefusal.WRONG_STATE.value: "job_state",
    ApprovalRefusal.ALREADY_APPROVED.value: "job_state",
    ApprovalRefusal.PLAN_REJECTED.value: "job_state",
    ApprovalRefusal.NO_GENERATED_PLAN.value: "job_state",
    ApprovalRefusal.EPISODE_NOT_CURRENT.value: "job_state",
    ApprovalRefusal.REVIEWED_REVISION_REQUIRED.value: "reload",
    ApprovalRefusal.STALE_REVISION.value: "reload",
    ApprovalRefusal.PLAN_INCOMPLETE.value: "edit",
    ApprovalRefusal.DRAFT_HAS_NO_PLAN.value: "edit",
    ApprovalRefusal.NO_EXERCISE.value: "edit",
    ApprovalRefusal.REQUIRED_SECTION_BLANK.value: "edit",
    ApprovalRefusal.PRESENTATION_NOT_READY.value: "job_state",
    ApprovalRefusal.PRESENTATION_TEXT_HELD.value: "review_record",
    ApprovalRefusal.MASTER_EDIT_REQUIRED.value: "reload",
    ApprovalRefusal.STALE_MASTER_REVISION.value: "reload",
    ApprovalRefusal.TIMELINE_UNCONFIRMED.value: "review_record",
    ApprovalRefusal.EXERCISE_DRAFT_UNCONFIRMED.value: "review_record",
    ApprovalRefusal.DISCLOSURE_UNCONFIRMED.value: "review_record",
    ApprovalRefusal.SOURCE_PREPARATION_UNREVIEWED.value: "review_record",
    ApprovalRefusal.SELF_CHECK_UNREVIEWED.value: "review_record",
    ApprovalRefusal.ACUTE_REVIEW_UNDECIDED.value: "review_record",
    ApprovalRefusal.WATCHDOG_BLOCK.value: "job_state",
    CRITICAL_ACK_REQUIRED: "approval_request",
    ApprovalRefusal.FINDING_DISPOSITION_MISSING.value: "approval_request",
    ApprovalRefusal.FINDING_STOPPED.value: "approval_request",
    ApprovalRefusal.FINDING_DISPOSITION_UNKNOWN_FINDING.value: "approval_request",
    ApprovalRefusal.FINDING_DISPOSITION_DUPLICATE.value: "approval_request",
    ApprovalRefusal.FINDING_DISPOSITION_INVALID.value: "approval_request",
    # A disposition on content an edit changed (review_binding, P4): the
    # approval request decides the finding now in its place.
    ApprovalRefusal.FINDING_DISPOSITION_INVALIDATED.value: "approval_request",
}


@dataclass(frozen=True)
class Blocker:
    """One refused precondition: its machine reason and details.

    `message` is the English sentence for server logs; it never leaves the
    server (the refusal envelope sends the reason as the message)."""

    reason: str
    details: dict[str, Any] = field(default_factory=dict)
    message: str = ""

    @property
    def resolution(self) -> Resolution:
        return RESOLUTION[self.reason]

    def public(self) -> dict[str, Any]:
        return {"reason": self.reason, "details": dict(self.details), "resolution": self.resolution}


def approval_blockers(
    *,
    status: str | None,
    result: Any,
    episode_status: str | None,
    current_revision: int,
    expected_edit_count: int | None,
    expected_master_revision: str | None = None,
    require_master_revision: bool = False,
    critical_safety_acknowledged: bool = False,
    finding_dispositions: Iterable[dict] = (),
) -> list[Blocker]:
    """The ordered blockers of an approval of this job; [] when it would proceed.

    A job that is not awaiting approval, has no plan or belongs to a closed
    episode answers that one reason alone: no content gate applies to it.
    """
    from app.features.plan_generation.application import approval_use_case as gates
    from app.features.plan_generation.application.candidate_delivery import is_candidate_result
    from app.features.plan_generation.domain.findings import (
        DispositionsIncomplete,
        reconcile_dispositions,
    )
    from app.features.plan_generation.domain.retired_plan_fields import without_retired_plan_fields

    if status != "succeeded":
        return [
            Blocker(
                state_reason(status).value,
                {"status": str(status)},
                f"Job is in '{status}' state — only 'succeeded' jobs can be approved",
            )
        ]
    if not result:
        return [Blocker(ApprovalRefusal.NO_GENERATED_PLAN.value, {}, "Job has no generated plan")]
    if episode_status is not None and episode_status != "open":
        return [
            Blocker(
                ApprovalRefusal.EPISODE_NOT_CURRENT.value,
                {"episode_status": str(episode_status)},
                gates._EPISODE_NOT_CURRENT,
            )
        ]

    out: list[Blocker] = []
    from .presentation_authority import presentation_blocker
    missing_presentation = presentation_blocker(result)
    # PRESENTATIONS ARE DERIVED FROM THE FINAL MASTER, so their readiness is the LAST
    # blocker named: a clinical review item (acute review, dispositions, self-check) may
    # need an edit, and every edit invalidates the translations again. Naming translation
    # first sent the doctor to refresh what the clinical decisions would invalidate, and
    # broke "approval refuses with exactly what the read says is awaiting" (full suite b7a64ef).
    presentation_tail = [Blocker(ApprovalRefusal.PRESENTATION_NOT_READY.value, missing_presentation,
        "Every plan presentation must be ready, for the current master, before activation or delivery.")] if missing_presentation else []
    # Decision 2 (2026-10-16): a delivered language may hold sentences the verifier did
    # not confirm; nothing held is activated or delivered until the doctor attests or
    # edits it (the sentence is presented as held, never as verified).
    from .presentation_authority import held_sentences_blocker
    held = held_sentences_blocker(result)
    if held and not missing_presentation:
        presentation_tail.append(Blocker(ApprovalRefusal.PRESENTATION_TEXT_HELD.value, held,
            "A sentence the verifier did not confirm is held; attest or edit it before activation or delivery."))
    if require_master_revision:
        from .presentation_authority import active_contract
        contract = active_contract(result)
        if contract is not None and expected_master_revision != contract[0].get("revision"):
            out.append(Blocker(ApprovalRefusal.STALE_MASTER_REVISION.value, {},
                "Approval must name the current English master revision."))
    # The revision approved is the revision reviewed (Astra challenge 2026-09-05).
    if expected_edit_count is None:
        out.append(
            Blocker(
                ApprovalRefusal.REVIEWED_REVISION_REQUIRED.value,
                {},
                "Approval requires the exact reviewed revision. "
                "Reload the current plan, review it, and submit its revision.",
            )
        )
    elif current_revision != expected_edit_count:
        out.append(
            Blocker(
                ApprovalRefusal.STALE_REVISION.value,
                {"current_revision": current_revision, "reviewed_revision": expected_edit_count},
                f"This plan was edited after you opened it (revision {current_revision}, you "
                f"reviewed revision {expected_edit_count}). Reload and review the current plan.",
            )
        )

    # NEVER-FAIL d18 (B2B): a verified remainder is approvable once completed.
    still = gates.plan_incomplete_problems(result)
    if still:
        out.append(
            Blocker(
                ApprovalRefusal.PLAN_INCOMPLETE.value,
                {"paths": [problem.split(" ", 1)[0] for problem in still]},
                "PLAN_INCOMPLETE: verification removed part of this plan's required structure; "
                "complete it before approval: " + "; ".join(still[:6]),
            )
        )
    abstains, abstention = gates._result_abstains(result)
    if abstains:
        out.append(
            Blocker(
                ApprovalRefusal.DRAFT_HAS_NO_PLAN.value,
                {"verdict": str(result.get("verdict") or "").strip().lower()},
                "This draft has no rehabilitation plan yet and cannot be approved. "
                "Write its phases and exercises, or start a new generation. "
                "Reason: " + (abstention or "not specified"),
            )
        )
    # A plan with no exercise is not a rehabilitation plan (A-CLIN-2).
    if not gates._has_an_exercise(result):
        out.append(
            Blocker(
                ApprovalRefusal.NO_EXERCISE.value,
                {},
                "This plan has no exercise in any phase and cannot be approved. "
                "Add an exercise, or start a new generation.",
            )
        )
    # Required content and every pending review record, for every result (OP-4).
    blank = gates._blank_required_leaves(result, doctor_completable=is_candidate_result(result))
    if blank:
        out.append(
            Blocker(
                ApprovalRefusal.REQUIRED_SECTION_BLANK.value,
                {"paths": list(blank)},
                "These required parts of the plan are still empty; write them before approving: "
                + ", ".join(blank),
            )
        )
    # ENGINE PROCESS STATES ARE NEVER APPROVAL BLOCKERS (owner rule, 2026-10-11,
    # minimum safety layer). A timeline the verifier did not accept, a draft
    # exercise, a server-stated disclosure, source text withheld at the privacy
    # boundary and the plan's own self-check are states of the ENGINE's work,
    # not patient-safety risks named in the case. They blocked 4 of 4 staging
    # plans (TIMELINE_UNCONFIRMED, EXERCISE_DRAFT_UNCONFIRMED,
    # SOURCE_PREPARATION_UNREVIEWED, SELF_CHECK_UNREVIEWED). The review queue
    # shows them as what they are: the timeline, drafts and disclosures as
    # editable content the doctor confirms by approving, the withheld source
    # text as a disclosure line, the self-check as engine telemetry
    # (review_queue.decision_queue). The refusal reasons stay in the catalogue
    # for stored refusals; nothing raises them.
    # Generate broadly, block activation only when current safety requires it.
    if gates.acute_review_awaiting_doctor(result):
        out.append(
            Blocker(
                ApprovalRefusal.ACUTE_REVIEW_UNDECIDED.value,
                {},
                "This plan carries a possible current acute or emergency condition. Record your "
                "acute review decision (activation permitted, with your note) before approving it.",
            )
        )
    # The post-job watchdog's release verdict (infrastructure/watchdog_audit.py
    # writes `__meta.watchdog` with the durable event): a BLOCK names persisted
    # records that contradict an invariant (invented registry id, uncited
    # evidence, English in a READY presentation, ...). Release-blocking by the
    # owner directive of 2026-10-16 §3.10; an operator reads the event.
    watchdog = (result.get("__meta") or {}).get("watchdog") if isinstance(result, dict) else None
    if isinstance(watchdog, dict) and watchdog.get("release") == "BLOCK":
        out.append(
            Blocker(
                ApprovalRefusal.WATCHDOG_BLOCK.value,
                {"codes": [str(c) for c in watchdog.get("checks") or []]},
                "The post-job watchdog found a blocking invariant in this generation's records; "
                "see its watchdog_audit event before approving.",
            )
        )
    # Warn-Never-Block CRITICAL acknowledgement (mobile/web parity).
    if gates._result_has_block_ddi(result) and not critical_safety_acknowledged:
        out.append(
            Blocker(
                CRITICAL_ACK_REQUIRED,
                {},
                "This plan contains a CRITICAL safety condition (an emergency-level drug "
                "interaction for this patient). The approving doctor must review and acknowledge "
                "it before approval. Approval proceeds once acknowledged.",
            )
        )
    # Every finding the gate predicate requires (domain/review_gate.needs_decision)
    # has a disposition, none of them Stop. The media projection approval
    # applies first changes no finding row.
    body = without_retired_plan_fields(result)
    given = list(finding_dispositions)
    try:
        reconcile_dispositions(body, given)
    except DispositionsIncomplete as exc:
        if exc.reason == _MISSING:
            # The server log keeps reconcile_dispositions' sentence; the
            # response carries the ids alone.
            out.append(_missing(list(exc.finding_ids), str(exc)))
        else:
            out.append(Blocker(str(exc.reason), {"finding_ids": list(exc.finding_ids)}, str(exc)))
    return out + presentation_tail


_MISSING = ApprovalRefusal.FINDING_DISPOSITION_MISSING.value


def _missing(finding_ids: list[str], log_sentence: str = "") -> Blocker:
    """Details carry ids only: the response never repeats a finding's words."""
    extra = ", ".join(finding_ids)
    return Blocker(
        _MISSING,
        {"finding_ids": finding_ids},
        f"{log_sentence} (ids: {extra})" if log_sentence else f"These review findings have no disposition: {extra}",
    )


def raise_first(blockers: list[Blocker]) -> None:
    """Raise the refusal the approve route answers with for the first blocker."""
    if not blockers:
        return
    from app.features.plan_generation.domain import CriticalAckRequired, JobNotApprovable

    first = blockers[0]
    if first.reason == CRITICAL_ACK_REQUIRED:
        raise CriticalAckRequired(first.message)
    raise JobNotApprovable(first.message, reason=first.reason, details=dict(first.details))


def readiness(*, status, result, episode_status, edit_count: int) -> dict[str, Any]:
    """`review.readiness`: what an Approve of the revision shown would answer.

    `approvable`: an approval with an empty request body proceeds.
    `ready_for_decision`: every remaining blocker is cleared by the approval
    request itself (finding dispositions, the critical acknowledgement).
    """
    blockers = approval_blockers(
        status=status,
        result=result,
        episode_status=episode_status,
        current_revision=int(edit_count or 0),
        expected_edit_count=int(edit_count or 0),
    )
    return {
        "approvable": not blockers,
        "ready_for_decision": all(b.resolution == "approval_request" for b in blockers),
        "revision": int(edit_count or 0),
        "blockers": [b.public() for b in blockers],
    }
