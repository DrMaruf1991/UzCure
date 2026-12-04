"""Every quoted fact reaches the doctor, and every quotation whole.

LEDGER PL-9 / A03-2 / A03-2b / OM-79. `doctor_source_facts` returned
``result[:80]`` and ``source_quote[:1000]`` with no marker, while Call 1 may
return up to 150 facts and a membership-checked quotation is a whole source
sentence of any length. Facts 81-150 vanished from the review screen and a
long quotation was cut mid-sentence, both silently.

Root: fact_authority.py clipped to the CaseFact entity's limits
(entities.py: ``case_facts max_length=80``, ``source_quote max_length=1000``),
which were narrower than the contract that fills them. The limits now follow
the contract (Call 1's ``facts.maxItems``) and the projection clips nothing.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.fact_authority import doctor_source_facts
from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA
from app.features.plan_generation.domain.entities import CaseFact, GeneratedPlan
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

LIMIT = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["facts"]["maxItems"]
LONG = "Observed " + ", ".join(f"item {n} unchanged" for n in range(80)) + "."
CASE = " ".join(f"Finding {n} recorded." for n in range(LIMIT - 1)) + " " + LONG


def _facts():
    sentences = [f"Finding {n} recorded." for n in range(LIMIT - 1)] + [LONG]
    return [
        {"category": "comorbidity", "field": "finding", "value": s, "source_id": "case_history", "source_quote": s,
         "presence": "present", "temporality": "current", "certainty": "confirmed",
         "reporter": "unknown", "laterality": "unknown"}
        for s in sentences
    ]


def test_the_projection_keeps_every_fact_and_every_character():
    rows = doctor_source_facts({"facts": [{**f, "_source_membership_only": True} for f in _facts()]})
    assert len(rows) == LIMIT
    assert rows[-1]["source_quote"] == LONG and len(LONG) > 1000
    for row in rows:
        CaseFact.model_validate(row)


def test_the_pipeline_delivers_every_quoted_fact_to_the_doctor():
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"] = _facts()
        return value

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=CASE, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": CASE},
    ))
    assert len(outcome.case_facts) == LIMIT
    assert max(len(row["source_quote"]) for row in outcome.case_facts) == len(LONG)
    assert len(GeneratedPlan.model_fields["case_facts"].metadata) == 0 or all(
        getattr(m, "max_length", LIMIT) >= LIMIT for m in GeneratedPlan.model_fields["case_facts"].metadata
    )
