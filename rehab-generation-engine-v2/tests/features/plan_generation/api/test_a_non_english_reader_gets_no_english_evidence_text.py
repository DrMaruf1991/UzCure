"""Astra A-04 (live 1996918, ru job 07839c4d, uz job dc8c7147): a Russian or Uzbek reader's Evidence and review
lists carried English text marked as the reader's language.

- `claim_provenance[].claim_text` is a COPY of the English master leaf at `claim_path` (41 of 61 rows English on the
  ru job, 38 of 49 on the uz job). It is derived, so a reader's copy is derived from the body that reader is shown.
- `findings[].subject` from `subject_source` "assessment" / "evidence" is English master or source text (ASSESS
  reasons, fact values, evidence labels); only "plan" (re-read from the presented body) and "case" (the doctor's own
  verbatim words) are the reader's. The typed, four-language `detail` carries the finding.
"""
from __future__ import annotations

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

GOAL = "Reduce pain"


def _result(requested):
    body = harness.plan()
    body["claim_provenance"] = [{
        "claim_path": "phases.0.goal", "claim_text": GOAL, "grounding_source": "external_evidence",
        "evidence_pmids": ["12345678"], "patient_fact_ids": [], "applicability": "applicable",
        "conflict_status": "clear", "freshness_status": "unknown",
    }]
    body["findings"] = [
        {"finding_id": "f-assess", "code": "SAFETY_DOMAIN_UNADDRESSED", "subject": "Fall risk not addressed",
         "subject_source": "assessment", "outcome": "DOCTOR_ATTENTION", "detail": "x"},
        {"finding_id": "f-evid", "code": "EXTERNAL_EVIDENCE_GAP", "subject": "Early mobilisation after repair",
         "subject_source": "evidence", "outcome": "DOCTOR_ATTENTION", "detail": "x"},
        {"finding_id": "f-case", "code": "CASE_FACT_UNVERIFIED", "subject": "боль в колене",
         "subject_source": "case", "outcome": "DOCTOR_ATTENTION", "detail": "x"},
    ]
    return current_presentations(body, requested=requested)


def _read(monkeypatch, requested, language):
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id=f"a04-{requested}", result=_result(requested))
    response = client.get(f"/api/plans/jobs/a04-{requested}", params={"presentation_language": language})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_a_russian_reader_reads_the_claim_in_russian(monkeypatch):
    result = _read(monkeypatch, "ru", "ru")
    goal = result["phases"][0]["goal"]
    assert goal and goal != GOAL, "the fixture presents the goal in ru"
    rows = result["claim_provenance"]
    assert [row["claim_text"] for row in rows] == [goal]


def test_a_russian_reader_gets_no_english_assessment_or_evidence_subject(monkeypatch):
    result = _read(monkeypatch, "ru", "ru")
    subjects = {row["finding_id"]: row.get("subject") for row in result["findings"]}
    assert subjects["f-assess"] == "" and subjects["f-evid"] == "", subjects
    assert subjects["f-case"] == "боль в колене", "the doctor's own case words stay"


def test_an_english_plan_keeps_its_english_claim_and_subjects(monkeypatch):
    result = _read(monkeypatch, "en", "en")
    assert [row["claim_text"] for row in result["claim_provenance"]] == [GOAL]
    subjects = {row["finding_id"]: row.get("subject") for row in result["findings"]}
    assert subjects["f-assess"] == "Fall risk not addressed"
    assert subjects["f-evid"] == "Early mobilisation after repair"
