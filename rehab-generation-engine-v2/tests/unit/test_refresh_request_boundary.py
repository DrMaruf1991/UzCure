"""Classify and scan the actual JSON request, including shared registry context."""
import asyncio
from copy import deepcopy
import json
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import presentation_propagation as pp
from app.features.plan_generation.application.presentation_refresh import (
    PresentationRefreshRefused, _assert_private_text_safe, refresh_master_presentations,
)
from tests.unit.test_staging_edit_payload_policy import policy


@pytest.mark.parametrize("value", [
    [{"text": "AUDIT_PERSON_SENTINEL"}],
    {"context": [{"text": "AUDIT_PERSON_SENTINEL"}]},
    {"context": [["AUDIT_PERSON_SENTINEL"]]},
])
def test_private_text_is_checked_inside_every_json_container(value):
    with pytest.raises(PresentationRefreshRefused, match="PRIVACY_REFUSED"):
        _assert_private_text_safe(value, ("AUDIT_PERSON_SENTINEL",))


@pytest.mark.parametrize("extra,provider", [
    ("reviewed_terminology", "openai"),
    ("future_unclassified_context", "openai"),
    (None, "anthropic"),
])
def test_an_actual_unclassified_request_key_or_inactive_provider_never_dispatches(monkeypatch, extra, provider):
    from tests.features.plan_generation.api.review_route_harness import plan

    body = {key: value for key, value in plan().items() if key != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    calls = []

    async def dispatch(request):
        calls.append(request)
        return SimpleNamespace(tool_input={})

    async def injected(*, call, **kwargs):
        payload = {"master_revision": master["revision"], "source": {"entries": {}}}
        if extra is not None:
            payload[extra] = []
        await call(SimpleNamespace(user_message=json.dumps(payload)))
        return p.empty_presentations(master, "ru"), master, None

    monkeypatch.setattr(pp, "propagate", injected)
    with pytest.raises(PresentationRefreshRefused, match="POLICY_REFUSED"):
        asyncio.run(refresh_master_presentations(master=master, requested_language="ru", call=dispatch,
            record=lambda *args: None, deadline=time.monotonic() + 120, policy=policy(), provider=provider))
    assert calls == []


def test_reviewed_terminology_is_one_shared_classified_source_context():
    entries = [{"id": f"e{i}", "path": f"phases.{i}.goal", "source_language": "en",
                "text": "Read document.", "targets": ["ru"]} for i in range(3)]
    reference = {"en": "Read document.", "ru": "Прочитайте документ."}
    master = {"revision": "neutral", "registry_text_bindings": {
        "neutral": {"state": "BOUND", "text_by_language": reference}}}
    sent = []

    async def call(request):
        sent.append(request)
        return SimpleNamespace(tool_input={"translations": {row["id"]: {"ru": reference["ru"]} for row in entries}})

    asyncio.run(pp._translate(entries, master, call, lambda *args: None, SimpleNamespace(calls=[]),
                              time.monotonic() + 120))
    payload = json.loads(sent[0].user_message)
    assert all(policy().classification_of(key) != "UNKNOWN_CLASSIFICATION" for key in payload)
    assert list(payload["source"]["entries"]) == [row["id"] for row in entries]
    assert payload["source"]["reviewed_terminology"] == [reference]
    assert sent[0].user_message.count('"reviewed_terminology"') == 1


@pytest.mark.parametrize("structural_edit", [False, True])
def test_verified_reuse_requires_no_provider_permission_when_nothing_is_dispatched(structural_edit):
    from tests.features.plan_generation.api.review_route_harness import plan
    from tests.unit.refresh_double import author_pairs, confirmed

    body = {key: value for key, value in plan().items() if key != "__meta"}
    body["output_language"] = "en"
    before = p.make_master(body)
    pairs = author_pairs(before)
    previous = p.derive_presentations(master=before, requested="ru", pairs=pairs, fidelity=confirmed(pairs))
    master = before
    if structural_edit:
        body = deepcopy(before["plan"])
        body["phases"][0]["exercises"][0]["sets"] += 1
        master = p.revise_master(body, before)
        previous = p.invalidate_presentations(master, previous, before)
    calls = []

    async def forbidden(request):
        calls.append(request)
        raise AssertionError("Verified reuse must not call a provider")

    views = asyncio.run(refresh_master_presentations(master=master, requested_language="ru", call=forbidden,
        record=lambda *args: None, deadline=time.monotonic() + 120,
        policy=policy(), provider="anthropic", previous_presentations=previous))
    assert calls == []
    assert all(row["state"] == "READY" for row in views["presentations"].values())
