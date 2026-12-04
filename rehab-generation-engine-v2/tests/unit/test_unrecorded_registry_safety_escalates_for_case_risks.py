"""ROOT REG-3: a library row with no recorded safety metadata reached a high-risk patient as a PROCEED note.

Staging (engine 61743d5): 986 of 2,452 offerable rows record no conditions,
contraindications or precautions (registry_clinical_metadata: identities no
repository registry defines get none). TKA job 8b29f360 - a Morse-55,
anticoagulated patient with a T-score of -2.7, whose Call 1 marked the
contraindication safety domain relevant - was delivered RHEUV3_022 (single-leg
balance) with only `registry_safety_metadata_not_recorded`, outcome PROCEED
(registry_binding.py:67-91): the doctor read a note, not a question. Probe
REG-3: 11 such findings, all PROCEED, while each case carried 16-17 safety signals.

Invariants:
  * unrecorded safety metadata in a case whose Call 1 recorded safety risks
    (a relevant `contraindications` safety domain, or `alert` facts) asks for
    the doctor's attention and names those risk facts; without them it stays
    a disclosure. The risks come from Call 1, never from a word list.
  * retrieval ranks a row that records no safety metadata below one that does,
    within the same condition tier.
Data completion of the 986 rows is a clinical-review task; nothing here
writes metadata.
"""

from __future__ import annotations

import asyncio
from dataclasses import fields as dataclass_fields

from app.features.plan_generation.application.pipeline.registry_binding import unrecorded_safety_findings
from app.features.plan_generation.application.ports import RegistryExercise


def _row(exercise_id, **overrides):
    values = {}
    for f in dataclass_fields(RegistryExercise):
        annotation = str(f.type)
        values[f.name] = ([] if "list" in annotation else {} if "dict" in annotation or "Mapping" in annotation
                          else 0 if "int" in annotation else 0.0 if "float" in annotation
                          else False if "bool" in annotation else "")
    values.update(exercise_id=exercise_id, canonical_name=exercise_id, contraindications=None, precautions=None)
    values.update(overrides)
    return RegistryExercise(**values)


PLAN = {"phases": [{"exercises": [{"exercise_id": "RHEUV3_022", "name": "Single-leg balance"}]}]}
REGISTRY = {"RHEUV3_022": _row("RHEUV3_022")}
HIGH_RISK = {
    "facts": [
        {"fact_id": "fact-07", "category": "alert", "statement": "Morse fall scale 55"},
        {"fact_id": "fact-11", "category": "medication", "statement": "apixaban 5 mg twice daily"},
    ],
    "safety_domain_relevance": [
        {"safety_domain": "contraindications", "relevant": True, "origin_ids": ["fact-11", "fact-12"],
         "reason": "anticoagulation and osteoporosis"},
        {"safety_domain": "diet", "relevant": False, "origin_ids": [], "reason": "none"},
    ],
}


def test_unrecorded_metadata_in_a_case_with_call_1_risks_asks_the_doctor():
    [finding] = unrecorded_safety_findings(PLAN, REGISTRY, assessment=HIGH_RISK)
    assert finding["outcome"] == "DOCTOR_ATTENTION", finding
    assert finding["case_risk_fact_ids"] == ["fact-07", "fact-11", "fact-12"]
    assert finding["kind"] == "registry_safety_metadata_not_recorded"


def test_without_call_1_risks_it_stays_a_disclosure():
    calm = {"facts": [{"fact_id": "fact-01", "category": "demographics"}],
            "safety_domain_relevance": [{"safety_domain": "contraindications", "relevant": False,
                                         "origin_ids": [], "reason": "none"}]}
    [finding] = unrecorded_safety_findings(PLAN, REGISTRY, assessment=calm)
    assert finding["outcome"] == "PROCEED"
    assert "case_risk_fact_ids" not in finding
    # A legacy caller (published contract scenarios) keeps the disclosure shape.
    [legacy] = unrecorded_safety_findings(PLAN, REGISTRY)
    assert legacy["outcome"] == "PROCEED"


def test_recorded_metadata_raises_nothing():
    recorded = {"RHEUV3_022": _row("RHEUV3_022", contraindications=["acute ankle sprain"], precautions=[])}
    assert unrecorded_safety_findings(PLAN, recorded, assessment=HIGH_RISK) == []


def test_retrieval_ranks_a_row_without_safety_metadata_below_one_that_records_it():
    from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService
    from app.features.plan_generation.infrastructure.registry_search_document import (
        RegistrySearchRow,
        StaticRegistryRowSource,
    )

    rows = [
        RegistrySearchRow("UNRECORDED_001", "Balance on one leg", instruction_languages=frozenset({"en"}),
                          safety_metadata_recorded=False),
        RegistrySearchRow("RECORDED_001", "Balance with support", instruction_languages=frozenset({"en"}),
                          safety_metadata_recorded=True),
    ]

    class Vectors:
        def coverage(self, *, model, version, expected):
            return {"current": len(expected), "stale": 0, "missing": 0}

        def rank(self, *, model, version, expected, query_vectors, depth):
            ranked = [(i, 0.9) for i in ("UNRECORDED_001", "RECORDED_001") if i in expected]
            return [ranked for _ in query_vectors], {"current": len(expected), "stale": 0, "missing": 0}

    class Embedder:
        model = "test"

        async def embed(self, texts, *, purpose):
            return [[1.0] for _ in texts]

    async def run_sync(fn):
        return fn()

    service = RegistryRetrievalService(rows=StaticRegistryRowSource(rows), vectors=Vectors(), embedder=Embedder(),
                                       top_k=2, run_sync=run_sync)
    result = asyncio.run(service.retrieve(["standing balance"]))
    assert [c.exercise_id for c in result.needs[0].candidates] == ["RECORDED_001", "UNRECORDED_001"]


def test_through_the_pipeline_call_1_risks_escalate_the_unrecorded_finding(monkeypatch):
    """End to end (bench pipeline): Call 1 classifies a case fact `alert`; the delivered
    exercise whose row records no precautions then asks for the doctor's attention."""
    from tests.unit import test_orchestrator_registry_first_end_to_end as fixture

    original_hooks = fixture._hooks
    marked = {}

    def hooks(**flags):
        result, state = original_hooks(**flags)
        original_assess = result["assess_patient_context"]

        def assess(request, value):
            value = original_assess(request, value)
            fact = value["facts"][0]
            fact["category"] = "alert"
            marked["fact_id"] = fact.get("fact_id")
            return value

        result["assess_patient_context"] = assess
        return result, state

    monkeypatch.setattr(fixture, "_hooks", hooks)
    outcome, *_ = fixture._run("reg3", gap=False)
    unrecorded = [f for f in outcome.findings if str(f.get("kind") or "").endswith("_not_recorded")]
    assert unrecorded, [f.get("kind") for f in outcome.findings]
    assert all(f["outcome"] == "DOCTOR_ATTENTION" for f in unrecorded), (marked, unrecorded)
    # The bench writes no fact_id; the server numbers the facts, so the marked first fact is fact-01.
    assert all(f["case_risk_fact_ids"] == [marked["fact_id"] or "fact-01"] for f in unrecorded), unrecorded


from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: E402,F401 (fixture)
