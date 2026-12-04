"""Every patient fact a recommendation cites resolves to a fact the plan itself carries.

O1 (integrity 2026-10-09, LIVE on preview): the persisted trace of a
recommendation names its patient facts by id (`fact-07`) in
`__meta.artifact.recommendation_coverage.recommendations[].sources` (4,268
citations across the 19 preview plans with recommendations), but the plan's
own `case_facts` (what the record keeps and the doctor reads) carried no id at
all (0 of 1,069 rows), and the public `claim_provenance` said only
`patient_context`. The id was assigned (`with_fact_ids`) after `case_facts` had
been projected (`doctor_source_facts`), so the link decision -> patient fact
could be followed only by assuming two independently built lists line up.
Ids are now part of the projected fact, from the same assignment, and a
public provenance row names the facts it was bound to.
"""

from __future__ import annotations

from app.features.plan_generation.application.claim_provenance_projection import project_claim_provenance
from app.features.plan_generation.application.fact_authority import doctor_source_facts
from app.features.plan_generation.application.pipeline.assessment import with_fact_ids


def _fact(quote: str, **extra) -> dict:
    return {"category": "index_condition", "source_id": "case_history", "source_quote": quote,
            "presence": "present", "temporality": "current", "certainty": "certain",
            "laterality": "none", **extra}


def test_a_projected_fact_carries_the_id_the_author_cites():
    assessment = {"facts": [_fact("First sentence."), _fact("Second sentence.")]}
    projected = doctor_source_facts(assessment)
    cited = [fact["fact_id"] for fact in with_fact_ids(assessment)["facts"]]
    assert [row.get("fact_id") for row in projected] == cited


def test_a_fact_the_projection_skips_does_not_shift_the_ids_of_the_rest():
    assessment = {"facts": [_fact("First."), _fact("   "), _fact("Third.")]}
    projected = doctor_source_facts(assessment)
    cited = {fact["source_quote"]: fact["fact_id"] for fact in with_fact_ids(assessment)["facts"]}
    assert {row["source_quote"]: row.get("fact_id") for row in projected} == {
        "First.": cited["First."],
        "Third.": cited["Third."],
    }


def test_a_public_provenance_row_grounded_in_the_case_names_the_facts_it_was_bound_to():
    from tests.unit.test_claim_provenance_projection import fixture

    args = fixture()
    args["statements"][0]["support"] = [
        {"support_state": "SUPPORTED", "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-02"}},
        # Cited but not supplied to the run: never a bound fact.
        {"support_state": "SUPPORTED", "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-09"}},
    ]
    args["patient_fact_ids"] = ["fact-01", "fact-02"]
    args["verdicts"][0]["source_ids"] = ["fact-02", "fact-09"]
    args["evidence_pack"] = []
    (row,) = project_claim_provenance(**args)
    assert row["grounding_source"] == "patient_context"
    assert row["patient_fact_ids"] == ["fact-02"]


def test_an_evidence_only_row_names_no_patient_fact():
    from tests.unit.test_claim_provenance_projection import fixture

    (row,) = project_claim_provenance(**fixture())
    assert row["grounding_source"] == "external_evidence"
    assert row["patient_fact_ids"] == []


def test_the_stored_plan_keeps_the_fact_id_and_the_bound_fact_ids():
    from app.features.plan_generation.domain.entities import CaseFact, ClaimProvenance

    fact = CaseFact.model_validate({**doctor_source_facts({"facts": [_fact("A sentence.")]})[0]})
    assert fact.model_dump()["fact_id"] == "fact-01"
    row = ClaimProvenance(claim_path="goals.0", claim_text="x", grounding_source="patient_context",
                          applicability="applicable", conflict_status="unchecked",
                          freshness_status="unknown", patient_fact_ids=["fact-01"])
    assert row.model_dump()["patient_fact_ids"] == ["fact-01"]
