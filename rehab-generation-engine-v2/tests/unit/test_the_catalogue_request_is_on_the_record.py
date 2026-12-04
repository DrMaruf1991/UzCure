"""Why this plan has these exercises must be answerable from the record.

The four-language benchmark of 2026-09-06 ran one clinical case — a 61-year-old
man, left middle cerebral artery ischaemic stroke — in four languages. Three
produced stroke rehabilitation. The Russian run (job b5047e27) produced two
exercises, both the same catalogue row CARDV3_017, "aerobic exercise
prescription in arterial hypertension", with no video.

Every exercise a plan may contain comes from the pool `_registry_candidates`
retrieves, and one object decides that pool: `registry_targeting`. It was
recorded nowhere, and the pool only as the number 40, so the divergence could be
described and not diagnosed. These tests hold that both travel with the plan.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = "61-year-old man, left middle cerebral artery ischaemic stroke, walking with a stick."


def _run():
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def test_what_layer_one_asked_the_catalogue_for_is_recorded():
    outcome = _run()
    assert outcome.disposition == "PROCEED", outcome.findings
    targeting = outcome.registry_targeting
    list_fields = {"specialties", "condition_keywords", "body_regions", "functional_targets"}
    # conditional_evidence (1cb7842): per need, Assess's conditional evidence
    # question and whether it was planned - the record of an internal gap, not a
    # catalogue field (tested in test_registry_external_gap_three_call_boundary).
    # asset_retrieval (V2): the media stage records a video gap for every occurrence whose video is
    # not deliverable (staging: 12 of 24 refused reviewed videos reached no gap). The bench rows'
    # videos carry no recorded review, so each is a gap with its internal-search receipt.
    # need_decisions and retrieval (per-need retrieval audit): Call 1 states a need (candidate 33),
    # so the record carries the per-need search and the author's decision for it.
    assert set(targeting) - {"asset_retrieval"} == list_fields | {"functional_target_observations", "conditional_evidence", "need_decisions", "retrieval"}
    assert all(r["asset_type"] == "video" for r in targeting.get("asset_retrieval") or [])
    assert all({"need_id", "adequacy", "query_id", "planned"} <= set(row) for row in targeting["conditional_evidence"])
    assert all(isinstance(targeting[key], list) for key in list_fields)
    # per-need retrieval (every current assessment states a need): the legacy functional
    # targeting is recorded as unobserved under that scope, never as if it had been made.
    assert targeting["functional_target_observations"] == {
        "state": "unobserved", "scope": "per_need_retrieval", "targets": []
    }
    assert any(targeting.values()), "layer 1 asked the catalogue for something"


def test_the_rows_the_catalogue_offered_are_recorded():
    outcome = _run()
    assert outcome.registry_pool_ids
    assert len(outcome.registry_pool_ids) == outcome.registry_offered
    assert all(isinstance(row_id, str) for row_id in outcome.registry_pool_ids)


def test_both_travel_with_the_delivered_plan():
    meta = candidate_safety_meta(_run())
    assert meta["registry_targeting"]["specialties"] is not None
    assert meta["registry_pool_ids"]
    assert len(meta["registry_pool_ids"]) <= 80


def test_the_record_holds_ids_and_vocabulary_not_the_case():
    outcome = _run()
    blob = str(outcome.registry_targeting) + str(outcome.registry_pool_ids)
    assert "61-year-old" not in blob
    assert "walking with a stick" not in blob
