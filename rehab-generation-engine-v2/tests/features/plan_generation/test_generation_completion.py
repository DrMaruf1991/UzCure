"""A persisted clinician draft is not proof that all four presentations finished."""
from copy import deepcopy

import pytest

from tests.features.plan_generation.test_presentation_authority import versioned


@pytest.mark.parametrize("requested", ["en", "ru", "uz", "uz-cyrl"])
def test_saved_draft_with_unavailable_locales_never_reports_complete(monkeypatch, requested):
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    result = versioned(requested)
    views = result["__meta"]["artifact"]["plan_presentations"]["presentations"]
    views["ru"].update(state="UNVERIFIED", reason="semantic_fidelity_not_verified")
    views["uz-cyrl"].update(state="BUDGET_EXHAUSTED", reason="presentation_deadline_reached")
    harness.add_job(factory, job_id="partial-presentations", result=result)

    response = client.get("/api/plans/jobs/partial-presentations")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded"
    # Default unavailable-language reads remain withheld; a deliberate ready English
    # read does not attest four-language completion or authorize patient release.
    if requested == "en":
        assert body["result"]["phases"]  # the English request reads the English master
    else:
        assert not body["result"].get("phases")
        assert body["result"]["__meta"]["presentation"]["not_ready"]["language"] == requested
        english = client.get("/api/plans/jobs/partial-presentations?presentation_language=en").json()
        # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request.
        assert not english["result"].get("phases")
        assert english["result"]["__meta"]["presentation"]["not_ready"]["view_state"] == "NOT_OFFERED"
        assert english["generation_completion"]["state"] == "incomplete"
        assert "PRESENTATION_NOT_READY" in [b["reason"] for b in english["review"]["readiness"]["blockers"]]
    completion = body["generation_completion"]
    assert completion["state"] == "incomplete"
    assert completion["draft_available"] is True
    assert completion["ready_languages"] == ["en"]
    assert completion["initial_generation_complete"] is False
    assert completion["locale_states"]["ru"] == "UNVERIFIED"
    assert completion["locale_states"]["uz-cyrl"] == "BUDGET_EXHAUSTED"
    assert "ru:semantic_fidelity_not_verified" in completion["reasons"]
    assert body["progress_step"] == "presentations_incomplete"
    # Four-language incompleteness is stated by generation_completion above, never
    # by a settled job's dial reading `pending` (job_truth; staging 4df1, 84d10aad:
    # verify complete in the ledger, verifying `pending` on a terminal job).
    assert body["phases"][-1]["state"] != "pending"
    assert body["self_check"]["consistent"] is True, body["self_check"]
    assert body["timing"]["four_language_completion_seconds"] is None
    assert body["timing"]["four_language_slo_met"] is False


def test_claimed_ready_row_with_invalid_content_is_not_completion():
    from app.features.plan_generation.application.generation_completion import generation_completion

    result = versioned("en")
    rows = result["__meta"]["artifact"]["plan_presentations"]["presentations"]
    for language in ("ru", "uz", "uz-cyrl"):
        rows[language]["state"] = "READY"
    completion = generation_completion(result)
    assert completion["state"] == "incomplete"
    assert completion["ready_languages"] == ["en"]
    assert completion["locale_states"]["ru"] == "INVALID"


def test_complete_current_views_cannot_rewrite_original_generation_completion():
    from app.features.plan_generation.application.generation_completion import generation_completion
    from app.features.plan_generation.application.plan_presentations import _authored_texts, content_revision
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation

    result = versioned("en")
    original = deepcopy(result["__meta"]["artifact"])
    master = original["clinical_master"]
    views = deepcopy(original["plan_presentations"])
    for language in ("ru", "uz", "uz-cyrl"):
        # A READY view is written in its own locale's script; English copied into
        # ru/uz/uz-cyrl is INVALID. Synthetic markers, as current_presentations.
        texts = {path: fixture_translation(text, language) for path, text in _authored_texts(master).items()}
        views["presentations"][language].update(
            state="READY", text_by_path=texts,
            revision=content_revision([master["revision"], language, texts]),
        )
    result["__meta"].update(clinical_master=master, plan_presentations=views)
    completion = generation_completion(result)
    assert completion["state"] == "complete"
    assert completion["ready_languages"] == ["en", "ru", "uz", "uz-cyrl"]
    assert completion["initial_generation_complete"] is False
    assert result["__meta"]["artifact"] == original


def test_legacy_result_has_no_four_language_completion_attestation():
    from app.features.plan_generation.application.generation_completion import generation_completion

    completion = generation_completion({"phases": [], "__meta": {}})
    assert completion["state"] == "unavailable"
    assert completion["initial_generation_complete"] is None


def test_terminal_write_persists_partial_draft_and_incomplete_evidence_atomically(monkeypatch):
    import asyncio
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_event import PlanGenerationEvent
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    monkeypatch.setattr("app.services.generation_notifications.queue_completion_notices", lambda *a, **k: None)
    harness.add_job(factory, job_id="partial-write", result=None, status="running", worker_id="owner")
    result = versioned("ru")
    with factory() as db:
        assert asyncio.run(SqlJobRepo(db).mark_succeeded(job_id="partial-write", worker_id="owner", result=result))
    with factory() as db:
        stored = db.get(PlanGenerationJob, "partial-write")
        assert stored.status == "succeeded"
        assert stored.progress_step == "presentations_incomplete"
        assert stored.result_json["__meta"]["generation_completion"]["state"] == "incomplete"
        assert stored.result_json["phases"] == result["phases"]
        event = db.query(PlanGenerationEvent).filter_by(job_id="partial-write", event_type="result_persisted").one()
        assert event.meta["generation_completion"] == "incomplete"
    read = client.get("/api/plans/jobs/partial-write").json()
    assert read["generation_completion"] == result["__meta"]["generation_completion"]


@pytest.mark.parametrize("complete,seconds,expected", [(False, 120, False), (True, 120, True), (True, 241, False), (None, 120, None)])
def test_four_language_slo_requires_complete_original_generation(complete, seconds, expected):
    from tests.unit.test_generation_timing import ORIGIN, at, event
    from app.features.plan_generation.application.generation_timing import generation_timing

    measured = generation_timing(
        created_at=ORIGIN, completed_at=at(seconds), status="succeeded",
        events=[event("queued", "running", 1), event("running", "succeeded", seconds)],
        manual_retry_event="manual_retry", machine_generation_complete=complete,
    )
    assert measured["four_language_slo_met"] is expected
    assert measured["four_language_completion_seconds"] == (seconds if complete else None)


@pytest.mark.parametrize("history", ["missing", "out_of_order", "still_running"])
def test_ready_artifact_without_valid_terminal_history_cannot_claim_latency_success(history):
    from tests.unit.test_generation_timing import ORIGIN, at, event
    from app.features.plan_generation.application.generation_timing import generation_timing

    events = {
        "missing": [],
        "out_of_order": [event("queued", "running", 100), event("running", "succeeded", 50)],
        "still_running": [event("queued", "running", 1)],
    }[history]
    active = history == "still_running"
    measured = generation_timing(
        created_at=ORIGIN, completed_at=None if active else at(120),
        status="running" if active else "succeeded", events=events,
        manual_retry_event="manual_retry", machine_generation_complete=True, now=at(120),
    )
    assert measured["machine_generation_complete"] is True
    assert measured["four_language_completion_seconds"] is None
    assert measured["four_language_slo_met"] is None


@pytest.mark.parametrize("requested", ["ru", "uz", "uz-cyrl"])
def test_explicit_ready_english_cannot_authorize_delivery_of_an_unavailable_requested_locale(requested):
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.domain.errors import JobNotApprovable
    from app.features.plan_generation.application.presentation_authority import project_presentation

    result = versioned(requested)
    displayed, info = project_presentation(result, "en")
    # OWNER-REQUIREMENTS 1: the English read of a non-English plan is refused; what it returns still can never
    # authorize delivery of the unavailable requested locale.
    assert info["not_ready"]["view_state"] == "NOT_OFFERED" and not displayed.get("phases")
    with pytest.raises(JobNotApprovable) as refusal:
        SqlPlanWriter(None)._write_sync(job_id="locale-held", doctor_id=7, clinic_id=11,
            result_json=displayed, approved_by_id=7)
    assert refusal.value.reason == "PRESENTATION_NOT_READY"


def test_a_doctor_draft_is_never_a_complete_generation_whatever_its_locales_say():
    """IA-02 (independent audit, 2026-10-09). A draft's four READY rows are the
    server's typed notice; counting them made a technical stop a machine-
    generation success in the timing/SLO."""
    from app.features.plan_generation.application.generation_completion import generation_completion

    from tests.features.plan_generation.api.review_route_harness import plan
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    body = {key: value for key, value in plan().items() if key != "__meta"}
    result = current_presentations(body)  # four READY locales, in the generated artifact
    artifact = result["__meta"]["artifact"]
    assert generation_completion(deepcopy(result))["initial_generation_complete"] is True  # control
    artifact["delivery"] = "DOCTOR_DRAFT"
    completion = generation_completion(result)
    assert completion["initial_generation_complete"] is False
    # Locale availability is still reported as it is; only the success claim changes.
    assert completion["state"] in {"complete", "incomplete"}
