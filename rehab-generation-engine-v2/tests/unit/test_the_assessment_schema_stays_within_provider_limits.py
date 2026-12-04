"""Call 1's schema never exceeds the provider's strict-schema limits.

LEDGER A02-R1. `assessment_schema` binds the request's source ids as an enum on
five fields (fact source_id, acute-finding source_ids, evidence-query
origin_ids, both contradiction ids). Five enums of N ids: 200 sources give
1,000 values before the schema's own enums, past the documented strict-schema
limit of 1,000 enum values, and the provider rejects the request — after the
case has been prepared, with nothing for the doctor.

Root: assessment_source_contract.py bound the enums with no budget check,
while the verifier's contract already measured the same limits
(verifier_source_contract._schema_limits) and fell back. The assessment now
measures its bound schema with that same function and, when any limit would
be exceeded, sends the unbound schema; the post-response membership gate
(`ids_referenced_by_assessment` against the supplied ids) still refuses any
invented citation, exactly as for an empty source universe.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.assessment_source_contract import assessment_schema
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.verifier_source_contract import _schema_limits
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = "68-year-old woman, five days after right total knee arthroplasty. Walking with a frame, pain 4/10."


def test_any_number_of_sources_gives_a_schema_within_limits():
    for count in (1, 50, 199, 200, 1000):
        ids = ["case_history"] + [f"document:{n}" for n in range(count)]
        assert _schema_limits(assessment_schema(ids))[2] is None, count


def test_a_small_source_universe_is_still_bound():
    schema = assessment_schema(["case_history", "document:1"])
    assert schema["properties"]["facts"]["items"]["properties"]["source_id"]["enum"] == [
        "case_history",
        "document:1",
    ]


def test_the_pipeline_dispatches_call_one_within_limits_with_200_sources():
    """THE REPRODUCTION through the real pipeline: the schema actually sent."""
    sent: list[dict] = []

    def assess(req, value):
        sent.append(req.tool_schema)
        return candidate_hooks.assess(req, value)

    sources = {"case_history": CASE, **{f"document:{n}": f"Note {n}." for n in range(200)}}
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=list(sources), source_texts=sources)
    )
    assert sent, "Call 1 was not dispatched"
    assert _schema_limits(sent[0])[2] is None
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
