"""ONE delivery path: a plan VERIFY partly refused is delivered by the same pipeline as any plan (R-W7-1).

Staging 3ca82bca (engine 1996918, en; VERIFY response read 2026-10-14, codes only): VERIFY CONTRADICTED five phase
texts (ACTIVATION_GATE_AS_PHASE) and found four registry exercises INSUFFICIENT_INFORMATION. The withheld
`phases.1.goal` was graded "structural" by the deliverable check, although approval already treats a blank phase goal
as the doctor's to write (`_blank_required_leaves`). The run then left the pipeline for a SECOND delivery mechanism
(the d18 remainder: partial_delivery.verified_remainder + doctor_draft) that rebuilds the artifact with media,
exercise drafts, medicines, statements, verdicts and doctor proposals set empty: the doctor lost the library videos
and the drafted exercises.

Invariant: whatever VERIFY refuses is withheld and named on the ONE path; nothing else is lost; approval refuses a
blank required text exactly as before. And (Fable audit 10, F10-1): every exercise draft is keyed by the path the
doctor reads, so approval's draft gate sees each one. Offline bench only.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    EXERCISES,
    _three_registry_exercises,
)
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _verify(contradicted, insufficient):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] in contradicted:
                row.update(verdict="CONTRADICTED", repairable=True, reason_codes=["ACTIVATION_GATE_AS_PHASE"])
            elif row["claim_path"] in insufficient:
                row.update(verdict="INSUFFICIENT_INFORMATION", repairable=True,
                           reason_codes=["PHASE_APPLICABILITY_UNKNOWN"])
        return value
    return verify


def test_a_contradicted_phase_goal_is_withheld_on_the_one_path_and_nothing_else_is_lost():
    from app.features.plan_generation.application.approval_use_case import _blank_required_leaves

    outcome, provider = run({**candidate_hooks.HOOKS,
                             "author_grounded_rehabilitation_plan": _three_registry_exercises,
                             "verify_complete_artifact": _verify({"phases.0.goal"}, set(EXERCISES))})
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    artifact = outcome.artifact
    assert artifact.get("delivery") != "DOCTOR_DRAFT", artifact.get("draft")
    assert outcome.disposition == "PROCEED", outcome.failure
    body = artifact["plan"]
    # The refused text is never delivered; it is named, and approval waits for the doctor's.
    assert body["phases"][0]["goal"] == ""
    assert "phases.0.goal" in outcome.withheld_paths
    assert any("phases.0.goal" in (f.get("paths") or []) for f in outcome.findings)
    assert "phases.0.goal" in _blank_required_leaves(body)
    # Nothing else is lost: the drafted registry exercises and their media states.
    exercises = body["phases"][0]["exercises"]
    assert len(exercises) == 3 and all(e.get("media_state") for e in exercises)
    assert set(artifact["exercise_drafts"]) == set(EXERCISES)
    assert sorted(b["claim_path"] for b in artifact["media_bindings"]) == sorted(EXERCISES)


def test_every_exercise_draft_is_keyed_by_the_path_the_doctor_reads():
    """F10-1: a removed exercise before a draft moves the draft; its key must move with it."""
    from app.features.plan_generation.application.approval_use_case import (
        exercise_drafts,
        exercise_drafts_awaiting_doctor,
    )

    outcome, _ = run({**candidate_hooks.HOOKS,
                      "author_grounded_rehabilitation_plan": _three_registry_exercises,
                      "verify_complete_artifact": _contradict_first_draft_rest()})
    artifact = outcome.artifact
    body = artifact["plan"]
    delivered = {f"phases.0.exercises.{i}": e for i, e in enumerate(body["phases"][0]["exercises"])}
    assert len(delivered) == 2, "the contradicted first exercise is removed, the two drafts stay"
    drafts = artifact["exercise_drafts"]
    assert set(drafts) == set(delivered), (sorted(drafts), sorted(delivered))
    for path, info in drafts.items():
        assert delivered[path]["exercise_id"] == info["registry_id"]
    result = {**body, "__meta": {"artifact": artifact}}
    assert set(exercise_drafts(result)) == set(delivered)
    assert set(exercise_drafts_awaiting_doctor(result)) == set(delivered)


def _contradict_first_draft_rest():
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="CONTRADICTED", repairable=False, reason_codes=["CONTRADICTS_CASE"])
            elif row["claim_path"] in {"phases.0.exercises.1", "phases.0.exercises.2"}:
                row.update(verdict="INSUFFICIENT_INFORMATION", repairable=True,
                           reason_codes=["PHASE_APPLICABILITY_UNKNOWN"])
        return value
    return verify
