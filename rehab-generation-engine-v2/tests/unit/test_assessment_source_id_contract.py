"""The captured UZ assessment cited categories outside its supplied source universe."""

import json
import asyncio
from concurrent.futures import ThreadPoolExecutor

import jsonschema
import pytest

from app.features.plan_generation.application.llm_functions import (
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
)
from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


def test_real_assessment_request_constrains_the_captured_bad_origin_domain():
    observed = []

    def assess(req, value):
        schema = req.tool_schema["properties"]["evidence_queries"]["items"]["properties"][
            "origin_ids"
        ]
        observed.append(schema)
        return candidate_hooks.HOOKS["assess_patient_context"](req, value)

    run({**candidate_hooks.HOOKS, "assess_patient_context": assess})
    assert observed
    assert observed[0]["items"].get("enum") == ["case_history"]


def schema_for(ids):
    from app.features.plan_generation.application.assessment_source_contract import (
        assessment_schema,
    )

    return assessment_schema(ids)


@pytest.mark.parametrize("bad_id", ["primary_diagnosis", "stroke_stage", "functional_limitation"])
def test_captured_categories_cannot_satisfy_effective_provider_schema(bad_id):
    schema = schema_for(["case_history", "patient360:profile"])
    origin = schema["properties"]["evidence_queries"]["items"]["properties"]["origin_ids"]
    jsonschema.validate(["case_history", "patient360:profile"], origin)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate([bad_id], origin)


def test_all_existing_patient_source_membership_fields_and_strict_adapter():
    schema = schema_for(["case_history", "patient360:profile"])
    props = schema["properties"]
    fields = [
        props["facts"]["items"]["properties"]["source_id"],
        props["acute_findings"]["items"]["properties"]["source_ids"]["items"],
        props["evidence_queries"]["items"]["properties"]["origin_ids"]["items"],
        props["data_quality"]["properties"]["contradictions"]["items"]["properties"][
            "first_source_id"
        ],
        props["data_quality"]["properties"]["contradictions"]["items"]["properties"][
            "second_source_id"
        ],
    ]
    for field in fields:
        assert field["enum"] == ["case_history", "patient360:profile"]
    strict = _to_openai_strict_schema(schema)
    assert (
        strict["properties"]["facts"]["items"]["properties"]["source_id"]["enum"]
        == fields[0]["enum"]
    )
    # HOLD explanations have an independently governed policy_bundle domain.
    original_hold = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["acute_findings"]["items"][
        "properties"
    ]["hold_details"]
    assert props["acute_findings"]["items"]["properties"]["hold_details"] == original_hold


def test_disjoint_parallel_requests_cannot_mutate_each_other_or_global_schema():
    before = json.dumps(PATIENT_CONTEXT_ASSESSMENT_SCHEMA, sort_keys=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(schema_for, [["first"], ["second"]]))
    first["properties"]["facts"]["items"]["properties"]["source_id"]["enum"].append("mutated")
    assert second["properties"]["facts"]["items"]["properties"]["source_id"]["enum"] == ["second"]
    assert json.dumps(PATIENT_CONTEXT_ASSESSMENT_SCHEMA, sort_keys=True) == before


def test_empty_source_universe_preserves_legacy_schema_and_runtime_membership_gate():
    from app.features.plan_generation.application.candidate_pipeline import (
        ids_referenced_by_assessment,
    )

    schema = schema_for([])
    # Candidate 33: the wire REQUIRES the rows the plan is built from and no longer
    # offers registry_targeting.functional_targets (a task is a retrieval need);
    # everything else is the stored contract.
    import copy
    expected = copy.deepcopy(PATIENT_CONTEXT_ASSESSMENT_SCHEMA)
    for key in ("retrieval_needs", "registry_targeting", "safety_domain_relevance"):
        if key not in expected["required"]:
            expected["required"].append(key)
    expected["properties"]["registry_targeting"]["properties"].pop("functional_targets")
    assert schema == expected
    assert schema is not PATIENT_CONTEXT_ASSESSMENT_SCHEMA
    payload = {"evidence_queries": [{"origin_ids": ["invented"]}]}
    assert ids_referenced_by_assessment(payload) == ["invented"]


def test_nonconforming_adapter_output_still_fails_membership_without_mapping_or_more_calls():
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_final_plan_contract import CASE

    def assess(req, value):
        result = candidate_hooks.HOOKS["assess_patient_context"](req, value)
        result["evidence_queries"][0]["origin_ids"] = ["primary_diagnosis"]
        return result

    # Deliberately bypass the normal recovery adapter's schema validation:
    # prove the independent post-response membership boundary remains intact.
    provider = SchemaDrivenProvider(
        hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}
    )
    pipe = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"])
    )
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "unknown_id_referenced"
    assert len(provider.calls) == 1
