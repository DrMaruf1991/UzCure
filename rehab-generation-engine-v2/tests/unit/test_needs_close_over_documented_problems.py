"""NEED-1: every documented current problem reaches a need, a delivered item, or a named row.

SYMPTOM (staging 2026-10-10/11, GET /api/plans/jobs/<id>): TKA 8b29f360 had no
range-of-motion or quadriceps exercise for documented quadriceps 3/5 and knee
flexion 70 deg; hip 092c21f0 had no COPD breathing, nutrition or strength need
for COPD GOLD 3, sarcopenia (grip 11 kg) and dementia (MMSE 21); ARDS 100cedf4
had no strengthening for ICU-acquired weakness (MRC sum 44/60); stroke bdd24020
had no cognition, mood (PHQ-9 14) or caregiver need. Every one of those facts
was ACCEPTED by Call 1 and reached `case_facts`.

ROOT: the need universe was whatever Call 1 named, as a closed list of
functional tasks ("one independently trainable functional task",
llm_functions ASSESS prompt), citing whole source documents, never facts
(assessment_source_contract: origin_ids enum = source ids). Nothing compared
the accepted facts with the needs, so a documented problem no need named was
silently absent (coverage iterated only declared needs).

INVARIANT: after Call 1 and again on the delivered plan, every accepted current
problem fact (record sections index_condition, comorbidity, functional_status,
diagnostic_result, social_history) is cited by a need, grounds a delivered
item, or is named to the doctor as not addressed. Needs are two-level
(activity / body function / participation / environment) and cite fact ids.
"""

from __future__ import annotations

import pytest

from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: F401  (autouse)


def test_call_one_contract_carries_fact_ids_and_two_level_needs():
    from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA as S

    assert "fact_id" in S["properties"]["facts"]["items"]["properties"]
    need = S["properties"]["retrieval_needs"]["items"]["properties"]
    assert {"activity", "body_function", "participation", "environment"} <= set(need["need_level"]["enum"])
    assert "exercise" in need["served_by"]["enum"] and len(need["served_by"]["enum"]) > 1
    assert need["fact_ids"]["type"] == "array"


def test_the_prompt_asks_for_needs_at_every_level_citing_facts():
    from app.features.plan_generation.application.llm_functions import ASSESS_PATIENT_CONTEXT_PROMPT as P

    section = P[P.index("For retrieval_needs"):P.index("There is no second planning call")]
    assert "one independently trainable functional task" not in section
    for word in ("body function", "participation", "fact_ids", "every"):
        assert word in section, word


def test_a_model_written_fact_id_is_kept_and_a_missing_one_never_collides():
    from app.features.plan_generation.application.pipeline.assessment import with_fact_ids

    out = with_fact_ids({"facts": [{"fact_id": "fact-02", "v": 1}, {"v": 2}, {"fact_id": "fact-02", "v": 3}]})
    ids = [f["fact_id"] for f in out["facts"]]
    assert ids[0] == "fact-02" and len(set(ids)) == 3, ids


def test_every_documented_problem_is_closed_against_needs_and_the_delivered_plan():
    outcome, provider, repo, state, rows = h.run("needclose")
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    # Three physical calls, three logical stages: the closure is server work.
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert len(rows) == 3
    # A body-function need is searched in the registry like a task need; a need
    # served by education is not an exercise search.
    searched = [n["need_id"] for n in repo.searched[0]]
    assert "n-quads" in searched and "n-walk" in searched and "n-mood" not in searched
    closure = {row["fact_id"]: row for row in outcome.need_closure["facts"]}
    # in scope: the condition, walking, strength, PHQ-9, COPD; the alert is not a problem section
    assert set(closure) == {"fact-01", "fact-02", "fact-03", "fact-04", "fact-05"}
    assert closure["fact-03"]["need_ids"] == ["n-quads"] and closure["fact-03"]["state"] == "served"
    assert closure["fact-05"]["need_ids"] == [] and closure["fact-05"]["state"] == "not_addressed"
    finding = next(f for f in outcome.findings if f.get("kind") == "documented_problem_not_addressed")
    assert "fact-05" in finding["paths"]
    # the education need reached the author as a need it must address
    assert [n["need_id"] for n in state["author_payload"]["care_needs"]] == ["n-mood"]


def test_a_legacy_assessment_without_fact_ids_is_still_closed_by_the_server():
    """Old checkpoints load: no fact_id, no need_level, no fact_ids. The closure
    then names every in-scope fact the delivered plan does not ground."""
    def legacy(value, source):
        value["facts"] = h.facts(source, with_ids=False)
        value["retrieval_needs"] = [{"need_id": "n-walk", "query": "sit to stand from chair", "origin_ids": [source]}]

    outcome, provider, repo, state, rows = h.run("needlegacy", assess_edit=legacy)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    states = {row["fact_id"]: row["state"] for row in outcome.need_closure["facts"]}
    assert set(states) == {"fact-01", "fact-02", "fact-03", "fact-04", "fact-05"}
    assert all(s in {"served", "not_addressed", "need_not_served"} for s in states.values())
    assert len(rows) == 3
