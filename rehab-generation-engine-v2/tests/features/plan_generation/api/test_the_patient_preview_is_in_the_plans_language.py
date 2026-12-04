"""Astra NEW-2 (live 1996918): GET /plans/jobs/{id}/patient-preview built from the stored English master, so a uz or
uz-Cyrl plan was previewed in English (OWNER-REQUIREMENTS 1), while approval writes the requested-language
projection (plan_writer: project_presentation(result, requested_language)). The preview now uses that same
projection; a requested language that is not ready has no preview (typed 409), never an English body."""
from __future__ import annotations

from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


def _english_names(result):
    return {ex.get("name") for ph in result.get("phases") or [] for ex in ph.get("exercises") or []}


def test_a_uzbek_plan_is_previewed_in_uzbek(monkeypatch):
    client, factory = harness.build(monkeypatch)
    result = current_presentations(harness.plan(), requested="uz")
    english = _english_names(result)
    harness.add_job(factory, job_id="preview-uz", result=result)
    response = client.get("/api/plans/jobs/preview-uz/patient-preview")
    assert response.status_code == 200, response.text
    names = {row.get("exercise_name") for row in response.json().get("exercises") or []}
    assert names and not (names & english), (names, english)


def test_a_requested_language_that_is_not_ready_has_no_preview(monkeypatch):
    client, factory = harness.build(monkeypatch)
    result = current_presentations(harness.plan(), requested="uz", not_ready="uz")
    harness.add_job(factory, job_id="preview-uz-held", result=result)
    response = client.get("/api/plans/jobs/preview-uz-held/patient-preview")
    assert response.status_code == 409 and response.json()["code"] == "PRESENTATION_NOT_READY"


def test_a_visible_held_sentence_cannot_be_previewed_as_patient_delivery(monkeypatch):
    from tests.features.plan_generation.api.test_every_approval_refusal_names_its_reason import _held_sentence_plan

    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="preview-explicit-hold", result=_held_sentence_plan())
    response = client.get("/api/plans/jobs/preview-explicit-hold/patient-preview")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "PRESENTATION_TEXT_HELD"
    assert response.json()["details"] == {"language": "ru", "paths": ["phases.0.goal"]}
