"""Registry coverage plumbing, not clinical appropriateness; no paid providers."""

import asyncio

import jsonschema

from app.features.plan_generation.application.pipeline import registry_orchestration as ro
from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA


RESTRICTION = {"kind": "assistance", "text": "contact guard with walker", "origin_ids": ["case_history"]}
COMPOUND = {"need_id": "mobility", "query": "walking balance", "origin_ids": ["case_history"],
            "restrictions": [RESTRICTION], "task_components": [
                {"component_id": "gait", "query": "overground walking with walker", "origin_ids": ["case_history"]},
                {"component_id": "balance", "query": "supported standing balance", "origin_ids": ["case_history"]},
            ]}


def _offered():
    return [{**n, "candidates": [{"exercise_id": "GAIT" if n["component_id"] == "gait" else "BALANCE"}]}
            for n in ro.retrieval_needs({"retrieval_needs": [COMPOUND]})]


def test_compound_need_is_searched_as_two_tasks_and_balance_does_not_close_walking():
    needs = ro.retrieval_needs({"retrieval_needs": [COMPOUND]})
    assert len(needs) == 2
    assert {n["parent_need_id"] for n in needs} == {"mobility"}
    assert {n["component_id"] for n in needs} == {"gait", "balance"}
    assert all(n["restrictions"] == [RESTRICTION] for n in needs)
    by_need = _offered()
    balance = next(n for n in by_need if n["component_id"] == "balance")
    gait = next(n for n in by_need if n["component_id"] == "gait")
    decisions, gaps, problems = ro.validate_need_decisions([
        {"need_id": balance["need_id"], "decision": "REGISTRY", "registry_id": "BALANCE", "reason": "balance only"},
    ], by_need)
    assert gait["need_id"] not in decisions
    assert problems == [{"need_id": gait["need_id"], "problem": "undecided"}]


def test_partial_registry_fit_retains_its_candidate_and_opens_only_the_residual_gap():
    by_need = [{"need_id": "legacy-mobility", "query": "walking balance", "origin_ids": ["case_history"],
                "candidates": [{"exercise_id": "BALANCE"}]}]
    row = {"need_id": "legacy-mobility", "decision": "PARTIAL_INTERNAL_FIT", "registry_id": "BALANCE",
           "reason": "Balance candidate does not provide walking practice.",
           "external_query": {"condition": "stroke", "intervention": "assisted overground walking",
                              "search_condition": "stroke", "search_intervention": "assisted overground walking"}}
    wire = ro.author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need)
    jsonschema.validate([row], wire["properties"]["need_decisions"])
    decisions, gaps, problems = ro.validate_need_decisions([row], by_need)
    assert problems == [] and decisions["legacy-mobility"]["registry_id"] == "BALANCE"
    assert len(gaps) == 1 and gaps[0]["external_query"]["intervention"] == "assisted overground walking"
    plan = {"phases": [{"exercises": [{"exercise_id": "BALANCE", "need_id": "legacy-mobility"}]}]}
    assert ro.need_binding_violations(plan, by_need, decisions) == {}
    assert gaps[0]["need_id"] == "legacy-mobility"


def test_restrictions_survive_normalization_and_author_projection():
    need = {"need_id": "standing", "query": "supported standing", "origin_ids": ["case_history"],
            "restrictions": [RESTRICTION]}
    normalized = ro.retrieval_needs({"retrieval_needs": [need]})
    assert normalized[0]["restrictions"] == [RESTRICTION]
    projected = SourcesMixin._candidates_by_need_rows([{**normalized[0], "candidates": []}], [])
    assert projected[0]["restrictions"] == [RESTRICTION]
    assert projected[0]["origin_ids"] == ["case_history"]


def test_normalized_legacy_need_is_unchanged_and_no_keyword_splitting_occurs():
    legacy = {"need_id": "old", "query": "walking and balance", "origin_ids": ["case_history"]}
    assert ro.retrieval_needs({"retrieval_needs": [legacy]}) == [legacy]


def test_expanded_components_share_existing_search_budget_and_overflow_is_disclosed():
    need = {**COMPOUND, "task_components": [
        {"component_id": f"t{i}", "query": f"task {i}", "origin_ids": ["case_history"]}
        for i in range(26)
    ]}
    assert len(ro.retrieval_needs({"retrieval_needs": [need]})) == ro.MAX_RETRIEVAL_NEEDS
    findings = ro.retrieval_needs_not_searched_findings({"retrieval_needs": [need]})
    assert len(findings[0]["paths"]) == 2


def test_component_and_restriction_sources_are_bound_on_the_wire_and_checked_on_replay():
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.pipeline.assessment import ids_referenced_by_assessment

    schema = assessment_schema(["case_history"])["properties"]["retrieval_needs"]["items"]
    jsonschema.validate(COMPOUND, schema)
    legacy = {"need_id": "old", "query": "walking balance", "origin_ids": ["case_history"]}
    jsonschema.validate(legacy, schema)  # recorded pre-component checkpoint
    for field in ("restrictions", "task_components"):
        assert schema["properties"][field]["items"]["properties"]["origin_ids"]["items"]["enum"] == ["case_history"]
    forged = {**COMPOUND, "restrictions": [{**RESTRICTION, "origin_ids": ["invented"]}]}
    assert "invented" in ids_referenced_by_assessment({"retrieval_needs": [forged]})


def test_real_retrieval_keeps_vector_order_and_forwards_restrictions_without_claiming_filtering():
    from tests.unit.test_orchestrator_registry_first_end_to_end import _OrchestratorRepo

    async def scenario():
        repo = _OrchestratorRepo()
        needs = ro.retrieval_needs({"retrieval_needs": [COMPOUND]})
        result = await repo.registry_by_need(needs=needs, plan_language="en", top_k=3)
        assert repo.embedder.embedded == [[n["query"] for n in needs]]
        assert result["audit"]["vector_state"] == "searched"
        assert len(result["needs"]) == 2
        for n in result["needs"]:
            assert n["restrictions"] == [RESTRICTION]
            assert n["parent_need_id"] == "mobility"
        assert all(n["restriction_handling"] == "author_verifier_context_not_clinical_filter"
                   for n in result["audit"]["per_need"])
        projected = SourcesMixin._candidates_by_need_rows(result["needs"], result["exercises"])
        assert all(n["restrictions"] == [RESTRICTION] for n in projected)

    asyncio.run(scenario())


def test_partial_fit_without_residual_query_is_not_silently_accepted_as_full_coverage():
    by_need = [{"need_id": "n", "candidates": [{"exercise_id": "R1"}]}]
    _, gaps, problems = ro.validate_need_decisions([
        {"need_id": "n", "decision": "PARTIAL_INTERNAL_FIT", "registry_id": "R1", "reason": "partial"},
    ], by_need)
    assert gaps == [] and problems == [{"need_id": "n", "problem": "partial_fit_without_query"}]


def test_partial_fit_with_only_a_condition_does_not_start_an_unspecified_residual_search():
    by_need = [{"need_id": "n", "candidates": [{"exercise_id": "R1"}]}]
    _, gaps, problems = ro.validate_need_decisions([
        {"need_id": "n", "decision": "PARTIAL_INTERNAL_FIT", "registry_id": "R1", "reason": "partial",
         "external_query": {"condition": "stroke", "search_condition": "stroke"}},
    ], by_need)
    assert gaps == [] and problems == [{"need_id": "n", "problem": "partial_fit_without_query"}]
