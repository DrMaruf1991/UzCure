"""A-CLIN-2 / P2-T16: approval refuses a plan with no exercise, or a candidate plan
whose required content is still blank, before the approval claim and before any write.

A required prose leaf still in the wrong script after its one repair is delivered
EMPTY with a WRONG_OUTPUT_SCRIPT finding for the doctor to write (P1-T8); a
verification-emptied safety section is the doctor's to write (DOCTOR_COMPLETABLE).
Approving either blank would put an empty field in front of a patient.
"""

import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.domain.findings import finding_id
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _CurrentRepo,
    _Writer,
    _decision,
    _plan,
)

ALERT = {"alert": "Stop if chest pain", "detail": "Any chest pain ends the session."}
C4 = {
    "finding_id": "c4abc",
    "code": "CLAIM_UNVERIFIED",
    "claim_path": "phases.0.exercises.0",
    "message_key": "finding.CLAIM_UNVERIFIED",
    "detail": "no source was found",
}


def _complete(plan: dict | None = None) -> dict:
    """A candidate result as the pipeline delivers it: every required leaf written."""
    plan = deepcopy(plan or _plan(video_url="https://v/x.mp4"))
    plan["plan_metadata"] = {**plan.get("plan_metadata", {}), "diagnosis_short": "Knee OA"}
    for phase in plan["phases"]:
        phase.setdefault("goal", "Reduce pain")
    plan["safety_alerts"] = [dict(ALERT)]
    return plan


def _ack(*extra: dict) -> list[dict]:
    fid = finding_id(ALERT["alert"], ALERT["detail"])
    return [{"finding_id": fid, "disposition": "acknowledged"}, *extra]


def _approve(repo, writer, **kw):
    kw.setdefault("expected_edit_count", repo.rec.edit_count)
    kw.setdefault("finding_dispositions", _ack())
    return asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, **kw)))


def test_a_complete_candidate_plan_is_approved():
    repo, writer = _CurrentRepo(_complete()), _Writer()
    out = _approve(repo, writer)
    assert out.status == "approved" and writer.written is not None


@pytest.mark.parametrize(
    "phases", [[], [{"phase_name": "Early", "goal": "Reduce pain", "exercises": []}]]
)
def test_a_plan_with_no_exercise_is_refused_before_claim_or_write(phases):
    plan = _complete()
    plan["phases"] = phases
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match="no exercise"):
        _approve(repo, writer)
    assert not repo.claimed and repo.updated is None and writer.written is None


def test_a_legacy_plan_with_no_exercise_is_refused_too():
    plan = _complete()
    plan.pop("__meta")  # an incumbent result carries no three-layer identity
    plan["phases"] = [{"phase_name": "Early", "exercises": []}]
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match="no exercise"):
        _approve(repo, writer)
    assert not repo.claimed and writer.written is None


@pytest.mark.parametrize(
    ("blank", "path"),
    [
        (lambda p: p["phases"][0].__setitem__("phase_name", " "), "phases.0.phase_name"),
        (lambda p: p["phases"][0].__setitem__("goal", ""), "phases.0.goal"),
        (
            lambda p: p["plan_metadata"].__setitem__("diagnosis_short", ""),
            "plan_metadata.diagnosis_short",
        ),
        (lambda p: p.__setitem__("safety_alerts", []), "safety_alerts"),
    ],
)
def test_a_candidate_plan_with_a_blank_required_leaf_is_refused_by_path(blank, path):
    plan = _complete()
    blank(plan)
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable) as caught:
        _approve(repo, writer)
    message = str(caught.value)
    assert path in message
    # Paths only: the refusal never repeats the plan's clinical text.
    assert "Knee OA" not in message and "Reduce pain" not in message
    assert not repo.claimed and repo.updated is None and writer.written is None


def test_a_legacy_plan_is_held_to_the_same_leaf_rule():
    """OP-4: the producer label no longer exempts a plan from the required-leaf
    gate. A patient's phase with no goal is blank whoever wrote it; only the
    doctor-completable sections stay a three-layer requirement."""
    plan = _complete()
    plan.pop("__meta")
    plan["phases"][0]["exercises"][0].pop("video_url", None)
    plan["phases"][0]["goal"] = ""
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match=r"phases\.0\.goal"):
        _approve(repo, writer)
    assert writer.written is None


def test_a_script_withheld_leaf_blocks_approval_until_the_doctor_writes_it():
    plan = _complete()
    plan["phases"][0]["goal"] = ""
    plan["findings"] = [
        {
            "finding_id": "fscript",
            "code": "WRONG_OUTPUT_SCRIPT",
            "claim_path": "phases.0.goal",
            "message_key": "finding.WRONG_OUTPUT_SCRIPT",
            "detail": "",
        }
    ]
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match=r"phases\.0\.goal"):
        _approve(repo, writer)
    assert writer.written is None

    # The doctor writes the field and saves: the edit route stores the new
    # result and moves the revision (EditPlanUseCase has its own tests; this
    # minimal fixture is not a full GeneratedPlan).
    edited = deepcopy(plan)
    edited["phases"][0]["goal"] = "Walk without pain"
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    # This manually assembled fixture supplies presentation prerequisites explicitly.
    repo.rec = replace(repo.rec, result=current_presentations(edited), edit_count=repo.rec.edit_count + 1)

    out = _approve(repo, writer)
    assert out.status == "approved"
    assert writer.written["phases"][0]["goal"] == "Walk without pain"


def test_a_disposition_for_a_verification_finding_is_accepted_and_recorded():
    plan = _complete()
    plan["findings"] = [dict(C4)]
    repo, writer = _CurrentRepo(plan), _Writer()
    _approve(
        repo,
        writer,
        finding_dispositions=_ack(
            {"finding_id": "c4abc", "disposition": "acknowledged", "note": "checked"}
        ),
    )
    record = writer.written["__meta"]["finding_dispositions"]
    by_id = {row["finding_id"]: row for row in record}
    assert set(by_id) == {_ack()[0]["finding_id"], "c4abc"}
    assert by_id["c4abc"]["disposition"] == "acknowledged"
    assert by_id["c4abc"]["note"] == "checked"


def test_a_stop_on_a_verification_finding_refuses_approval():
    plan = _complete()
    plan["findings"] = [dict(C4)]
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match="Stop"):
        _approve(
            repo,
            writer,
            finding_dispositions=_ack({"finding_id": "c4abc", "disposition": "stopped"}),
        )
    assert not repo.claimed and writer.written is None


def test_a_disposition_for_a_finding_that_is_not_in_the_plan_is_still_refused():
    repo, writer = _CurrentRepo(_complete()), _Writer()
    with pytest.raises(JobNotApprovable, match="not in this plan"):
        _approve(
            repo,
            writer,
            finding_dispositions=_ack({"finding_id": "c4abc", "disposition": "acknowledged"}),
        )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en", "Rehabilitation Plan"),
        ("ru", "План реабилитации"),
        ("uz", "Reabilitatsiya rejasi"),
        ("uz-cyrl", "Реабилитация режаси"),
    ],
)
def test_a_blank_diagnosis_is_named_in_the_plan_language(language, expected):
    from app.features.plan_generation.infrastructure.plan_writer import diagnosis_or_fallback

    assert diagnosis_or_fallback("", language) == expected
    assert diagnosis_or_fallback("  Knee OA ", language) == "Knee OA"
