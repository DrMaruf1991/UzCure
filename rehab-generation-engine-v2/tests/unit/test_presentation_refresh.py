"""No provider requests: post-edit refresh privacy, identity and fidelity gates."""
import asyncio
from copy import deepcopy
import json
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.infrastructure.fixture_provider import in_script
from app.features.plan_generation.application.presentation_refresh import (
    PresentationRefreshRefused, refresh_master_presentations,
)


def run(*, text="Keep the left knee supported.", known=(), policy_allowed=True,
        mutate_master=False, translation_extra="", semantic=True, seconds=90):
    from tests.features.plan_generation.api.review_route_harness import plan
    body = {k:v for k,v in plan().items() if k != "__meta"}
    body["phases"][0]["exercises"][0]["instructions"] = text
    body["output_language"] = "en"
    master = p.make_master(body)
    if mutate_master:
        master["plan"]["phases"][0]["exercises"][0]["sets"] = 999
    original = deepcopy(master)
    calls = []
    # Synthetic unit policy only; this does not supply an operational approval.
    policy = SimpleNamespace(field_classification_map={}, acute_disposition_rules={},
        classification_of=lambda key: "CLINICAL_REQUIRED" if policy_allowed else "UNKNOWN_CLASSIFICATION",
        privacy_policy_for=lambda provider: SimpleNamespace(allowed_classifications={"CLINICAL_REQUIRED"}))

    async def call(request):
        calls.append(request)
        payload = json.loads(request.user_message)
        source = payload["source"]["entries"]
        # One entry-keyed request includes every required target language.
        if request.generation_stage == p.TRANSLATE_STAGE:
            answer = {"translations": {key: {lang: in_script("translated " + value["text"] + translation_extra, lang.replace("_", "-"))
                       for lang in value["targets"]} for key, value in source.items()}}
        else:
            answer = {"faithful": {key: {lang: semantic for lang in values}
                       for key, values in payload["translations"].items()}, "issues": []}
        return SimpleNamespace(tool_input=answer)

    async def perform():
        return await refresh_master_presentations(master=master, requested_language="ru", call=call,
            record=lambda stage, count, response: SimpleNamespace(operation=stage),
            deadline=time.monotonic()+seconds, policy=policy, provider="fixture", known_identifiers=known)
    try:
        result = asyncio.run(perform())
    except PresentationRefreshRefused as exc:
        result = exc.code
    assert master == original
    return result, calls


@pytest.mark.parametrize("kwargs,code", [
    ({"text":"Contact john@example.com."}, "PRESENTATION_REFRESH_PRIVACY_REFUSED"),
    ({"text":"John Smith should keep the left knee supported.", "known":("John Smith",)}, "PRESENTATION_REFRESH_PRIVACY_REFUSED"),
    ({"policy_allowed":False}, "PRESENTATION_REFRESH_POLICY_REFUSED"),
    ({"mutate_master":True}, "PRESENTATION_REFRESH_MASTER_INVALID"),
])
def test_refused_refresh_sends_no_request(kwargs, code):
    result, calls = run(**kwargs)
    assert result == code and calls == []


def test_translator_introduced_identifier_never_reaches_verifier():
    result, calls = run(translation_extra=" Contact john@example.com.")
    assert result == "PRESENTATION_REFRESH_PRIVACY_REFUSED"
    # A single translation; the verification carrying its new identifier is refused.
    assert [request.generation_stage for request in calls] == [p.TRANSLATE_STAGE]


def test_ready_refresh_translates_all_locales_then_verifies_once_and_keeps_master_identity():
    result, calls = run()
    assert result["presentations"]["ru"]["state"] == "READY"
    assert [request.generation_stage for request in calls] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert all(result["presentations"][language]["state"] == "READY" for language in p.LANGUAGES)
    assert all(request.technical_attempt_limit == 1 for request in calls)


def test_semantic_rejection_is_held_by_name_and_never_presented_as_verified():
    # OWNER DECISION 2 (2026-10-16): a sentence the verifier did not confirm is HELD by
    # name and its language is delivered with it marked; approval refuses
    # PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing held is
    # presented as verified. (Previously the whole language closed: measured on staging
    # e6c0b2ef, 8 of 8 withheld locale views were one such sentence.)
    result, calls = run(semantic=False)
    assert len(calls) == 2
    for language in p.LANGUAGES[1:]:
        row = result["presentations"][language]
        assert row["state"] == "READY" and row["reason"] == p.HELD_SENTENCES_REASON, language
        assert row["held_paths"] and set(row["held_paths"]) <= set(row["text_by_path"]), language


def test_expired_refresh_does_not_buy_translation():
    result, calls = run(seconds=2)
    assert calls == [] and result == "PRESENTATION_REFRESH_NORMALIZATION_BUDGET"
