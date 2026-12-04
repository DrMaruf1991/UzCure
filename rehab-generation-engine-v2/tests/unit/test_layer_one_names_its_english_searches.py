"""A-CALL-3 / RC-03: layer 1 names its own PubMed searches in Latin script, and
no fourth semantic call exists.

Was: a violation earns one same-tier retry. Under the three-call contract
(owner, 2026-10-09) the assessment's one call answered against its schema or
the layer failed: a search PubMed cannot read ends the job typed (invalid_json)
with no authored content, and nothing is re-asked."""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp
from app.features.plan_generation.application import llm_functions as lf
from app.features.plan_generation.policy.failure_policy import schema_violations
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run
from tests.never_fail_support import no_authored_content

QUERIES = lf.PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["evidence_queries"]


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _query(**overrides):
    base = {
        "query_id": "q1",
        "condition": "ischemic stroke rehabilitation",
        "intervention": "gait training",
        "population": "adults",
        "rehabilitation_phase": "subacute",
        "drugs": [],
        "domain": "exercise",
        "status": "REQUIRED",
        "reason": "the plan rests on it",
        "origin_ids": ["case_history"],
        "search_condition": "ischemic stroke",
        "search_intervention": "gait training",
    }
    return {**base, **overrides}


def _errors(query):
    schema = {"type": "object", "properties": {"evidence_queries": QUERIES}}
    return schema_violations({"evidence_queries": [query]}, schema)


def test_the_assessment_must_name_at_least_one_search():
    assert "evidence_queries" in lf.PATIENT_CONTEXT_ASSESSMENT_SCHEMA["required"]
    assert QUERIES["minItems"] == 1


def test_an_english_search_passes():
    assert _errors(_query()) == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("condition", "ишемический инсульт"),
        ("intervention", "тренировка ходьбы"),
        ("population", "взрослые"),
        ("search_condition", "инсульт"),
        ("search_condition", "one two three four five"),
        ("search_condition", ""),
        ("search_intervention", "тренировка ходьбы"),
        ("search_intervention", "one two three four"),
    ],
)
def test_a_search_pubmed_cannot_read_is_a_schema_violation(field, value):
    assert _errors(_query(**{field: value})) != []


def test_the_query_recovery_call_is_gone():
    assert not hasattr(cp.CandidatePipeline, "_recover_assessment_queries")
    assert not hasattr(lf, "ASSESSMENT_QUERY_RECOVERY_PROMPT")
    assert not hasattr(lf, "ASSESSMENT_QUERY_RECOVERY_SCHEMA")


def test_omitted_searches_end_the_layer_typed_with_no_second_call():
    def no_queries(req, value):
        value = candidate_hooks.assess(req, value)
        value["evidence_queries"] = []
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, "assess_patient_context": no_queries})
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "invalid_json"
    assert no_authored_content(outcome.artifact)
    assert [call.tool_name for call in provider.calls] == ["assess_patient_context"]


def test_a_cyrillic_search_ends_the_layer_typed_and_nothing_is_re_asked():
    answers = []

    def cyrillic(req, value):
        value = candidate_hooks.assess(req, value)
        answers.append(value)
        value["evidence_queries"][0]["search_condition"] = "эндопротезирование"
        return value

    outcome, provider = run({**candidate_hooks.HOOKS, "assess_patient_context": cyrillic})
    assert len(answers) == 1
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "invalid_json"
    assert no_authored_content(outcome.artifact)
    assert [call.stage for call in provider.calls] == ["assess_patient_context"]
    assert "repair_assessment_evidence_queries" not in [call.tool_name for call in provider.calls]
