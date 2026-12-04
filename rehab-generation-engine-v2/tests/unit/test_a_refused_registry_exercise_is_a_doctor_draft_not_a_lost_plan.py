"""A registry-bound exercise the verifier cannot support is the doctor's to
confirm, never a reason to lose the plan; a refuted one is still removed.

Staging, backend bdc0f7c7, 2026-09-29 (decrypted through the ORM):

- Job 00bdaa68 (uz-cyrl, knee osteoarthritis): three registry exercises
  (OA_AEROBIC_WALKING_001, OA_KNEE_QUAD_STRENGTH_001, TKA_SIT_TO_STAND_001),
  every dose inside the registry range (the server's own REGISTRY support row
  said so). The verifier refused all three ONLY for the author's added safety
  prose ("stop if pain > 3/10", chest-pain and dizziness stop lines:
  UNSUPPORTED_NUMERIC_SAFETY_THRESHOLD). The repair rewrote the objects and
  kept "do not perform with new swelling" and "agree with the physician before
  progressing"; the recheck refused again (PARTIALLY_SUPPORTED_BY_REGISTRY,
  SAFETY_CRITERION_NOT_ENTAILED) and its own instruction read "Registry dosing
  and walking instructions may remain. Remove or source the added
  requirements". The server withheld the three whole exercises, the phase
  emptied, and the job failed claim_unverified.
- Job f877d26c (en, severe TBI, 786 words): the one exercise
  (ADL_DRESSING_001, dose within range) got INSUFFICIENT_INFORMATION
  (REGISTRY_CLINICAL_PHASE_APPLICABILITY_NOT_ESTABLISHED), was classed
  irreversible, the repair was skipped and the job failed; the author's
  timeline statement was support_state UNSUPPORTED (as the prompt asks) but
  the run recorded it as admission:AUTHOR_WITHHELD and the timeline as
  VERIFIED.

The root is granularity: the exercise is one leaf, so a refusal of the
author's advisory prose costs the exercise whose identity and dose the
registry itself supports. The contract now: for an exercise bound to a
registry row with an in-range dose, an UNSUPPORTED / INSUFFICIENT_INFORMATION
/ unanswered verdict withholds the author's advisory prose (notes, monitoring,
progression, regression, contraindications, precautions, pain threshold) and
keeps the exercise as a DRAFT the doctor must confirm before approval.
CONTRADICTED, PATIENT_FACT_MISMATCH, REGISTRY_MISMATCH, POLICY_VIOLATION and
NOT_APPLICABLE still remove it, and a model-authored exercise (no registry
row) is withheld exactly as before. Offline bench only.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    EditPlanUseCase,
    exercise_drafts_awaiting_doctor,
)
from app.core.exercise_locale import stored_instruction
from app.features.plan_generation.application.candidate_pipeline import (
    EXERCISE_DRAFT_WITHHELD_FIELDS,
    TIMELINE_CLAIM_PATH,
    bind_media,
    draft_exercise,
)
from tests.bench.fixtures import bench_pool
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from tests.bench import candidate_hooks
from tests.unit.test_a_plan_without_exercises_is_never_approved import _ack, _complete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _Repo, _Writer, _decision
from tests.unit.test_candidate_final_plan_contract import run

SAFETY_CODES = ["UNSUPPORTED_NUMERIC_SAFETY_THRESHOLD", "SAFETY_CRITERION_NOT_ENTAILED"]
EXERCISES = ("phases.0.exercises.0", "phases.0.exercises.1", "phases.0.exercises.2")


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _three_registry_exercises(req, value):
    """The 00bdaa68 shape: three registry-bound exercises with author safety prose."""
    value = candidate_hooks.author(req, value)
    ids = candidate_hooks._ids(candidate_hooks._prompt(req), r"BENCH-EX-\d{4}")[:3]
    assert len(ids) == 3
    value["plan"] = candidate_hooks.delivered_plan(ids)
    for index, exercise in enumerate(value["plan"]["phases"][0]["exercises"]):
        exercise.update(
            sets=3, reps=10, stop_if_pain_exceeds=3,
            precautions="Stop walking if right knee pain exceeds 3/10.",
            contraindications="Do not perform with new chest pain, dyspnoea or new knee swelling.",
            notes=f"author note {index}", monitoring="Watch right knee pain.",
            progression="Agree with the physician before progressing.",
            regression="Stop for symptom worsening.",
        )
    value["statements"] = [s for s in value["statements"] if not str(s.get("claim_path")).startswith("phases.0.exercises")]
    return value


def _refuse_exercises(verdict="UNSUPPORTED", repairable=True, rounds_refusing=2):
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] > rounds_refusing:
            return value
        for row in value["verdicts"]:
            if row["claim_path"] in EXERCISES:
                row.update(verdict=verdict, repairable=repairable, reason_codes=list(SAFETY_CODES),
                           repair_instruction="Remove the fixed pain threshold unless supported." if repairable else "")
        return value

    return verify


def _echo_replace(req, value):
    value = candidate_hooks.repair(req, value)
    patches = []
    for claim in json.loads(req.user_message or "{}").get("claims") or []:
        text = str(claim.get("text") or "")
        if text.startswith("Plan leaf as authored: "):
            patches.append({"claim_path": claim["claim_path"], "action": "REPLACE",
                            "plan_value_json": text[len("Plan leaf as authored: "):], "preserved_reason_codes": []})
    value["patches"] = patches
    return value


# ── the pure rule ──


def test_a_draft_keeps_identity_and_dose_and_blanks_the_authors_advisory_prose():
    exercise = {"name": "Walk", "exercise_id": "OA_1", "sets": 1, "duration_minutes": 30, "days_per_week": 5,
                "frequency": "5 days a week", "intensity": "moderate", "laterality": "bilateral",
                "stop_if_pain_exceeds": 3, "precautions": "stop above 3/10", "contraindications": "chest pain",
                "notes": "n", "monitoring": "m", "progression": "p", "regression": "r", "instructions": "author text"}
    drafted = draft_exercise(exercise)
    for key in ("name", "exercise_id", "sets", "duration_minutes", "days_per_week", "frequency", "intensity", "laterality"):
        assert drafted[key] == exercise[key]
    for key in EXERCISE_DRAFT_WITHHELD_FIELDS:
        assert drafted.get(key) in ("", None), key
    assert exercise["precautions"] == "stop above 3/10", "the caller's object is not mutated"


# ── 00bdaa68: refused twice for advisory prose, delivered as three drafts ──


def test_three_registry_exercises_refused_for_safety_prose_are_delivered_as_drafts():
    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _three_registry_exercises,
                             "verify_complete_artifact": _refuse_exercises(), "repair_rejected_artifact_paths": _echo_replace})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert [c.stage for c in provider.calls] == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 3, "the exercises the registry supports are kept"
    for exercise in exercises:
        assert exercise["sets"] == 3 and exercise["reps"] == 10 and exercise.get("exercise_id")
        # Fable C41 F2: the author's safety prose stays with a draft
        assert exercise.get("precautions") and exercise.get("contraindications")
        assert exercise.get("stop_if_pain_exceeds") == 3
    drafts = outcome.artifact["exercise_drafts"]
    assert set(drafts) == set(EXERCISES)
    assert drafts["phases.0.exercises.0"]["reason"] == "verify:UNSUPPORTED"
    assert set(drafts["phases.0.exercises.0"]["withheld_fields"]) >= {"notes", "progression", "regression"}
    assert not set(drafts["phases.0.exercises.0"]["withheld_fields"]) & {"precautions", "contraindications", "stop_if_pain_exceeds", "monitoring"}
    assert not (set(EXERCISES) & set(outcome.withheld_paths))
    assert any(f.get("kind") == "exercise_awaiting_doctor" for f in outcome.findings), outcome.findings


# ── f877d26c: one exercise, INSUFFICIENT_INFORMATION, author-unsupported timeline ──


def test_a_single_insufficient_registry_exercise_is_a_draft_without_a_fourth_call():
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"] = [s for s in value["statements"] if str(s.get("claim_path")) != TIMELINE_CLAIM_PATH]
        value["statements"].append({
            "claim_path": TIMELINE_CLAIM_PATH,
            "text": "A one-week review period is proposed; the evidence does not establish the length.",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": candidate_hooks._supplied_ids(req)[0]},
            "support_state": "UNSUPPORTED",
            "missing_support": ["an applicable intervention duration"],
        })
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="INSUFFICIENT_INFORMATION", repairable=True,
                           reason_codes=["REGISTRY_CLINICAL_PHASE_APPLICABILITY_NOT_ESTABLISHED"],
                           repair_instruction="Document the applicable registry stage.")
            elif row["claim_path"] == "safety_alerts":
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NO_RETRIEVED_EVIDENCE"],
                           repair_instruction="Limit the action to stopping and requesting assessment.")
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
                             "verify_complete_artifact": verify, "repair_rejected_artifact_paths": _echo_replace})
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert gate["decision"] == "skipped", gate
    assert len(provider.calls) == 3
    assert outcome.artifact["plan"]["safety_alerts"] == []
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact["plan"]["phases"][0]["exercises"], "the only exercise is kept as a draft"
    assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
    assert outcome.artifact["exercise_drafts"]["phases.0.exercises.0"]["reason"] == "verify:INSUFFICIENT_INFORMATION"
    timeline = outcome.artifact["timeline"]
    assert timeline["state"] == "AWAITING_DOCTOR"
    assert timeline["reasons"][TIMELINE_CLAIM_PATH] == "author:UNSUPPORTED"
    assert TIMELINE_CLAIM_PATH not in outcome.withheld_reasons


# ── 1381f597 / aa9592cf: a draft keeps the registry's own instruction ──


def test_a_draft_keeps_the_registry_instruction_and_the_final_bind_sees_no_change():
    """Regression from 6bff407f: `instructions` joined the withheld fields, the
    draft blanked the registry's stored text, the final bind_media restored it
    and recorded the restoration as a rebind, and the tripwire failed the job
    REGISTRY_BINDING_MISSING ("Canonical clinical text changed after
    independent verification"): 2 of 2 draft jobs on staging since 12:46Z,
    0 non-draft jobs. The bench rows carried no instructions, so no test saw it."""
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _three_registry_exercises,
                      "verify_complete_artifact": _refuse_exercises(), "repair_rejected_artifact_paths": _echo_replace})
    assert outcome.disposition == "PROCEED", outcome.findings
    rows = {row.exercise_id: row for row in bench_pool(24)}
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 3
    for path, exercise in zip(EXERCISES, exercises):
        stored = stored_instruction(rows[exercise["exercise_id"]].instructions, "en")
        assert stored, "the bench row stores an instruction, like the real catalogue"
        assert exercise["instructions"] == stored
        assert "instructions" not in outcome.artifact["exercise_drafts"][path]["withheld_fields"]
    assert not any(f.get("kind") == "registry_binding_missing" for f in outcome.findings)


def test_binding_a_draft_of_a_bound_exercise_rebinds_nothing():
    """The pure rule: refilling an empty field with the stored text is not a change."""
    row = bench_pool(1)[0]
    registry = {row.exercise_id: row}
    plan = {"phases": [{"exercises": [{"exercise_id": row.exercise_id, "name": "walk",
                                        "sets": 3, "reps": 10, "instructions": "author text",
                                        "notes": "n", "precautions": "p"}]}]}
    bound, _, first = bind_media(plan, registry, "en", include_media=False)
    assert [r["was"] for r in first] == ["walk", "author text"], "the author's text WAS replaced"
    exercise = bound["phases"][0]["exercises"][0]
    stored = stored_instruction(row.instructions, "en")
    assert exercise["instructions"] == stored

    drafted = draft_exercise(exercise, registry_instruction=stored)
    assert drafted["instructions"] == stored and drafted["notes"] == "" and drafted["precautions"] == "p"  # Fable C41 F2: safety prose stays
    bound["phases"][0]["exercises"][0] = drafted
    _, _, rebound = bind_media(bound, registry, "en")
    assert rebound == []

    # Even a draft made without the stored text is refilled, not "changed".
    bound["phases"][0]["exercises"][0] = draft_exercise(exercise)
    rebound_plan, _, rebound = bind_media(bound, registry, "en")
    assert rebound == []
    assert rebound_plan["phases"][0]["exercises"][0]["instructions"] == stored


# ── safety is not weakened ──

def _refuted_only_exercise_is_gone(outcome):
    """A refuted or unsupported only exercise is never delivered, not even as a
    draft; its phase is the doctor's to complete (ledger HX L-06), where it
    used to end the run as "not a plan" after every paid call."""
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
    assert "phases.0.exercises.0" in outcome.withheld_paths
    assert "phases.0.exercises.0" not in (outcome.artifact.get("exercise_drafts") or {})
    assert any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings)



@pytest.mark.parametrize("verdict", ["CONTRADICTED", "PATIENT_FACT_MISMATCH", "REGISTRY_MISMATCH", "NOT_APPLICABLE"])
def test_a_refuted_registry_exercise_is_still_removed(verdict):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict=verdict, repairable=False, reason_codes=["WRONG_SIDE"], repair_instruction="")
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    _refuted_only_exercise_is_gone(outcome)


def test_a_model_authored_exercise_without_a_registry_row_is_withheld_as_before():
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = candidate_hooks.delivered_plan([None])
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["NO_SOURCE"], repair_instruction="")
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    _refuted_only_exercise_is_gone(outcome)


def test_an_out_of_range_dose_is_not_a_draft():
    def author(req, value):
        value = _three_registry_exercises(req, value)
        value["plan"]["phases"][0]["exercises"] = value["plan"]["phases"][0]["exercises"][:1]
        value["plan"]["phases"][0]["exercises"][0]["reps"] = 500
        return value

    provider_rows = {}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "phases.0.exercises.0":
                row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["DOSE_OUT_OF_RANGE"], repair_instruction="")
        return value

    from tests.bench import fixtures as bench_fixtures

    original = bench_fixtures.bench_pool

    def ranged_pool(size):
        return [replace(row, dosage_ranges={"reps_min": 5, "reps_max": 15}) for row in original(size)]

    bench_fixtures.bench_pool = ranged_pool
    try:
        outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    finally:
        bench_fixtures.bench_pool = original
    _refuted_only_exercise_is_gone(outcome)


# ── approval waits for the doctor's confirmation of each draft ──


def _plan_with_drafts() -> dict:
    fixture = _complete()
    plan = candidate_hooks.delivered_plan(["EX-1", "EX-2"])
    plan["plan_metadata"].update(fixture["plan_metadata"])
    plan["phases"][0].update(phase_name="Early", goal="Reduce pain")
    for key in ("safety_alerts",):
        plan[key] = deepcopy(fixture[key])
    plan["__meta"] = deepcopy(fixture["__meta"])
    plan["__meta"]["artifact"] = {
        "exercise_drafts": {
            "phases.0.exercises.0": {"reason": "recheck:UNSUPPORTED", "registry_id": "EX-1", "withheld_fields": ["precautions"]},
            "phases.0.exercises.1": {"reason": "verify:INSUFFICIENT_INFORMATION", "registry_id": "EX-2", "withheld_fields": ["notes"]},
        }
    }
    return plan


class _EditRepo(_Repo):
    def __init__(self, result, edit_count=2):
        from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
        super().__init__(current_presentations(result), edit_count)

    async def update_result(self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True):
        self.updated = result
        self.rec = replace(self.rec, result=result, edit_count=self.rec.edit_count + (1 if counts_as_edit else 0))
        return self.rec.edit_count


def _edit(edited, repo):
    return ApprovalDecision(job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.EDIT, note="edit",
                            edited_result=edited, edited_language="en", expected_master_revision=_decision(repo).expected_master_revision, expected_edit_count=repo.rec.edit_count)


def test_unconfirmed_drafts_are_confirmed_by_approving_the_plan():
    """REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are never
    doctor tasks). A draft exercise is editable content shown as a draft; the
    doctor confirms it by approving the plan as shown (or edits, replaces or
    removes it). EXERCISE_DRAFT_UNCONFIRMED refused staging tka 8b29f360."""
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    repo, writer = _EditRepo(_plan_with_drafts()), _Writer()
    assert exercise_drafts_awaiting_doctor(repo.rec.result) == ["phases.0.exercises.0", "phases.0.exercises.1"]
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    out = asyncio.run(ApprovePlanUseCase(repo, writer).execute(
        _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack(),
                  media_accepted_without_video=("phases.0.exercises.0",))))
    assert out.status == "approved" and writer.written is not None


def test_confirming_one_draft_and_removing_the_other_unlocks_approval():
    repo, writer = _EditRepo(_plan_with_drafts()), _Writer()
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    del edited["phases"][0]["exercises"][1]
    edited["plan_metadata"]["confirmed_exercises"] = ["phases.0.exercises.0"]
    out = asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    stored = repo.updated
    confirmation = stored["__meta"]["exercise_confirmations"]["phases.0.exercises.0"]
    assert confirmation["revision"] == out.edit_count and confirmation["doctor_id"] == 1
    assert "confirmed_exercises" not in stored["plan_metadata"]
    assert exercise_drafts_awaiting_doctor(stored) == []
    # Explicit presentation prerequisite for a manually assembled approval fixture.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    result = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack(),
                      media_accepted_without_video=("phases.0.exercises.0",))
        )
    )
    assert result.status == "approved" and writer.written is not None
