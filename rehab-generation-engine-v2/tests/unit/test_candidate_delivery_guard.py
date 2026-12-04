"""Nothing reaches a patient without a doctor approving THIS artifact.

The three layers produce a candidate. Between a candidate and a plan sit a
doctor who reads it, may edit it, confirms the media and says yes — and the yes
has to be about the artifact the patient will actually receive.

No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_delivery import (
    DoctorApproval,
    apply_doctor_edit,
    approve,
    deliverable_exercises,
    may_deliver,
    unresolved_media_questions,
)
from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    artifact_signature,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = "72-year-old man, three weeks after left hip replacement, mobilising with a frame."
WHEN = "2026-09-03T12:00:00Z"


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


def _plan(registry_ids):
    """The delivered plan, for the given registry ids."""
    return candidate_hooks.delivered_plan(registry_ids)


def _artifact(hooks, registry_ids):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = candidate_hooks.cite_retrieved(req, _plan(registry_ids))
        value["statements"] = [
            s for s in value["statements"] if not s["claim_path"].startswith("phases.")
        ] + candidate_hooks.statements_for_plan_exercises("src-1", 1, len(registry_ids))
        return value

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": author}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )
    assert outcome.disposition == "PROCEED"
    return outcome.artifact


# ── the approval has to be about this artifact ────────────────────────────


def test_an_unapproved_artifact_is_not_deliverable(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    decision = may_deliver(artifact, None)
    assert decision.permitted is False
    assert any("not APPROVED" in reason for reason in decision.reasons)
    assert any("no doctor approved" in reason for reason in decision.reasons)


def test_an_approved_artifact_is_deliverable(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)
    assert may_deliver(approved, approval).permitted is True


def test_an_edit_after_approval_invalidates_the_approval(hooks):
    """The case the signature exists for."""
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)

    edited = json.loads(json.dumps(approved))
    edited["plan"]["phases"][0]["exercises"][0]["reps"] = 30
    edited["artifact_signature"] = artifact_signature(edited)

    decision = may_deliver(edited, approval)
    assert decision.permitted is False
    assert any("different artifact" in reason for reason in decision.reasons)


def test_an_approval_that_names_no_artifact_is_refused(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    approved, _ = approve(artifact, doctor_id=7, approved_at=WHEN)
    naked = DoctorApproval(doctor_id=7, artifact_signature="", approved_at=WHEN)
    decision = may_deliver(approved, naked)
    assert decision.permitted is False
    assert any("names no artifact" in reason for reason in decision.reasons)


def test_an_approval_with_no_doctor_is_refused(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    approved, approval = approve(artifact, doctor_id=0, approved_at=WHEN)
    decision = may_deliver(approved, approval)
    assert decision.permitted is False
    assert any("names no doctor" in reason for reason in decision.reasons)


def test_a_held_artifact_cannot_be_delivered_by_claiming_a_state(hooks):
    """A caller asserting APPROVED over a held run does not make it approved."""
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    forged = dict(artifact)
    forged["approval_state"] = "APPROVED"
    forged["artifact_signature"] = ""
    decision = may_deliver(forged, DoctorApproval(7, "anything", WHEN))
    assert decision.permitted is False
    assert any("no signature" in reason for reason in decision.reasons)


def test_every_reason_is_reported_not_just_the_first(hooks):
    decision = may_deliver({"approval_state": "AWAITING_DOCTOR_REVIEW"}, None)
    assert decision.permitted is False
    assert len(decision.reasons) >= 3


# ── the media question the doctor was asked ───────────────────────────────


def test_an_unanswered_media_question_never_blocks_delivery(hooks):
    """RG-5 (decided): DOCTOR_MAY_ADD is a question, never a block. Approval
    closed it without a video; the exercise is delivered with none."""
    artifact = _artifact(hooks, [None, "BENCH-EX-0000"])
    assert unresolved_media_questions(artifact) == ()
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)
    decision = may_deliver(approved, approval)
    assert not any("phases.0.exercises.0" in reason for reason in decision.reasons)
    [row] = [r for r in deliverable_exercises(approved, approval) if r["claim_path"] == "phases.0.exercises.0"]
    assert not row["video"]


def test_the_doctor_may_answer_by_confirming_a_video(hooks):
    artifact = _artifact(hooks, [None, "BENCH-EX-0000"])
    approved, approval = approve(
        artifact,
        doctor_id=7,
        approved_at=WHEN,
        media_confirmations={"phases.0.exercises.0": "confirmed-asset:asset-1"},
    )
    assert may_deliver(approved, approval).permitted is True
    # D-21: a bare address names no confirmed asset.
    approved, approval = approve(
        artifact,
        doctor_id=7,
        approved_at=WHEN,
        media_confirmations={"phases.0.exercises.0": "https://clinic.invalid/demo.mp4"},
    )
    assert may_deliver(approved, approval).permitted is False


def test_the_doctor_may_answer_by_accepting_the_absence(hooks):
    artifact = _artifact(hooks, [None, "BENCH-EX-0000"])
    approved, approval = approve(
        artifact,
        doctor_id=7,
        approved_at=WHEN,
        media_confirmations={"phases.0.exercises.0": "accepted-without-video"},
    )
    assert may_deliver(approved, approval).permitted is True


def test_a_registry_video_needs_no_confirmation(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    assert unresolved_media_questions(artifact) == ()
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)
    assert may_deliver(approved, approval).permitted is True


def test_a_movement_needing_no_demonstration_needs_no_confirmation(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0003"])
    assert unresolved_media_questions(artifact) == ()
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)
    assert may_deliver(approved, approval).permitted is True


# ── what the patient actually sees ────────────────────────────────────────


def test_the_delivery_view_says_why_a_video_is_absent(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000", "BENCH-EX-0003", None])
    rows = deliverable_exercises(artifact)
    # The reviewed row has no server-admitted managed object here, so it is not
    # delivered with its catalogue URL (P3 native gateway root); it says why.
    assert [row["media_state"] for row in rows] == ["DOCTOR_MAY_ADD", "NOT_REQUIRED", "DOCTOR_MAY_ADD"]
    assert rows[0]["video"] is None and rows[0]["media_reason"]
    assert rows[1]["video"] is None and rows[1]["media_reason"]
    assert rows[2]["video"] is None and rows[2]["media_reason"]
    assert all(row["dosage"] for row in rows), "a patient needs the dose, not just the name"


# ── the doctor edits, which is the point of the review ────────────────────


def test_an_edit_is_attributed_and_re_signed(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    edited = apply_doctor_edit(
        artifact,
        doctor_id=7,
        at=WHEN,
        edits=[
            {
                "path": "plan.phases.0.exercises.0.reps",
                "value": 8,
                "note": "reduced for pain at the end of range",
            }
        ],
        resign=artifact_signature,
    )
    assert edited["plan"]["phases"][0]["exercises"][0]["reps"] == 8
    log = edited["doctor_edits"]
    assert len(log) == 1
    assert log[0]["doctor_id"] == 7
    assert log[0]["was"] == 10 and log[0]["now"] == 8
    assert log[0]["note"]
    assert edited["artifact_signature"] != artifact["artifact_signature"]


def test_an_edit_undoes_an_earlier_approval(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    approved, approval = approve(artifact, doctor_id=7, approved_at=WHEN)
    assert may_deliver(approved, approval).permitted is True

    edited = apply_doctor_edit(
        approved,
        doctor_id=7,
        at=WHEN,
        edits=[{"path": "plan.phases.0.goal", "value": "walk to the shop and back"}],
        resign=artifact_signature,
    )
    assert edited["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    assert "approved_by" not in edited
    decision = may_deliver(edited, approval)
    assert decision.permitted is False
    assert any("different artifact" in reason for reason in decision.reasons)


def test_re_approval_after_an_edit_delivers(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    edited = apply_doctor_edit(
        artifact,
        doctor_id=7,
        at=WHEN,
        edits=[{"path": "plan.reassessment.0", "value": "recheck knee flexion at the next visit"}],
        resign=artifact_signature,
    )
    re_approved, re_approval = approve(edited, doctor_id=7, approved_at=WHEN)
    assert may_deliver(re_approved, re_approval).permitted is True


def test_an_edit_that_names_no_path_is_refused(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    with pytest.raises(ValueError):
        apply_doctor_edit(
            artifact, doctor_id=7, at=WHEN, edits=[{"value": 1}], resign=artifact_signature
        )


def test_the_edit_log_accumulates_rather_than_replacing(hooks):
    artifact = _artifact(hooks, ["BENCH-EX-0000"])
    once = apply_doctor_edit(
        artifact,
        doctor_id=7,
        at=WHEN,
        edits=[{"path": "plan.phases.0.goal", "value": "first"}],
        resign=artifact_signature,
    )
    twice = apply_doctor_edit(
        once,
        doctor_id=9,
        at=WHEN,
        edits=[{"path": "plan.phases.0.goal", "value": "second"}],
        resign=artifact_signature,
    )
    assert [entry["doctor_id"] for entry in twice["doctor_edits"]] == [7, 9]
    assert twice["doctor_edits"][1]["was"] == "first"
