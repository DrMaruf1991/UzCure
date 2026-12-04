"""Every safety finding has an id, and approval carries a disposition for each."""
from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind, JobNotApprovable
from app.features.plan_generation.domain.findings import annotate_findings, finding_id, findings_of, reconcile_dispositions, DispositionsIncomplete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _CurrentRepo, _Writer, _plan


def _plan_with_alerts():
    plan = _plan(video_url="https://example.org/v.mp4")
    plan["safety_alerts"] = [
        {"alert": "Documented near-fall on day 12", "detail": "Standing exercises supervised for the first week."},
        {"alert": "Anticoagulated", "detail": "No high-fall-risk drills."},
    ]
    return plan


def test_ids_are_content_derived_and_stable():
    a = finding_id("Near-fall", "Supervised")
    assert a == finding_id(" Near-fall ", "Supervised\n") and a != finding_id("Near-fall", "Unsupervised")
    plan = annotate_findings(_plan_with_alerts())
    assert [row["finding_id"] for row in plan["safety_alerts"]] == [f["finding_id"] for f in findings_of(plan)]
    assert "finding_id" not in _plan_with_alerts()["safety_alerts"][0]  # a copy, never the stored row


def _decision(repo, dispositions):
    return ApprovalDecision(job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.APPROVE, note="ok", expected_edit_count=2, expected_master_revision=repo.rec.result["__meta"]["artifact"]["clinical_master"]["revision"], finding_dispositions=tuple(dispositions))


def test_a_safety_alert_needs_no_decision_and_the_given_one_is_recorded():
    """Minimum safety layer (owner, 2026-10-07): the plan's safety alerts are its
    content, confirmed by approving the plan. A decision given is kept."""
    repo, writer = _CurrentRepo(_plan_with_alerts()), _Writer()
    ids = [f["finding_id"] for f in findings_of(repo.rec.result)]
    asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, [{"finding_id": ids[0], "disposition": "acknowledged"}])))
    record = writer.written["__meta"]["finding_dispositions"]
    assert [r["finding_id"] for r in record] == [ids[0]]


def test_a_stopped_finding_refuses_approval():
    repo, writer = _CurrentRepo(_plan_with_alerts()), _Writer()
    ids = [f["finding_id"] for f in findings_of(repo.rec.result)]
    with pytest.raises(JobNotApprovable) as refused:
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, [
            {"finding_id": ids[0], "disposition": "acknowledged"}, {"finding_id": ids[1], "disposition": "stopped", "note": "needs INR"}])))
    assert "Stop" in str(refused.value) and "Anticoagulated" in str(refused.value)


def test_dispositions_are_written_with_the_approved_plan():
    repo, writer = _CurrentRepo(_plan_with_alerts()), _Writer()
    ids = [f["finding_id"] for f in findings_of(repo.rec.result)]
    asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, [
        {"finding_id": ids[0], "disposition": "acknowledged", "note": "Supervision arranged"},
        {"finding_id": ids[1], "disposition": "amended"}])))
    record = writer.written["__meta"]["finding_dispositions"]
    assert [r["disposition"] for r in record] == ["acknowledged", "amended"]
    assert record[0]["alert"] == "Documented near-fall on day 12" and record[0]["note"] == "Supervision arranged"


def test_a_disposition_for_a_finding_not_in_this_plan_is_refused():
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(_plan_with_alerts(), [{"finding_id": "deadbeef0000", "disposition": "acknowledged"}])


def test_a_plan_without_findings_needs_no_dispositions():
    # A three-layer plan always carries a safety alert (P2-T16 refuses one
    # whose alerts are blank), so a plan with no findings is an incumbent one.
    plan = _plan(video_url="https://example.org/v.mp4")
    plan.pop("__meta")
    plan["phases"][0]["exercises"][0].pop("video_url", None)
    plan.pop("safety_alerts")
    repo, writer = _CurrentRepo(plan), _Writer()
    asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, [])))
    assert writer.written is not None and "finding_dispositions" not in writer.written.get("__meta", {})


def test_duplicate_dispositions_cannot_replace_a_stopped_decision():
    plan = _plan_with_alerts()
    ids = [row["finding_id"] for row in findings_of(plan)]
    with pytest.raises(DispositionsIncomplete, match="More than one disposition"):
        reconcile_dispositions(plan, [
            {"finding_id": ids[0], "disposition": "stopped"},
            {"finding_id": ids[0], "disposition": "acknowledged"},
            {"finding_id": ids[1], "disposition": "acknowledged"},
        ])
