"""The public reader keeps a question's exact case-fact identity and source words."""
import pytest

from app.features.plan_generation.application.fact_authority import doctor_source_facts
from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_job_read_names_the_linked_fact_without_translating_the_case(monkeypatch, language):
    body = harness.plan()
    body["case_facts"] = doctor_source_facts({"facts": [{
        "fact_id": "fact-walking", "source_id": "case_history",
        "source_quote": "При ходьбе болит колено.", "category": "functional_status",
        "_source_membership_only": True,
    }]})
    body["findings"] = [{
        "finding_id": "finding-walking", "code": "REQUIRED_EVIDENCE_NOT_SEARCHED",
        "claim_path": "gap:walking", "subject": "Walking with knee pain",
        "subject_source": "evidence", "outcome": "DOCTOR_ATTENTION", "detail": "x",
    }]
    body.setdefault("__meta", {}).setdefault("artifact", {})["evidence_need_routing"] = [{
        "query_id": "gap:walking", "need_id": "walking", "origin_ids": ["case_history"],
        "fact_ids": ["fact-walking"], "required": True, "external_search": False,
    }]
    stored = current_presentations(body, requested=language)
    client, factory = harness.build(monkeypatch)
    job_id = f"case-words-{language}"
    harness.add_job(factory, job_id=job_id, result=stored)
    response = client.get(f"/api/plans/jobs/{job_id}", params={"presentation_language": language})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    finding = next(row for row in result["findings"] if row["finding_id"] == "finding-walking")
    assert finding["subject"] == "При ходьбе болит колено."
    assert finding["subject_source"] == "case"
    assert finding["claim_path"] == "gap:walking"
    assert finding["detail_language"] == language
    public_artifact = result.get("__meta", {}).get("artifact", {})
    assert "evidence_need_routing" not in public_artifact
    assert "need_closure" not in public_artifact
