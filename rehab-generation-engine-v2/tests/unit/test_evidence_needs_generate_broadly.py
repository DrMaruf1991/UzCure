"""Typed evidence-need routing generates broadly and warns precisely (C1-3, C1-4, HX L-23).

C1-3: an identical repeated need, a reused query_id, or a whitespace-only
reason stopped the job after the paid Call 1 as MISSING_REQUIRED_FIELDS.
C1-4: a SUPPLEMENTARY clinical-evidence gap vanished under typed-v1: it was
neither searched nor disclosed, because `route_needs` dropped it before the
policy filter that discloses unsearched supplementary questions.
HX L-23 (owner decision): only REQUIRED clinical-evidence gaps are searched.

Every test drives the real CandidatePipeline with the schema-driven provider
and the counting bench retriever; no network, no paid call.
"""
import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline


def _run(mutate, language="en"):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query.setdefault("need_state", "CLINICAL_EVIDENCE_GAP")
            query["status"] = "REQUIRED"
        mutate(value["evidence_queries"])
        return value

    pipeline = _pipeline(
        SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess})
    )
    pipeline._execution = replace(pipeline._execution, minimum_evidence=True, explicit_need_states=True)
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language=language, source_ids=["src-1", "src-2"])
    )
    return pipeline, outcome


@pytest.fixture(autouse=True)
def _few_claims(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 3)


def test_an_identical_repeated_need_is_one_need_not_a_stopped_job():
    def mutate(queries):
        queries.append(deepcopy(queries[0]))

    pipeline, outcome = _run(mutate)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert "author_grounded_rehabilitation_plan" in outcome.logical_stages
    ids = [row["query_id"] for row in outcome.evidence_need_routing]
    assert ids.count("q-exercise") == 1
    # One question, one search.
    assert [q.query_id for q in pipeline._evidence.retrievals].count("q-exercise") == 1


def test_a_query_id_reused_for_a_different_question_keeps_both_and_says_so():
    def mutate(queries):
        queries[1]["query_id"] = queries[0]["query_id"]

    pipeline, outcome = _run(mutate)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    rows = candidate_hooks.call_one_routing(outcome.evidence_need_routing)  # Call 1's rows; the need's conditional question is read apart
    assert len(rows) == 2
    assert len({row["query_id"] for row in rows}) == 2
    reassigned = [row for row in rows if row.get("assessor_query_id")]
    assert len(reassigned) == 1 and reassigned[0]["assessor_query_id"] == "q-exercise"
    assert len({q.query_id for q in pipeline._evidence.retrievals}) == 2


@pytest.mark.parametrize(
    "state", ["CLINICAL_EVIDENCE_GAP", "PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP", "CONFLICTING_SUPPORT", "SUPPORTED"]
)
def test_a_whitespace_only_reason_does_not_stop_the_job(state):
    def mutate(queries):
        for query in queries:
            query.update(need_state=state, reason="   \t ")

    _, outcome = _run(mutate)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert all(row["reason"] == "" and row["reason_stated"] is False for row in candidate_hooks.call_one_routing(outcome.evidence_need_routing))


def test_routing_never_delivers_an_empty_disclosure():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    for state in ("PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP", "CONFLICTING_SUPPORT"):
        _, _, disclosures = route_needs([{
            "query_id": "q", "need_state": state, "status": "REQUIRED", "reason": " ",
            "condition": "knee arthroplasty", "intervention": "exercise",
        }])
        assert len(disclosures) == 1 and disclosures[0]["source_text"].strip()
        assert "knee arthroplasty" in disclosures[0]["source_text"]


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_a_supplementary_gap_is_not_searched_but_is_disclosed(language):
    """C1-4 with HX L-23: not searched (minimum sufficient evidence), never silent."""

    def mutate(queries):
        queries[1]["status"] = "SUPPLEMENTARY"

    pipeline, outcome = _run(mutate, language)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert [q.query_id for q in pipeline._evidence.retrievals] == ["q-exercise"]
    disclosed = [f for f in outcome.findings if f.get("kind") == "supplementary_searches_not_requested"]
    assert len(disclosed) == 1 and disclosed[0]["paths"] == ["q-drug"]
    row = next(r for r in outcome.evidence_need_routing if r["query_id"] == "q-drug")
    assert row["external_search"] is False and row["required"] is False
    from app.features.plan_generation.application.review_localization import finding_detail

    detail = finding_detail(disclosed[0], language)
    assert detail and detail.strip()


def test_l23_only_required_clinical_evidence_gaps_reach_the_source():
    """Owner decision HX L-23 pinned on the policy staging runs and on routing."""
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from app.features.plan_generation.policy.execution_contract import ExecutionContract

    root = Path(__file__).resolve().parents[2] / "policy_bundles"
    staging = json.loads((root / "uzcure-rehab-policy-2026-10-03.staging.json").read_text(encoding="utf-8"))
    contract = ExecutionContract.from_bundle(bundle_from_payload(staging))
    assert contract.minimum_evidence and contract.explicit_need_states

    def mutate(queries):
        extra = deepcopy(queries[0])
        extra.update(query_id="q-supported", need_state="SUPPORTED", condition="supported question")
        queries[1]["status"] = "SUPPLEMENTARY"
        queries.append(extra)

    pipeline, outcome = _run(mutate)
    assert [q.query_id for q in pipeline._evidence.retrievals] == ["q-exercise"]
    searched = {r["query_id"] for r in candidate_hooks.call_one_routing(outcome.evidence_need_routing) if r["external_search"]}
    assert searched == {"q-exercise"}
