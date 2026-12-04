"""NC-3 and NC-5: the timeline is grounded once and never fatal; registry dose
support is the server's, not the author's.

Measured on staging (61 author responses since 2026-09-29 04:00 UTC): the
author wrote 241 duration statements (3.95 per plan, 8.5% of its output) that
restate one evidence fact four times, and 183 REGISTRY statements on
registry-bound exercises (5.5% of its output; 155 of 155 bound exercises had
one) that restate the registry row the server itself supplied. Thirteen jobs
failed "plan.phases.0 states no length the schedule can use" because a refused
or unrepaired duration was pruned.

The contract these tests hold:
- the author grounds the programme length ONCE, at
  `plan_metadata.total_duration_weeks`;
- `plan_metadata.total_duration_days` and each phase's `duration_days` are
  DERIVED_STRUCTURE the server computes (`derive_timeline`) and never asks the
  verifier about; the phase `duration` prose is the reader's label for that
  structure;
- a refused or unrepaired timeline claim is delivered with its authored value
  kept and marked awaiting the doctor's confirmation; approval refuses until the
  doctor confirms; the job never fails on it;
- the REGISTRY support row for a registry-bound exercise is built by the server
  from the row and the prescribed dose.

Offline bench only: no provider, PubMed or database call.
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
)
from app.features.plan_generation.application.candidate_pipeline import (
    TIMELINE_CLAIM_PATH,
    consequential_plan_leaves,
    derive_timeline,
    registry_support_statements,
)
from app.features.plan_generation.application.llm_functions import (
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT as PROMPT,
)
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from tests.bench import candidate_hooks
from tests.bench.fixtures import bench_pool
from tests.unit.test_a_plan_without_exercises_is_never_approved import _ack, _complete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _Repo,
    _Writer,
    _decision,
)
from tests.unit.test_candidate_final_plan_contract import run

DERIVED_PATHS = ("phases.0.duration", "phases.0.duration_days", "plan_metadata.total_duration_days")


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


# ── derivation ──


def test_a_single_phase_takes_its_days_from_the_grounded_total():
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0001"])
    assert plan["plan_metadata"]["total_duration_weeks"] == 8
    plan["phases"][0]["duration_days"] = 1  # an authored number that disagrees with the total
    derived, record = derive_timeline(plan)
    assert derived["plan_metadata"]["total_duration_days"] == 56
    assert derived["phases"][0]["duration_days"] == 56
    assert record["claim_path"] == TIMELINE_CLAIM_PATH == "plan_metadata.total_duration_weeks"
    assert record["derived"]["plan_metadata.total_duration_days"] == "server:total-days-from-weeks"
    assert record["derived"]["phases.0.duration_days"] == "server:single-phase-days-from-total"
    # Ledger OM-78: the disagreeing authored number is kept and reported.
    assert record["authored"] == {"phases.0.duration_days": 1}
    assert record["problems"] == ["PHASE_SPLIT_DOES_NOT_MATCH_TOTAL"]
    assert plan["phases"][0]["duration_days"] == 1, "the caller's plan is not mutated"


def test_a_multi_phase_split_is_kept_and_checked_against_the_total():
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0001"])
    plan["plan_metadata"]["total_duration_weeks"] = 4
    second = deepcopy(plan["phases"][0])
    second["phase_number"] = 2
    plan["phases"][0].update(duration="Weeks 1-2", duration_days=14)
    second.update(duration="Weeks 3-4", duration_days=14)
    plan["phases"].append(second)
    derived, record = derive_timeline(plan)
    assert [p["duration_days"] for p in derived["phases"]] == [14, 14]
    assert derived["plan_metadata"]["total_duration_days"] == 28
    assert record["problems"] == []
    plan["phases"][1]["duration_days"] = 7
    derived, record = derive_timeline(plan)
    assert [p["duration_days"] for p in derived["phases"]] == [14, 7], "authored numbers are kept"
    assert "PHASE_SPLIT_DOES_NOT_MATCH_TOTAL" in record["problems"]


def test_derived_timeline_fields_are_structure_not_verification_questions():
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0001"])
    leaves = consequential_plan_leaves(plan)
    assert TIMELINE_CLAIM_PATH in leaves
    for path in DERIVED_PATHS:
        assert path not in leaves, path


def test_the_author_grounds_the_timeline_once():
    assert "one supporting statement" in PROMPT and "plan_metadata.total_duration_weeks" in PROMPT
    assert "For every phases.<index>.duration, phases.<index>.duration_days" not in PROMPT
    assert "do not write a statement" in PROMPT.lower() and "registry" in PROMPT.lower()


# ── a refused timeline is the doctor's to confirm, never the job's to lose ──


def _refuse_timeline(verdict="INSUFFICIENT_INFORMATION", repairable=False):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == TIMELINE_CLAIM_PATH:
                row.update(
                    verdict=verdict,
                    repairable=repairable,
                    reason_codes=["POPULATION_APPLICABILITY_UNCERTAIN"],
                    repair_instruction="",
                )
        return value

    return verify


def test_a_refused_timeline_claim_is_delivered_awaiting_the_doctor():
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _refuse_timeline()})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(provider.calls) == 3
    plan = outcome.artifact["plan"]
    assert plan["plan_metadata"]["total_duration_weeks"] == 8, "the authored value is kept"
    assert plan["plan_metadata"]["total_duration_days"] == 56
    assert plan["phases"][0]["duration_days"] == 56
    timeline = outcome.artifact["timeline"]
    assert timeline["state"] == "AWAITING_DOCTOR"
    assert timeline["reasons"][TIMELINE_CLAIM_PATH] == "verify:INSUFFICIENT_INFORMATION"
    assert set(DERIVED_PATHS) <= set(timeline["paths"])
    assert TIMELINE_CLAIM_PATH not in outcome.withheld_paths, "kept, not withheld"
    assert TIMELINE_CLAIM_PATH not in outcome.withheld_reasons
    assert any(f.get("kind") == "timeline_awaiting_doctor" for f in outcome.findings), outcome.findings


def test_a_verified_timeline_is_recorded_as_verified():
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    assert outcome.disposition == "PROCEED"
    timeline = outcome.artifact["timeline"]
    assert timeline["state"] == "VERIFIED"
    assert timeline["derived"]["phases.0.duration_days"] == "server:single-phase-days-from-total"


# ── the doctor confirms; approval waits for it ──


class _EditRepo(_Repo):
    def __init__(self, result, edit_count=2):
        from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
        super().__init__(current_presentations(result), edit_count)

    """The approval double, with the revision moved the way the real repo moves it."""

    async def update_result(
        self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True
    ):
        self.updated = result
        self.rec = replace(
            self.rec, result=result, edit_count=self.rec.edit_count + (1 if counts_as_edit else 0)
        )
        return self.rec.edit_count


def _edit(edited: dict, repo: _Repo) -> ApprovalDecision:
    return ApprovalDecision(
        job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.EDIT, note="edit",
        edited_result=edited, edited_language="en", expected_master_revision=_decision(repo).expected_master_revision, expected_edit_count=repo.rec.edit_count,
    )


def _awaiting_plan() -> dict:
    """A complete three-layer result whose timeline the verifier did not accept."""
    fixture = _complete()
    plan = candidate_hooks.delivered_plan(["EX-1"])
    plan["plan_metadata"].update(fixture["plan_metadata"], total_duration_weeks=6, total_duration_days=42)
    plan["phases"][0].update(
        phase_name="Early", goal="Reduce pain", duration="Weeks 1-6", duration_days=42,
        exercises=deepcopy(fixture["phases"][0]["exercises"]),
    )
    for key in ("safety_alerts",):
        plan[key] = deepcopy(fixture[key])
    plan["__meta"] = deepcopy(fixture["__meta"])
    plan["__meta"]["artifact"] = {
        "timeline": {
            "claim_path": TIMELINE_CLAIM_PATH,
            "state": "AWAITING_DOCTOR",
            "paths": [TIMELINE_CLAIM_PATH, "plan_metadata.total_duration_days", "phases.0.duration", "phases.0.duration_days"],
            "reasons": {TIMELINE_CLAIM_PATH: "verify:INSUFFICIENT_INFORMATION"},
            "derived": {"plan_metadata.total_duration_days": "server:total-days-from-weeks"},
        }
    }
    return plan


def test_an_unconfirmed_timeline_is_confirmed_by_approving_the_plan():
    """REWRITTEN 2026-10-11 (root G-B, owner rule: timeline -> editable duration
    confirmed by approving). The programme length the verifier did not accept is
    shown as an editable field (review queue `timeline`, gate editable_field);
    approving the plan as shown confirms it. TIMELINE_UNCONFIRMED refused staging
    hip 092c21f0 and stroke bdd24020."""
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    repo, writer = _EditRepo(_awaiting_plan()), _Writer()
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack())
        )
    )
    assert out.status == "approved" and writer.written is not None


def test_the_doctors_confirmation_is_recorded_and_unlocks_approval():
    repo, writer = _EditRepo(_awaiting_plan()), _Writer()
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["plan_metadata"]["total_duration_weeks"] = 8
    edited["plan_metadata"]["timeline_confirmed"] = True
    out = asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    stored = repo.updated
    confirmation = stored["__meta"]["timeline_confirmation"]
    assert confirmation["state"] == "CONFIRMED"
    assert confirmation["revision"] == out.edit_count and confirmation["doctor_id"] == 1
    assert stored["plan_metadata"]["total_duration_days"] == 56, "days follow the confirmed weeks"
    assert stored["phases"][0]["duration_days"] == 56
    assert stored["__meta"]["artifact"]["timeline"]["state"] == "AWAITING_DOCTOR", "the signed record is untouched"
    # Explicit presentation prerequisite for a manually assembled approval fixture.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    result = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack())
        )
    )
    assert result.status == "approved" and writer.written is not None


def test_an_edit_without_the_flag_does_not_confirm():
    repo = _EditRepo(_awaiting_plan())
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["phases"][0]["duration_days"] = 21
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert "timeline_confirmation" not in repo.updated["__meta"]


# ── registry support is the server's ──


def test_registry_support_is_built_from_the_row_and_the_prescribed_dose():
    row = replace(bench_pool(1)[0], default_frequency="alpha", dosage_ranges={
        "sets_min": 1, "sets_max": 3, "reps_min": 5, "reps_max": 15,
        "days_min": 1, "days_max": 1,
    })
    plan = candidate_hooks.delivered_plan([row.exercise_id])
    plan["phases"][0]["exercises"][0].update(sets=3, reps=10)
    rows = registry_support_statements(plan, {row.exercise_id: row})
    assert len(rows) == 1
    statement = rows[0]
    assert statement["claim_path"] == "phases.0.exercises.0"
    assert statement["provenance"] == {"channel": "REGISTRY", "registry_id": row.exercise_id}
    assert statement["support_state"] == "SUPPORTED" and statement["server_built"] is True
    assert "within the registry range" in statement["text"]
    plan["phases"][0]["exercises"][0]["reps"] = 25
    out_of_range = registry_support_statements(plan, {row.exercise_id: row})[0]["text"]
    assert "outside the registry range" in out_of_range and "reps 25 > 15" in out_of_range


def test_the_verifier_receives_the_servers_registry_support_on_the_exercise_leaf():
    seen: list[dict] = []

    def verify(req, value):
        seen.extend(json.loads(req.user_message)["claims"])
        return candidate_hooks.verify(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": verify})
    assert outcome.disposition == "PROCEED"
    leaf = next(c for c in seen if c["claim_path"] == "phases.0.exercises.0")
    registry_rows = [
        s for s in leaf["support"] if (s.get("provenance") or {}).get("channel") == "REGISTRY"
    ]
    assert registry_rows, leaf["support"]
    assert any("registry" in str(s.get("text")).lower() for s in registry_rows)


# ── live shapes from the 6d872c8d concurrency run (no PHI: shape only) ──


def test_the_author_is_told_a_missing_timeline_source_is_never_a_reason_to_abstain():
    """Job f9f63ec8 (uz): layer 2 abstained the whole plan with
    evidence_unavailable because the evidence did not ground the programme or
    its stage lengths. The contract now says the opposite in both places the
    author reads about abstaining."""
    assert "NEVER A REASON TO ABSTAIN" in PROMPT
    assert "is never such a reason" in PROMPT
    assert "retain the existing\ninsufficient-support rules" not in PROMPT


def test_an_author_that_withholds_support_for_the_timeline_delivers_a_plan_awaiting_the_doctor():
    """The shape f9f63ec8 should have taken: the author writes the plan, states
    a proposed length, and marks its timeline statement UNSUPPORTED instead of
    abstaining. The run proceeds; the length waits for the doctor."""

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"] = [
            s for s in value["statements"] if str(s.get("claim_path")) != TIMELINE_CLAIM_PATH
        ]
        value["statements"].append(
            {
                "claim_path": TIMELINE_CLAIM_PATH,
                "text": "The supplied evidence does not establish how long this programme should last; eight weeks is a proposed review period.",
                "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "author:proposed-review-period"},
                "support_state": "UNSUPPORTED",
                "missing_support": ["a source stating the programme length for this condition"],
            }
        )
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == TIMELINE_CLAIM_PATH:
                row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["NO_SOURCE_FOR_DURATION"])
        return value

    outcome, provider = run(
        {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify}
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(provider.calls) == 3
    assert outcome.artifact["plan"]["plan_metadata"]["total_duration_weeks"] == 8
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"


def test_rejected_timeline_and_safety_are_disclosed_without_paid_repair():
    """The three-call contract retains the proposed timeline for doctor review
    and withholds rejected safety text; it cannot silently dispatch repair."""
    rounds = {"n": 0}
    repaired_claims: list[str] = []

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] > 1:
            return value
        for row in value["verdicts"]:
            if row["claim_path"] == TIMELINE_CLAIM_PATH:
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["POPULATION_APPLICABILITY_UNCERTAIN"],
                           repair_instruction="Mark the length as a proposed clinician-confirmed schedule.")
            elif row["claim_path"] == "safety_alerts":
                row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["STOP_ACTION_NOT_ENTAILED"],
                           repair_instruction="Limit this action to supported criteria.")
        return value

    def repair(req, value):
        value = candidate_hooks.repair(req, value)
        patches = []
        repaired_claims.extend(
            str(row.get("claim_path")) for row in json.loads(req.user_message or "{}").get("rejected") or []
        )
        for claim in json.loads(req.user_message or "{}").get("claims") or []:
            if claim["claim_path"] == TIMELINE_CLAIM_PATH:
                patches.append({"claim_path": TIMELINE_CLAIM_PATH, "action": "ABSTAIN",
                                "preserved_reason_codes": ["POPULATION_APPLICABILITY_UNCERTAIN"]})
            else:
                text = str(claim.get("text") or "")
                patches.append({"claim_path": claim["claim_path"], "action": "REPLACE",
                                "plan_value_json": text[len("Plan leaf as authored: "):],
                                "preserved_reason_codes": []})
        value["patches"] = patches
        return value

    outcome, provider = run(
        {**candidate_hooks.HOOKS, "verify_complete_artifact": verify, "repair_rejected_artifact_paths": repair}
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    assert [c.stage for c in provider.calls] == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert not outcome.repaired_paths
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact["plan"]["safety_alerts"] == []
    assert repaired_claims == []
    assert TIMELINE_CLAIM_PATH not in outcome.withheld_paths
    timeline = outcome.artifact["timeline"]
    assert timeline["state"] == "AWAITING_DOCTOR"
    assert TIMELINE_CLAIM_PATH not in repaired_claims, repaired_claims
    assert timeline["reasons"][TIMELINE_CLAIM_PATH] == "verify:UNSUPPORTED"
    assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
