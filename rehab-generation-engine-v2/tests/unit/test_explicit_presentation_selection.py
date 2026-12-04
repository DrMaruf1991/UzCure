"""Explicit readers choose a current presentation, never a different language."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.presentation_authority import (
    master_body, project_presentation, presentation_blocker,
)
from tests.features.plan_generation.api import review_route_harness as h

LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


def ready_result(requested):
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    result = h.plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    texts = set(p.presentation_texts(master["plan"]).values())
    pairs = {text: {lang: fixture_translation(text, lang) for lang in LANGUAGES[1:]} for text in texts}
    fidelity = {text: dict.fromkeys(LANGUAGES[1:], True) for text in texts}
    views = p.derive_presentations(master=master, requested=requested, pairs=pairs, fidelity=fidelity)
    assert all(row["state"] == "READY" for row in views["presentations"].values())
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    return result, master, views


def read(monkeypatch, result, selected):
    client, factory = h.build(monkeypatch)
    h.add_job(factory, job_id="explicit-view", result=result, outcome="draft_incomplete")
    query = "" if selected is None else f"?presentation_language={selected}"
    response = client.get("/api/plans/jobs/explicit-view" + query)
    assert response.status_code == 200, response.text
    return response.json()


def assert_withheld(job, selected, state=None):
    assert job["output_language"] == selected
    result = job["result"]
    assert not {"phases", "plan_metadata", "medication_schedule", "goals"}.intersection(result)
    info = result["__meta"]["presentation"]
    assert info["displayed_language"] == info["requested_view_language"] == selected
    assert info["editable"] is False
    assert info["not_ready"]["language"] == selected
    assert info["not_ready"]["state"] == "NOT_READY"
    if state:
        assert info["not_ready"]["view_state"] == state


@pytest.mark.parametrize("requested", LANGUAGES)
@pytest.mark.parametrize("selected", LANGUAGES)
def test_actual_get_honors_all_sixteen_explicit_ready_selections(monkeypatch, requested, selected):
    result, master, views = ready_result(requested)
    original = deepcopy(result)
    job = read(monkeypatch, result, selected)
    info = job["result"]["__meta"]["presentation"]
    if selected == "en" and requested != "en":
        # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request.
        assert info["not_ready"]["view_state"] == "NOT_OFFERED" and info["not_ready"]["reason"] == "english_not_served"
        assert "plan_metadata" not in job["result"] and result == original
        assert presentation_blocker(result) is None          # the plan itself stays releasable in its languages
        return
    assert job["output_language"] == info["displayed_language"] == info["requested_view_language"] == selected
    assert info["requested_language"] == requested
    assert info["view_state"] == "READY" and info["not_ready"] is None
    assert set(info["available_languages"]) == set(LANGUAGES)
    expected = p.materialize_presentation(master, views["presentations"][selected], expected_language=selected)
    assert job["result"]["plan_metadata"]["diagnosis_short"] == expected["plan_metadata"]["diagnosis_short"]
    assert result == original
    assert presentation_blocker(result) is None
    assert master_body(result)["plan_metadata"] == master["plan"]["plan_metadata"]


@pytest.mark.parametrize("requested", LANGUAGES)
@pytest.mark.parametrize("selected", LANGUAGES)
@pytest.mark.parametrize("state", ("MISSING", "UNVERIFIED", "STALE"))
def test_actual_get_withholds_each_unavailable_selected_view(monkeypatch, requested, selected, state):
    result, master, views = ready_result(requested)
    views["presentations"][selected].update(state=state, reason="not_verified")
    job = read(monkeypatch, result, selected)
    if selected == "en" and requested != "en":
        # OWNER-REQUIREMENTS 1: a ru/uz/uz-Cyrl plan is never served in English, not on an explicit request: refused before any state.
        assert job["result"]["__meta"]["presentation"]["not_ready"]["view_state"] == "NOT_OFFERED"
        assert presentation_blocker(result) is not None
        return
    assert_withheld(job, selected, state)
    assert selected not in job["result"]["__meta"]["presentation"]["available_languages"]
    assert presentation_blocker(result) is not None
    if selected == "en":
        with pytest.raises((ValueError, KeyError, TypeError)):
            master_body(result)


@pytest.mark.parametrize("requested", LANGUAGES[1:])
def test_default_nonenglish_read_is_withheld_without_english_fallback(monkeypatch, requested):
    result, _, views = ready_result(requested)
    views["presentations"][requested].update(state="UNVERIFIED")
    assert_withheld(read(monkeypatch, result, None), requested, "UNVERIFIED")


@pytest.mark.parametrize("selected", LANGUAGES)
@pytest.mark.parametrize("fault", ("wrong_language", "wrong_revision", "wrong_master", "malformed_row"))
def test_actual_get_withholds_invalid_current_row(monkeypatch, selected, fault):
    result, _, views = ready_result("uz")
    row = views["presentations"][selected]
    if fault == "wrong_language":
        row["language"] = next(lang for lang in LANGUAGES if lang != selected)
    elif fault == "wrong_revision":
        row["revision"] = "0" * 64
    elif fault == "wrong_master":
        row["master_revision"] = "0" * 64
    else:
        views["presentations"][selected] = ["malformed"]
    assert_withheld(read(monkeypatch, result, selected), selected)


@pytest.mark.parametrize("fault", ("null", "list", "no_revision", "bad_revision", "invalid_plan"))
def test_actual_get_declared_invalid_master_never_downgrades_to_historical(monkeypatch, fault):
    result, master, views = ready_result("uz")
    broken = deepcopy(master)
    if fault == "null":
        broken = None
    elif fault == "list":
        broken = ["invalid"]
    elif fault == "no_revision":
        del broken["revision"]
    elif fault == "bad_revision":
        broken["revision"] = "not-a-revision"
    else:
        broken["plan"] = ["not-a-plan"]
    result["__meta"].update(clinical_master=broken, plan_presentations=deepcopy(views))
    assert_withheld(read(monkeypatch, result, "en"), "en", "INVALID")
    with pytest.raises((ValueError, KeyError, TypeError)):
        master_body(result)


@pytest.mark.parametrize("selected", ("en", "ru", "uz-cyrl"))
def test_pending_edit_is_not_a_foreign_selected_presentation(monkeypatch, selected):
    from app.features.plan_generation.application.localized_edit import pending_master, mark_presentations_pending
    result, master, views = ready_result("ru")
    body = deepcopy(master["plan"])
    body["plan_metadata"]["diagnosis_short"] = "Saqlangan qoralama"
    current = pending_master(p.make_master(body), language="uz", body=body,
                             pending={"plan_metadata.diagnosis_short": "Saqlangan qoralama"}, saved={}, mapped={})
    result["__meta"].update(clinical_master=current, plan_presentations=deepcopy(views))
    mark_presentations_pending(result["__meta"]["plan_presentations"], current)
    assert_withheld(read(monkeypatch, result, selected), selected, "STALE")


def test_pending_own_language_draft_and_historical_absence_remain_recoverable():
    from app.features.plan_generation.application.localized_edit import pending_master, mark_presentations_pending
    result, master, views = ready_result("ru")
    body = deepcopy(master["plan"])
    body["plan_metadata"]["diagnosis_short"] = "Saqlangan qoralama"
    current = pending_master(p.make_master(body), language="uz", body=body,
                             pending={"plan_metadata.diagnosis_short": "Saqlangan qoralama"}, saved={}, mapped={})
    result["__meta"].update(clinical_master=current, plan_presentations=deepcopy(views))
    mark_presentations_pending(result["__meta"]["plan_presentations"], current)
    projected, info = project_presentation(result, "uz")
    assert projected["output_language"] == "uz" and info["editable"] is True
    assert info["view_state"] == "STALE" and info["available_languages"] == []
    assert presentation_blocker(result) is not None
    legacy = h.plan()
    assert project_presentation(legacy, "en") == (legacy, None)


@pytest.mark.parametrize("fault", ("requested_list", "state_list", "pending_language", "pending_texts"))
def test_malformed_presentation_fields_produce_typed_refusal_not_server_error(monkeypatch, fault):
    result, master, views = ready_result("uz")
    if fault == "requested_list":
        views["requested_language"] = ["uz"]
    elif fault == "state_list":
        views["presentations"]["en"]["state"] = ["READY"]
    else:
        master[p.LOCALIZED_EDIT_KEY] = {"language": "not-supported" if fault == "pending_language" else "uz",
                                      "text_by_path": {"plan_metadata.diagnosis_short": "Saqlangan qoralama"},
                                      "view_text_by_path": ["malformed"] if fault == "pending_texts" else {}}
        master["revision"] = p.master_revision_of(master)
    selected = None if fault.startswith("pending_") else "en"
    job = read(monkeypatch, result, selected)
    assert not job["result"].get("phases")
    info = job["result"]["__meta"]["presentation"]
    assert info["editable"] is False and info["not_ready"]["state"] == "NOT_READY"


@pytest.mark.parametrize("requested", LANGUAGES)
def test_writer_selects_original_patient_language_after_deliberate_english_read(monkeypatch, requested):
    from app.features.plan_generation.application import presentation_authority as authority
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

    result, _, _ = ready_result(requested)
    english, info = project_presentation(result, "en")
    assert info["displayed_language"] == "en"
    real_project = authority.project_presentation
    selected = []

    def record_selection(body, language=None):
        projected, presentation = real_project(body, language)
        selected.append((language, projected["output_language"], presentation["displayed_language"]))
        return projected, presentation

    class StopBeforeDatabase(Exception):
        pass

    def stop(**scope):
        raise StopBeforeDatabase

    monkeypatch.setattr(authority, "project_presentation", record_selection)
    writer = SqlPlanWriter(None)
    monkeypatch.setattr(writer, "_resolve_patient_id", stop)
    with pytest.raises(StopBeforeDatabase):
        writer._write_sync(job_id="fixture-only", doctor_id=7, clinic_id=11,
                           result_json=english, approved_by_id=7)
    assert selected == [(requested, requested, requested)]


@pytest.mark.parametrize("fault", ("row_list", "rows_list"))
def test_pending_current_view_malformed_rows_cannot_crash_or_grant_draft_authority(monkeypatch, fault):
    from app.features.plan_generation.application.localized_edit import pending_master, mark_presentations_pending
    result, master, views = ready_result("ru")
    body = deepcopy(master["plan"])
    body["plan_metadata"]["diagnosis_short"] = "Saqlangan qoralama"
    current = pending_master(p.make_master(body), language="uz", body=body,
                             pending={"plan_metadata.diagnosis_short": "Saqlangan qoralama"}, saved={}, mapped={})
    result["__meta"].update(clinical_master=current, plan_presentations=deepcopy(views))
    mark_presentations_pending(result["__meta"]["plan_presentations"], current)
    if fault == "row_list":
        result["__meta"]["plan_presentations"]["presentations"]["uz"] = ["invalid"]
    else:
        result["__meta"]["plan_presentations"]["presentations"] = ["invalid"]
    assert_withheld(read(monkeypatch, result, "uz"), "uz", "INVALID")


@pytest.mark.parametrize("fault", ("text_nonstring", "view_nonstring", "empty_pending", "mismatched_pending", "incomplete_view"))
def test_pending_draft_requires_the_complete_coherent_saved_text_contract(monkeypatch, fault):
    from app.features.plan_generation.application.localized_edit import pending_master, mark_presentations_pending
    result, master, views = ready_result("ru")
    body = deepcopy(master["plan"])
    path = "plan_metadata.diagnosis_short"
    body["plan_metadata"]["diagnosis_short"] = "Saqlangan qoralama"
    current = pending_master(p.make_master(body), language="uz", body=body,
                             pending={path: "Saqlangan qoralama"}, saved={}, mapped={})
    pending = current[p.LOCALIZED_EDIT_KEY]
    if fault == "text_nonstring":
        pending["text_by_path"][path] = 42
    elif fault == "view_nonstring":
        pending["view_text_by_path"][path] = 42
    elif fault == "empty_pending":
        pending["text_by_path"] = {}
    elif fault == "mismatched_pending":
        pending["text_by_path"][path] = "Other saved text"
    else:
        del pending["view_text_by_path"][path]
    current["revision"] = p.master_revision_of(current)
    result["__meta"].update(clinical_master=current, plan_presentations=deepcopy(views))
    mark_presentations_pending(result["__meta"]["plan_presentations"], current)
    assert_withheld(read(monkeypatch, result, "uz"), "uz", "INVALID")
    with pytest.raises(ValueError):
        master_body(result)
