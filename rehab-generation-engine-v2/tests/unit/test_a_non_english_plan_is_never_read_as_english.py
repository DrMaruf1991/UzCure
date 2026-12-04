"""LANG-2: for a non-English request, the English master is never what the doctor reviews.

MEASURED on staging (2026-10-11, all 4 stored jobs requested in ru/uz/uz-Cyrl whose presentation
was not READY): plan_presentations.empty_presentations set displayed_language "en", switched to the
requested language only when READY, and the read (presentation_authority.project_presentation)
served the English master body with displayed_language "en" and output_language "en": doctors got
the English master as their plan.

The presentation contract on read: a non-English view is shown in that language or not at all.
When it is not READY the read carries no plan body and states it as a typed state,
``__meta.presentation.not_ready`` = {state: NOT_READY, language, view_state, reason}; the job's
``output_language`` and ``displayed_language`` are the requested language. Approval stays refused
(PRESENTATION_NOT_READY). An English request, and an explicit English read, are unchanged.
"""
from __future__ import annotations

from copy import deepcopy

import pytest

from app.features.plan_generation.application import plan_presentations as p

NON_ENGLISH = ("ru", "uz", "uz-cyrl")


def _not_ready_core(value):
    """The four classic not_ready keys; c635379/ecfa0d1 added the B2 sentences, attestation_pending and
    last_attestation, checked for their types (Fable audit 8: the exact-dict asserts were their victims)."""
    assert isinstance(value.get("sentences"), list) and isinstance(value.get("attestation_pending"), bool)
    assert "last_attestation" in value
    return {key: value[key] for key in ("state", "language", "view_state", "reason")}


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _job(monkeypatch, requested, state):
    from tests.features.plan_generation.api import review_route_harness as harness

    client, factory = harness.build(monkeypatch)
    result = harness.plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    views = p.empty_presentations(master, requested)
    if state == "UNVERIFIED":
        views["presentations"][requested].update(state="UNVERIFIED", reason="semantic_fidelity_not_verified")
    if state == "READY":
        from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation

        texts = set(p.presentation_texts(master["plan"]).values())
        pairs = {text: {lang: fixture_translation(text, lang) for lang in NON_ENGLISH} for text in texts}
        fidelity = {text: dict.fromkeys(NON_ENGLISH, True) for text in texts}
        views = p.derive_presentations(master=master, requested=requested, pairs=pairs, fidelity=fidelity)
        assert views["presentations"][requested]["state"] == "READY", views["presentations"][requested]
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    harness.add_job(factory, job_id="lang2-job", result=result)
    english = {text for text in p.presentation_texts(master["plan"]).values() if len(text.split()) > 2}
    assert english, "the synthetic master carries English sentences"
    return client, english


@pytest.mark.parametrize("state", ["MISSING", "UNVERIFIED"])
@pytest.mark.parametrize("requested", NON_ENGLISH)
def test_a_non_english_plan_that_is_not_ready_is_never_read_as_english(monkeypatch, requested, state):
    client, english = _job(monkeypatch, requested, state)
    for query, language in (("", requested), (f"?presentation_language={requested}", requested)):
        job = client.get(f"/api/plans/jobs/lang2-job{query}").json()
        presentation = job["result"]["__meta"]["presentation"]
        assert presentation["displayed_language"] == language
        assert job["output_language"] == language
        assert _not_ready_core(presentation["not_ready"]) == {
            "state": "NOT_READY", "language": language, "view_state": state,
            "reason": "semantic_fidelity_not_verified" if state == "UNVERIFIED" else "not_attempted",
        }
        assert presentation["fallback"] is None
        assert not presentation["editable"]
        served = set(_strings(job["result"]))
        assert not (english & served), sorted(english & served)[:3]
        assert not job["result"].get("phases")


def test_another_non_english_view_of_the_plan_is_withheld_the_same_way(monkeypatch):
    client, english = _job(monkeypatch, "ru", "MISSING")
    job = client.get("/api/plans/jobs/lang2-job?presentation_language=uz-Cyrl").json()
    presentation = job["result"]["__meta"]["presentation"]
    assert (presentation["displayed_language"], presentation["not_ready"]["language"]) == ("uz-cyrl", "uz-cyrl")
    assert not (english & set(_strings(job["result"])))


def test_an_english_request_is_unchanged(monkeypatch):
    client, english = _job(monkeypatch, "en", "MISSING")
    for query in ("", "?presentation_language=en"):
        job = client.get(f"/api/plans/jobs/lang2-job{query}").json()
        presentation = job["result"]["__meta"]["presentation"]
        assert (presentation["displayed_language"], job["output_language"], presentation["not_ready"]) == ("en", "en", None)
        assert english <= set(_strings(job["result"]))


@pytest.mark.parametrize("state", ["READY", "MISSING", "UNVERIFIED"])
@pytest.mark.parametrize("requested", NON_ENGLISH)
def test_explicit_english_read_of_a_non_english_plan_is_refused(monkeypatch, requested, state):
    """OWNER-REQUIREMENTS 1 (binding): a plan requested in ru, uz or uz-Cyrl is NEVER served in English, not
    as a fallback and NOT ON AN EXPLICIT REQUEST. This test pinned the opposite (an explicit English read
    served the English master); it now pins the owner's rule: a typed refusal, no plan body, no English text."""
    client, english = _job(monkeypatch, requested, state)
    job = client.get("/api/plans/jobs/lang2-job?presentation_language=en").json()
    presentation = job["result"]["__meta"]["presentation"]
    assert presentation["requested_language"] == requested
    assert presentation["requested_view_language"] == "en"
    assert presentation["not_ready"]["view_state"] == "NOT_OFFERED"
    assert presentation["not_ready"]["reason"] == "english_not_served"
    assert not job["result"].get("phases")
    assert not (english & set(_strings(job["result"])))


def test_a_non_english_plan_that_is_not_ready_is_still_refused_approval(monkeypatch):
    from tests.features.plan_generation.api.current_plan_fixture import review_fields

    client, _ = _job(monkeypatch, "ru", "MISSING")
    response = client.post("/api/plans/jobs/lang2-job/approve",
                           json={**review_fields(client, "lang2-job"), "expected_edit_count": 0})
    assert response.status_code == 409
    assert "PRESENTATION_NOT_READY" in response.text
