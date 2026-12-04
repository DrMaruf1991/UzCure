"""A viewed translation is never an editable or deliverable English master."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.plan_presentations import (
    make_master, empty_presentations, content_revision,
)
from app.features.plan_generation.application.approval_readiness import approval_blockers


def _not_ready_core(value):
    """The four classic not_ready keys; c635379/ecfa0d1 added the B2 sentences, attestation_pending and
    last_attestation, checked for their types (Fable audit 8: the exact-dict asserts were their victims)."""
    assert isinstance(value.get("sentences"), list) and isinstance(value.get("attestation_pending"), bool)
    assert "last_attestation" in value
    return {key: value[key] for key in ("state", "language", "view_state", "reason")}


def versioned(requested="ru"):
    from tests.features.plan_generation.api.review_route_harness import plan
    result = plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = make_master(body)
    result["__meta"].setdefault("artifact", {}).update(
        clinical_master=master, plan_presentations=empty_presentations(master, requested)
    )
    return result


def test_missing_requested_view_blocks_actual_approval_readiness():
    result = versioned()
    blockers = approval_blockers(status="succeeded", result=result, episode_status="open",
        current_revision=0, expected_edit_count=0)
    assert "PRESENTATION_NOT_READY" in [b.reason for b in blockers]


def test_legacy_stays_readable_but_cannot_bypass_new_approval():
    from app.features.plan_generation.application.presentation_authority import project_presentation
    result = versioned()
    del result["__meta"]["artifact"]["clinical_master"]
    del result["__meta"]["artifact"]["plan_presentations"]
    blockers = approval_blockers(status="succeeded", result=result, episode_status="open",
        current_revision=0, expected_edit_count=0)
    assert "PRESENTATION_NOT_READY" in [b.reason for b in blockers]
    projected, presentation = project_presentation(result, "en")
    assert projected == result and presentation is None


def test_an_edit_of_a_view_that_is_not_current_is_refused():
    from app.features.plan_generation.application.presentation_authority import validate_master_edit
    from app.features.plan_generation.domain.errors import JobNotApprovable
    result = versioned()
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    with pytest.raises(JobNotApprovable) as error:
        validate_master_edit(result, edited_language="ru", expected_master_revision=revision)
    assert error.value.reason == "PRESENTATION_NOT_READY"
    assert error.value.details == {"language": "ru", "state": "MISSING"}
    with pytest.raises(JobNotApprovable) as unnamed:
        validate_master_edit(result, edited_language=None, expected_master_revision=revision)
    assert unnamed.value.reason == "MASTER_EDIT_REQUIRED"


def test_stale_master_edit_is_refused():
    from app.features.plan_generation.application.presentation_authority import validate_master_edit
    from app.features.plan_generation.domain.errors import JobNotApprovable
    with pytest.raises(JobNotApprovable) as error:
        validate_master_edit(versioned(), edited_language="en", expected_master_revision="a" * 64)
    assert error.value.reason == "STALE_MASTER_REVISION"


def test_master_edit_invalidates_views_preserving_generated_evidence():
    from app.features.plan_generation.application.presentation_authority import refresh_master_after_edit, project_presentation
    before = versioned()
    signed = deepcopy(before["__meta"]["artifact"])
    edited = deepcopy(before)
    edited["phases"][0]["exercises"][0]["name"] = "Changed by doctor"
    refresh_master_after_edit(before, edited)
    assert edited["__meta"]["artifact"] == signed
    active = edited["__meta"]["clinical_master"]
    assert active["revision"] != signed["clinical_master"]["revision"]
    assert active["revision"] == make_master(active["plan"])["revision"]
    assert edited["__meta"]["master_authority"] == "doctor_edit"
    for language in ("ru", "uz", "uz-cyrl"):
        assert edited["__meta"]["plan_presentations"]["presentations"][language]["state"] == "STALE"
    # LANG-2: the stale Russian view is withheld, never the English master as the plan;
    # the doctor's English edit is read as English.
    view, info = project_presentation(edited, "ru")
    assert info["displayed_language"] == view["output_language"] == "ru"
    assert info["requested_state"] == "STALE" and info["not_ready"]["view_state"] == "STALE"
    assert "phases" not in view
    # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request: the English read of this Russian plan is refused; the master itself carries the edit.
    english, english_info = project_presentation(edited, "en")
    assert english_info["not_ready"]["view_state"] == "NOT_OFFERED" and "phases" not in english
    from app.features.plan_generation.application.presentation_authority import master_body
    assert master_body(edited)["phases"][0]["exercises"][0]["name"] == "Changed by doctor"
    assert active["plan"]["phases"][0]["exercises"][0]["name"] == "Changed by doctor"


def test_review_only_edit_keeps_master_revision():
    from app.features.plan_generation.application.presentation_authority import refresh_master_after_edit
    before = versioned("en")
    edited = deepcopy(before)
    edited["__meta"]["source_preparation_review"] = {"state": "REVIEWED"}
    refresh_master_after_edit(before, edited)
    assert "clinical_master" not in edited["__meta"]


def test_invalid_ready_row_is_blocked_not_silently_delivered():
    from app.features.plan_generation.application.presentation_authority import presentation_blocker
    result = versioned()
    result["__meta"]["artifact"]["plan_presentations"]["presentations"]["ru"]["state"] = "READY"
    assert presentation_blocker(result)["state"] == "INVALID"


def test_http_view_and_edit_bind_current_master(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness
    client, factory = harness.build(monkeypatch)
    result = versioned()
    harness.add_job(factory, job_id="presentation-edit", result=result)
    response = client.get("/api/plans/jobs/presentation-edit?presentation_language=en")
    assert response.status_code == 200, response.text
    job = response.json()
    info = job["result"]["__meta"]["presentation"]
    assert info["requested_language"] == "ru"
    # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request.
    assert info["not_ready"]["view_state"] == "NOT_OFFERED" and not job["result"].get("phases")
    assert "PRESENTATION_NOT_READY" in [b["reason"] for b in job["review"]["readiness"]["blockers"]]
    assert "clinical_master" not in job["result"]["__meta"]
    from app.features.plan_generation.application.presentation_authority import master_body
    edited = {**{k: v for k, v in deepcopy(master_body(result)).items() if k != "__meta"},
              "__meta": deepcopy(job["result"]["__meta"])}
    edited["phases"][0]["exercises"][0]["name"] = "Doctor revision"
    payload = {"edited_result": edited, "expected_edit_count": 0,
        "edited_language": "ru", "expected_master_revision": info["master_revision"]}
    refused = client.post("/api/plans/jobs/presentation-edit/edit", json=payload)
    assert refused.status_code == 409, refused.text
    # A body labelled Russian while no Russian presentation is current is not
    # an edit of anything the doctor was shown: refused, nothing stored.
    assert "PRESENTATION_NOT_READY" in refused.text
    payload["edited_language"] = "en"
    accepted = client.post("/api/plans/jobs/presentation-edit/edit", json=payload)
    assert accepted.status_code == 200, accepted.text
    refreshed = client.get("/api/plans/jobs/presentation-edit?presentation_language=en").json()
    assert refreshed["result"]["__meta"]["presentation"]["master_revision"] != info["master_revision"]
    assert refreshed["result"]["__meta"]["presentation"]["requested_state"] == "STALE"
    assert refreshed["result"]["__meta"]["presentation"]["not_ready"]["view_state"] == "NOT_OFFERED"
    assert not refreshed["result"].get("phases")      # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request
    russian = client.get("/api/plans/jobs/presentation-edit?presentation_language=ru").json()
    assert "phases" not in russian["result"], "the English edit is never served as the Russian plan"


def test_writer_refuses_missing_presentation_before_any_database_write():
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.domain.errors import JobNotApprovable
    with pytest.raises(JobNotApprovable) as error:
        SqlPlanWriter(None)._write_sync(job_id="unavailable", doctor_id=7, clinic_id=11,
            result_json=versioned(), approved_by_id=7)
    assert error.value.reason == "PRESENTATION_NOT_READY"


def test_explicit_missing_view_is_distinct_from_delivery_locale():
    from app.features.plan_generation.application.presentation_authority import project_presentation
    result = versioned("en")
    _, info = project_presentation(result, "uz")
    assert info["requested_language"] == "en"
    assert info["requested_state"] == "READY"
    assert info["requested_view_language"] == "uz"
    assert info["view_state"] == "MISSING"
    # LANG-2: a non-English view is its language or withheld.
    assert info["displayed_language"] == "uz" and info["not_ready"]["view_state"] == "MISSING"


def test_approval_requires_exact_master_hash_not_only_integer_revision():
    result = versioned("en")
    kwargs = dict(status="succeeded", result=result, episode_status="open",
        current_revision=0, expected_edit_count=0, require_master_revision=True)
    assert "STALE_MASTER_REVISION" in [b.reason for b in approval_blockers(**kwargs)]
    revision = result["__meta"]["artifact"]["clinical_master"]["revision"]
    assert "STALE_MASTER_REVISION" not in [b.reason for b in approval_blockers(**kwargs, expected_master_revision=revision)]


@pytest.mark.parametrize("requested", ["ru", "uz", "uz-cyrl"])
def test_english_row_under_translated_key_is_never_ready_or_deliverable(requested):
    from app.features.plan_generation.application.presentation_authority import presentation_blocker, project_presentation
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.domain.errors import JobNotApprovable

    result = versioned(requested)
    rows = result["__meta"]["artifact"]["plan_presentations"]["presentations"]
    rows[requested] = deepcopy(rows["en"])
    assert presentation_blocker(result) == {"language": requested, "state": "INVALID"}
    projected, info = project_presentation(result, requested)
    # LANG-2: withheld in the requested language, never the English row under its key.
    assert info["displayed_language"] == projected["output_language"] == requested
    assert info["requested_state"] == info["view_state"] == "INVALID"
    assert _not_ready_core(info["not_ready"]) == {"state": "NOT_READY", "language": requested, "view_state": "INVALID",
                                 "reason": "canonical_english"}
    assert "phases" not in projected
    assert requested not in info["available_languages"]
    with pytest.raises(JobNotApprovable) as refusal:
        SqlPlanWriter(None)._write_sync(job_id="locale-swapped", doctor_id=7, clinic_id=11,
            result_json=projected, approved_by_id=7)
    assert refusal.value.reason == "PRESENTATION_NOT_READY"


@pytest.mark.parametrize("requested", ["ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("corruption", ["unknown_language", "stale_row", "stale_set"])
def test_invalid_locale_evidence_never_appears_available(requested, corruption):
    from app.features.plan_generation.application.presentation_authority import presentation_blocker, project_presentation
    from app.features.plan_generation.application.plan_presentations import presentation_texts
    from app.features.plan_generation.application.generation_completion import generation_completion

    result = versioned(requested)
    artifact = result["__meta"]["artifact"]
    master, views = artifact["clinical_master"], artifact["plan_presentations"]
    texts = presentation_texts(master["plan"])
    row = views["presentations"][requested]
    row.update(state="READY", text_by_path=texts,
        revision=content_revision([master["revision"], requested, texts]))
    if corruption == "unknown_language":
        row["language"] = "xx"
        row["revision"] = content_revision([master["revision"], "xx", texts])
    elif corruption == "stale_row":
        row["master_revision"] = "old-master"
    else:
        views["master_revision"] = "old-master"
    assert presentation_blocker(result)["state"] == "INVALID"
    projected, info = project_presentation(result, requested)
    assert projected["output_language"] == info["displayed_language"] == requested
    assert info["not_ready"]["state"] == "NOT_READY" and "phases" not in projected
    assert requested not in info["available_languages"]
    assert generation_completion(result)["locale_states"][requested] == "INVALID"


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_candidate_projection_cannot_mislabel_english_row(language):
    from app.features.plan_generation.application.candidate_runner import presented_plan_body

    artifact = versioned(language)["__meta"]["artifact"]
    views = artifact["plan_presentations"]
    views["displayed_language"] = language
    views["presentations"][language] = deepcopy(views["presentations"]["en"])
    with pytest.raises(ValueError, match="presentation language mismatch"):
        presented_plan_body(artifact, language)


@pytest.mark.parametrize("asked", ["ru", "uz", "uz-cyrl"])
def test_a_view_that_is_not_ready_is_never_served_silently(asked):
    """W4 + LANG-2: an unready view is never served at all, silently or not: the read is in the
    asked language with no plan body and a typed NOT_READY state, per locale."""
    from app.features.plan_generation.application.presentation_authority import project_presentation

    projected, info = project_presentation(versioned("en"), asked)
    assert projected["output_language"] == info["displayed_language"] == asked
    assert info["fallback"] is None and "phases" not in projected
    assert _not_ready_core(info["not_ready"]) == {"state": "NOT_READY", "language": asked, "view_state": "MISSING",
                                 "reason": "not_attempted"}
    assert info["locale_states"]["en"] == "READY" and info["locale_states"][asked] == "MISSING"


def test_a_ready_view_has_no_fallback():
    from app.features.plan_generation.application.presentation_authority import project_presentation

    _, info = project_presentation(versioned("en"), "en")
    assert info["fallback"] is None and info["locale_states"]["en"] == "READY"
