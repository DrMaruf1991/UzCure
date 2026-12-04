"""`review.readiness` and the approve gate are one function (audit F01 / P24).

For every scenario: the first readiness blocker is exactly the refusal
ApprovePlanUseCase raises for an Approve of the shown revision with an empty
request body, and `approvable` is true exactly when that Approve proceeds. A
plan `ready_for_decision` is approved once the request carries a disposition
for every finding and the critical acknowledgement. The decision queue blocks
exactly where the blockers do.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import approval_use_case as approval
from app.features.plan_generation.application.approval_readiness import Blocker, readiness
from app.features.plan_generation.application.ports import PlanWriteResult
from app.features.plan_generation.application.review_contract import build_review
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    CriticalAckRequired,
    JobNotApprovable,
)
from app.features.plan_generation.domain.findings import findings_of, verification_findings_of
from tests.features.plan_generation.contract.scenarios import SCENARIOS, Scenario, result_of


class _Jobs:
    def __init__(self, job):
        self.job = job

    async def get(self, **_):
        return self.job

    async def claim_for_approval(self, **_):
        return True

    async def update_result(self, **_):
        return 1

    async def release_approval_claim(self, **_):
        return None

    async def mark_approved(self, **_):
        return None


class _Writer:
    async def write_approved_plan(self, **kwargs):
        return PlanWriteResult(plan_id=1, patient_id=1, phase_count=1, exercise_count=1,
                               medication_count=0, daily_task_count=0, output_language="en")


def _job(s: Scenario):
    return SimpleNamespace(status=s.status, result=result_of(s), edit_count=s.edit_count,
                           episode_status=s.episode_status, output_language="en")


def _approve(s: Scenario, *, dispositions=(), ack=False):
    artifact = ((result_of(s) or {}).get('__meta') or {}).get('artifact') or {}
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=7, clinic_id=11, kind=ApprovalDecisionKind.APPROVE,
        expected_edit_count=s.edit_count, finding_dispositions=tuple(dispositions),
        critical_safety_acknowledged=ack,
        expected_master_revision=(artifact.get('clinical_master') or {}).get('revision'),
    )
    return asyncio.run(approval.ApprovePlanUseCase(_Jobs(_job(s)), _Writer()).execute(decision))


def _refused_with(s: Scenario, **kwargs) -> str | None:
    try:
        _approve(s, **kwargs)
    except JobNotApprovable as exc:
        return exc.reason
    except CriticalAckRequired as exc:
        return exc.code
    return None


def _ready(s: Scenario) -> dict:
    return readiness(status=s.status, result=result_of(s), episode_status=s.episode_status, edit_count=s.edit_count)


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.name)
def test_the_first_blocker_is_the_refusal_approve_answers(s):
    ready = _ready(s)
    refused = _refused_with(s)
    first = ready["blockers"][0]["reason"] if ready["blockers"] else None
    assert (first, refused, s.first) == (refused, refused, refused)
    assert ready["approvable"] is (refused is None)


def _awaiting_decisions(s: Scenario) -> bool:
    ready = _ready(s)
    return ready["ready_for_decision"] and not ready["approvable"]


@pytest.mark.parametrize("s", [s for s in SCENARIOS if _awaiting_decisions(s)], ids=lambda s: s.name)
def test_a_plan_ready_for_decision_is_approved_with_its_decisions(s):
    body = result_of(s)
    ids = [f["finding_id"] for f in findings_of(body)] + [
        f["finding_id"] for f in verification_findings_of(body)
    ]
    rows = [{"finding_id": fid, "disposition": "acknowledged"} for fid in dict.fromkeys(ids)]
    assert _refused_with(s, dispositions=rows, ack=True) is None


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.name)
def test_the_queue_blocks_exactly_where_readiness_does(s):
    review = build_review(status=s.status, episode_status=s.episode_status, edit_count=s.edit_count,
                          result=result_of(s), view=result_of(s))
    blockers = [Blocker(b["reason"], b["details"]) for b in review["readiness"]["blockers"]]
    blocking = [item for item in review["decision_queue"] if item["blocks_approval"]]
    # Every blocking item names a reason readiness holds ...
    assert {item["blocking_reason"] for item in blocking} <= {b.reason for b in blockers}
    for b in blockers:
        if b.resolution in ("job_state", "reload"):
            # ... a job-state blocker is no review task, and nothing else blocks.
            assert blocking == [], s.name
            continue
        # ... and every other blocker is carried by items covering all it names.
        items = [i for i in blocking if i["blocking_reason"] == b.reason]
        assert items, f"{s.name}: {b.reason} has no queue item"
        if "paths" in b.details:
            assert set(b.details["paths"]) <= {t for i in items for t in i["targets"]}
        if "finding_ids" in b.details:
            assert sorted(b.details["finding_ids"]) == sorted(f for i in items for f in i["finding_ids"])
    counts = review["counts"]
    assert counts["total"] == len(review["decision_queue"])
    assert counts["blocking"] == len(blocking)
    assert sum(counts["by_kind"].values()) == sum(counts["by_severity"].values()) == counts["total"]
    assert sum(counts["by_gate"].values()) == counts["total"]
    # Only a safety decision - or an integrity gate on required content - blocks.
    assert all(i["gate"] == "safety_decision" or i["kind"] == "required_content" for i in blocking), s.name


def test_the_approve_gate_is_the_readiness_function(monkeypatch):
    """Structural: the use case refuses with whatever approval_blockers returns,
    so a gate added to one is a gate of the other. An inline copy fails here."""
    from app.features.plan_generation.application import approval_readiness

    sentinel = Blocker("SELF_CHECK_UNREVIEWED", {"violations": ["sentinel"]}, "sentinel")
    seen = {}

    def blockers(**kwargs):
        seen.update(kwargs)
        return [sentinel]

    monkeypatch.setattr(approval_readiness, "approval_blockers", blockers)
    s = SCENARIOS[0]  # approvable: only the substituted function can refuse it
    with pytest.raises(JobNotApprovable) as refused:
        _approve(s)
    assert (refused.value.reason, refused.value.details) == ("SELF_CHECK_UNREVIEWED", {"violations": ["sentinel"]})
    assert seen["expected_edit_count"] == s.edit_count and seen["status"] == s.status


# ── fail closed: the doctor decides every critical finding (owner, 2026-10-06) ──


def _critical_finding_ids(body: dict) -> list[str]:
    from app.features.plan_generation.application.alert_severity import CRITICAL, _finding_severity

    return [
        str(row["finding_id"]) for row in body.get("findings") or []
        if isinstance(row, dict) and row.get("finding_id") and _finding_severity(row) == CRITICAL
    ]


def test_a_critical_finding_is_never_approved_without_the_doctors_decision():
    """all_severities: SYNTHETIC_HOLD (outcome BLOCK) is no DECISION_REQUIRED_CODE and the
    plan does not set requires_verification_findings_review. Every other decision is made;
    approval must still refuse, naming that finding by id."""
    from tests.features.plan_generation.contract.scenarios import BY_NAME

    s = BY_NAME["all_severities"]
    body = result_of(s)
    held = "f-block-1"
    assert held in _critical_finding_ids(body)
    rows = [
        {"finding_id": fid, "disposition": "acknowledged"}
        for fid in [f["finding_id"] for f in findings_of(body)] + [f["finding_id"] for f in verification_findings_of(body)]
        if fid != held
    ]
    with pytest.raises(JobNotApprovable) as refused:
        _approve(s, dispositions=rows, ack=True)
    assert (refused.value.reason, refused.value.details) == ("FINDING_DISPOSITION_MISSING", {"finding_ids": [held]})
    # With its decision, the same approval proceeds.
    assert _refused_with(s, dispositions=[*rows, {"finding_id": held, "disposition": "acknowledged"}], ack=True) is None


@pytest.mark.parametrize("s", SCENARIOS, ids=lambda s: s.name)
def test_every_critical_finding_blocks_until_decided_and_is_named_by_id_only(s):
    """REWRITTEN 2026-10-11 (root G-C, one concern = one decision): a critical
    finding is decided EITHER by its own disposition OR, when it is the gate's
    record of the case's safety concern on a plan under acute activation
    review, by that one review - never both (staging hip 092c21f0 decided one
    concern five times). Either way it blocks approval until decided."""
    from app.features.plan_generation.domain.review_gate import decided_by_acute_review

    body = result_of(s)
    if s.status != "succeeded" or not isinstance(body, dict):
        return
    by_review = {str(r["finding_id"]) for r in body.get("findings") or [] if decided_by_acute_review(r, body)}
    critical = [fid for fid in _critical_finding_ids(body) if fid not in by_review]
    review = build_review(status=s.status, episode_status=s.episode_status, edit_count=s.edit_count,
                          result=result_of(s), view=result_of(s))
    missing = next((b for b in review["readiness"]["blockers"] if b["reason"] == "FINDING_DISPOSITION_MISSING"), None)
    named = (missing or {}).get("details", {}).get("finding_ids", [])
    assert set(critical) <= set(named)
    assert not (by_review & set(named))
    if by_review:
        acute = next(i for i in review["decision_queue"] if i["kind"] == "acute_review")
        assert by_review <= set(acute["finding_ids"])
        undecided = any(b["reason"] == "ACUTE_REVIEW_UNDECIDED" for b in review["readiness"]["blockers"])
        assert acute["blocks_approval"] is undecided
    assert set((missing or {}).get("details", {})) <= {"finding_ids"}
    every_id = {f["finding_id"] for f in findings_of(body)} | {f["finding_id"] for f in verification_findings_of(body)}
    assert set(named) <= every_id  # ids only, never a finding's words
    for item in review["decision_queue"]:
        if set(item["finding_ids"]) & set(critical):
            assert item["blocks_approval"] is True, item["id"]
