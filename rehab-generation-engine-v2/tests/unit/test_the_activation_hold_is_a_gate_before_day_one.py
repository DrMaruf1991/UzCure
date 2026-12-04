"""PH: the activation HOLD is a gate before day 1, never a calendar phase.

SYMPTOM (staging hip 092c21f0, engine 61743d5; probe staging-probes/PH): the
plan is held for activation review (exertional desaturation, symptomatic
orthostatic hypotension). Its phase 1 "Weeks 1-2" holds only bed mobility, its
progression criterion is the clinician's clearance, phase 2's entry criterion
is the same clearance, and walking - which the record documents the patient
doing today (fact-11: 15 m with a frame; fact-05 full weight-bearing as
tolerated) - first appears on day 15. Once the doctor activates the plan, the
patient spends 14 days in bed-only rehabilitation, and nothing says so.

ROOT: the hold had two homes. The server gate (safety_review) holds activation;
the AUTHOR, told only "the server holds the plan until the Doctor clears it",
also wrote the clearance into the phases (baseline 44d9f78), and the phases
Call 1 states (86a4caf PL-2) had no rule that they begin at activation. The
verifier never received the hold, so "acute-policy consistency" had nothing to
check a phase against. No check compared the schedule with what the record
documents the patient doing now.

INVARIANT: phase 1 starts on the day the plan is activated, from the patient's
documented current function. A need grounded in a current functional-status
fact is scheduled from day 1, or the doctor is told the plan defers it
(CURRENT_FUNCTION_DEFERRED). The verifier judges phases against the hold.
"""

from __future__ import annotations

from app.features.plan_generation.application.phase_baseline import (
    CURRENT_FUNCTION_DEFERRED,
    activation_gate_context,
    current_function_schedule,
    deferral_findings,
)
from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import _PubMedTransport, _ledger_schema  # noqa: F401


def _fact(fact_id, category, temporality="current", presence="present"):
    return {"fact_id": fact_id, "category": category, "temporality": temporality, "presence": presence}


# The staging hip shape (092c21f0): needs cite their facts (NEED-1), phases of 14 days.
HIP_FACTS = [_fact("fact-09", "functional_status"), _fact("fact-11", "functional_status"),
             _fact("fact-12", "diagnostic_result"), _fact("fact-30", "functional_status", "historical")]
HIP_NEEDS = [
    {"need_id": "bed_mobility", "query": "bed mobility", "fact_ids": ["fact-09"]},
    {"need_id": "indoor_walking", "query": "walking with a frame", "fact_ids": ["fact-11"]},
    {"need_id": "stair_climbing", "query": "stairs", "fact_ids": ["fact-12", "fact-30"]},
]
HIP_PLAN = {"phases": [
    {"phase_number": 1, "duration_days": 14, "exercises": [{"name": "Bed mobility", "need_id": "bed_mobility"}]},
    {"phase_number": 2, "duration_days": 14, "exercises": [{"name": "Walking", "need_id": "indoor_walking"}]},
    {"phase_number": 3, "duration_days": 14, "exercises": [{"name": "Stairs", "need_id": "stair_climbing"}]},
]}


def test_the_staging_hip_schedule_defers_documented_walking_to_day_15_and_says_so():
    rows = current_function_schedule(HIP_FACTS, HIP_NEEDS, HIP_PLAN)
    assert rows == [
        {"need_id": "bed_mobility", "fact_ids": ["fact-09"], "first_phase": 1, "first_day": 1, "state": "day_one"},
        {"need_id": "indoor_walking", "fact_ids": ["fact-11"], "first_phase": 2, "first_day": 15, "state": "deferred"},
    ]  # stairs cite a measured result and a historical fact only: not a current function
    [finding] = deferral_findings(rows, HIP_NEEDS)
    assert finding["kind"] == CURRENT_FUNCTION_DEFERRED and finding["outcome"] == "PROCEED"
    assert finding["paths"] == ["need_decisions.indoor_walking"]
    assert finding["subjects"]["need_decisions.indoor_walking"]["text"] == "walking with a frame"
    assert "day 15" in finding["detail"] and "fact-11" in finding["detail"]


def test_a_task_component_counts_for_its_need_and_an_unstated_length_is_not_invented():
    plan = {"phases": [
        {"duration_days": None, "exercises": [{"name": "x", "need_id": "other"}]},
        {"duration_days": 7, "exercises": [{"name": "Walk", "need_id": "indoor_walking:indoor"}]},
    ]}
    [row] = current_function_schedule(HIP_FACTS, HIP_NEEDS[1:2], plan)
    assert row["first_phase"] == 2 and row["first_day"] is None and row["state"] == "deferred"


def test_nothing_deferred_names_nothing():
    plan = {"phases": [{"duration_days": 7, "exercises": [
        {"name": "Bed", "need_id": "bed_mobility"}, {"name": "Walk", "need_id": "indoor_walking"}]}]}
    rows = current_function_schedule(HIP_FACTS, HIP_NEEDS, plan)
    assert [r["state"] for r in rows] == ["day_one", "day_one"]
    assert deferral_findings(rows, HIP_NEEDS) == []


def test_the_verifier_receives_the_hold_only_when_there_is_one():
    assert activation_gate_context(None) == {}
    assert activation_gate_context({"state": "NORMAL", "concerns": []}) == {}
    review = {"state": "ACUTE_ACTIVATION_REVIEW", "reason": "r", "concerns": [
        {"rule_id": "x", "state": "PRESENT", "concern": "desaturation on walking",
         "required_action": "clear before exercise"}]}
    assert activation_gate_context(review) == {"activation_gate": {
        "state": "ACUTE_ACTIVATION_REVIEW",
        "concerns": [{"concern": "desaturation on walking", "required_action": "clear before exercise"}]}}


def test_the_prompts_place_the_hold_before_day_one():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
        VERIFY_COMPLETE_ARTIFACT_PROMPT,
    )

    assert "Phases are the programme\nfrom the day the plan is activated" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "day 1 of\nphase 1 is the day the Doctor activates the plan" in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    assert "ACTIVATION_GATE_AS_PHASE" in VERIFY_COMPLETE_ARTIFACT_PROMPT


def _walking_in_phase_two(value, req, state):
    """The staging shape: the walking need (fact-02, walks 15 m today) moved to phase 2."""
    plan = value["plan"]
    first = plan["phases"][0]
    walk = next(e for e in first["exercises"] if e.get("need_id") == "n-walk")
    first["exercises"] = [e for e in first["exercises"] if e is not walk]
    second = {**{k: v for k, v in first.items() if k != "exercises"}, "phase_number": 2,
              "phase_name": "Later walking", "exercises": [walk]}
    plan["phases"].append(second)
    return value


def _held(value, source):
    value["acute_findings"] = [{"rule_id": "exertional_desaturation", "state": "PRESENT",
                                "currency": "CURRENT_UNRESOLVED", "source_ids": [source]}]
    value["current_acute_status"] = "CURRENT_UNRESOLVED"


def test_end_to_end_a_held_plan_that_defers_documented_walking_names_it_and_the_verifier_saw_the_hold():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import review_detail

    outcome, provider, repo, state, rows = h.run("phdefer", assess_edit=_held, author_edit=_walking_in_phase_two)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert outcome.safety_review["state"] == "ACUTE_ACTIVATION_REVIEW"
    gate = state["verify_request"]["shared_context"]["activation_gate"]
    assert gate["state"] == "ACUTE_ACTIVATION_REVIEW" and gate["concerns"]
    schedule = {r["need_id"]: r for r in outcome.current_function_schedule}
    assert schedule["n-walk"]["state"] == "deferred" and schedule["n-walk"]["first_phase"] == 2
    assert outcome.artifact["current_function_schedule"] == outcome.current_function_schedule
    finding = next(f for f in outcome.findings if f.get("kind") == CURRENT_FUNCTION_DEFERRED)
    assert finding["paths"] == ["need_decisions.n-walk"]
    for language in ("en", "ru", "uz", "uz-Cyrl"):
        row = next(r for r in c4_findings(outcome.findings, language) if r.code == "CURRENT_FUNCTION_DEFERRED")
        assert row.claim_path == "need_decisions.n-walk"
        assert row.detail == review_detail("CURRENT_FUNCTION_DEFERRED", language)
    assert len(rows) == 3


def test_end_to_end_documented_walking_on_day_one_asks_nothing():
    outcome, provider, repo, state, rows = h.run("phdayone")
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    schedule = {r["need_id"]: r for r in outcome.current_function_schedule}
    assert schedule["n-walk"] == {"need_id": "n-walk", "fact_ids": ["fact-02"], "first_phase": 1,
                                  "first_day": 1, "state": "day_one"}
    assert not [f for f in outcome.findings if f.get("kind") == CURRENT_FUNCTION_DEFERRED]
    assert "activation_gate" not in state["verify_request"]["shared_context"]
