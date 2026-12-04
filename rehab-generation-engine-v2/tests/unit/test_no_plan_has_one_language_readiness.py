"""One job read states one language readiness (staging 706f/61b8, engine 4a69ef3).

A technical-stop draft carries four READY typed-notice rows. generation_completion
said MISSING x4 (no_plan_generated) while __meta.presentation said READY x4 and
view READY; the served self_check reported language_readiness_disagrees and
ready_view_without_plan. Both contracts now read the one rule (has_plan).
"""
from app.features.plan_generation.application import generation_completion as gc
from app.features.plan_generation.application import presentation_authority as pa
from app.features.plan_generation.application.job_truth import self_check

LANGS = list(gc.LANGUAGES)


def _shape(monkeypatch, phases):
    views = {"master_revision": "r1", "requested_language": "en",
             "presentations": {lang: {"state": "READY", "revision": "v" + lang} for lang in LANGS}}
    master = {"revision": "r1", "plan": {}}
    monkeypatch.setattr(gc, "active_contract", lambda result: (master, views))
    monkeypatch.setattr(pa, "active_contract", lambda result: (master, views))
    monkeypatch.setattr(pa, "pending_localized_edit", lambda master: None)
    monkeypatch.setattr(gc, "materialize_presentation", lambda *a, **k: {})
    monkeypatch.setattr(pa, "materialize_presentation", lambda *a, **k: {})
    monkeypatch.setattr(pa, "_requested_state", lambda master, views: "READY")
    result = {"phases": phases, "__meta": {"safety": {"doctor_draft": {"cause": "GENERATION_DRAFT_JOB_LIMIT"}}}}
    return result, master, views


def test_a_draft_with_no_plan_has_no_ready_language_in_either_contract(monkeypatch):
    result, master, views = _shape(monkeypatch, [])
    info = pa._presentation_info(result, master, views, "en", "READY")
    completion = gc.generation_completion(result)
    assert info["plan_available"] is False and completion["plan_available"] is False
    assert info["available_languages"] == [] == completion["ready_languages"]
    assert info["locale_states"] == completion["locale_states"] == dict.fromkeys(LANGS, "MISSING")
    assert info["view_state"] == "MISSING" and info["no_plan_reason"] == gc.NO_PLAN_REASON
    body = {"generation_completion": completion, "result": {"__meta": {"presentation": info}}}
    assert self_check(body)["consistent"] is True, self_check(body)


def test_the_doctor_can_still_write_the_plan(monkeypatch):
    result, master, views = _shape(monkeypatch, [])
    _, info = pa._project_view(result, "en")
    assert info["editable"] is True and info["plan_available"] is False


def test_a_plan_keeps_its_ready_languages(monkeypatch):
    result, master, views = _shape(monkeypatch, [{"phase": 1}])
    info = pa._presentation_info(result, master, views, "en", "READY")
    assert info["plan_available"] is True
    assert info["available_languages"] == LANGS
    assert info["locale_states"] == dict.fromkeys(LANGS, "READY")
    assert "no_plan_reason" not in info
