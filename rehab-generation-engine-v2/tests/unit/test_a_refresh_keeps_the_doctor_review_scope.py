"""A refreshed view set is COMPLETE: the four body rows AND the doctor-facing review scope.

presentation_propagation.propagate used to build the refreshed views from
derive_presentations alone; application/presentation_refresh re-attached the previous
review scope after the fact (Fable audit 7 F2) - two writers of one view set, the
second untested. The view-set writer now carries the review scope itself (`review`),
so no caller can publish a view set without it: a plan-sentence edit changes no review
text and the rows travel unchanged, and a held review sentence (decision 2) is checked
and resolved here like a body sentence.
"""

import asyncio
import json
import time
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.plan_presentations import LANGUAGES, _verified_texts, reusable_texts
from app.features.plan_generation.application.presentation_propagation import propagate
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_a_doctor_edits_in_the_language_they_read import Provider, edit, ready_result
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: F401 (fixture)

REVIEW = {"scope": "doctor_review", "languages": {
    lang: {"state": "READY", "text_by_disclosure": {"d0": text}, "text_by_requirement": {}, "unverified_detail": []}
    for lang, text in (("ru", "Аллергии не указаны."), ("uz", "Allergiyalar koʻrsatilmagan."),
                       ("uz-cyrl", "Аллергиялар кўрсатилмаган."))}}


def _propagate(stored, provider, *, review):
    master = stored["__meta"]["clinical_master"]
    views = stored["__meta"]["plan_presentations"]
    reuse = {lang: reusable_texts(master, _verified_texts(master, views, lang) or {}) for lang in LANGUAGES[1:]}
    return asyncio.run(propagate(master=master, requested="uz-cyrl", reuse=reuse, call=provider,
                                 record=lambda *a: None, outcome=SimpleNamespace(calls=[]),
                                 deadline=time.monotonic() + 200, review=review))


def test_a_plan_sentence_edit_carries_the_review_scope_unchanged():
    result = ready_result("uz-cyrl")
    result["__meta"]["plan_presentations"]["review"] = deepcopy(REVIEW)
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    assert stored["__meta"]["plan_presentations"].get("review") == REVIEW, "invalidation keeps the review scope"
    views, _final, _provenance = _propagate(stored, Provider(), review=stored["__meta"]["plan_presentations"]["review"])
    assert views.get("review") == REVIEW, "the refreshed views dropped the doctor-facing review scope"


def test_a_view_set_without_a_review_scope_states_none():
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    views, _final, _provenance = _propagate(stored, Provider(), review=None)
    assert "review" not in views  # a job derived before the scope existed: nothing is invented


# ── a held review sentence is attested through the same hold (decision 2) ──
def _job_with_one_held_russian_disclosure(hooks):  # noqa: F811
    refused = {}

    def refuse_first_russian_disclosure(req, value):
        value = candidate_hooks.verify(req, value)
        message = json.loads(req.user_message or "{}")
        texts = (message.get("shared_context") or {}).get("presentation_texts") or []
        disclosures = {c.get("text") for c in message.get("claims") or []
                       if str(c.get("claim_path") or "").startswith("statements.disclosure_")}
        for row in value.get("presentation_fidelity") or []:
            english = next((t["en"] for t in texts if t.get("id") == row["id"]), None)
            if english and english in disclosures and not refused:
                row["ru"] = False
                refused["en"] = english
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": refuse_first_russian_disclosure})
    outcome = asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language="ru", source_ids=["src-1", "src-2"],
        presentation_contract_version="clinical_master/1"))
    assert refused, "the case carries a disclosure VERIFY judged"
    return {"__meta": {"artifact": outcome.artifact},
            "phases": deepcopy((outcome.artifact.get("clinical_master") or {}).get("plan", {}).get("phases") or [])}


def _check(result, *, faithful: bool):
    from app.features.plan_generation.application.plan_presentations import presented_schema_valid
    from app.features.plan_generation.application.presentation_authority import active_contract

    master, views = active_contract(result)
    reuse = {lang: reusable_texts(master, _verified_texts(master, views, lang) or {}) for lang in LANGUAGES[1:]}
    stages = []

    async def call(request):
        stages.append(request.generation_stage)
        payload = json.loads(request.user_message)
        entries = (payload.get("source") or {}).get("entries") or {}
        return SimpleNamespace(tool_input={"faithful": {ident: {key: faithful for key in row["targets"]}
                                                        for ident, row in entries.items()}, "issues": []})

    views2, final, _ = asyncio.run(propagate(
        master=master, requested="ru", reuse=reuse, call=call, record=lambda *a: SimpleNamespace(),
        outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 600, validate_body=presented_schema_valid,
        review=views.get("review")))
    return views2, final, stages


@pytest.mark.parametrize("faithful", [True, False])
def test_a_held_review_sentence_is_attested_and_resolved_by_the_one_check(hooks, faithful):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import (
        HELD_SENTENCES_REASON, attest_presentation)
    from app.features.plan_generation.application.presentation_authority import active_contract, held_sentences_blocker

    result = _job_with_one_held_russian_disclosure(hooks)
    master, views = active_contract(result)
    ru = views["review"]["languages"]["ru"]
    assert ru["state"] == "READY" and ru["reason"] == HELD_SENTENCES_REASON and len(ru["held_paths"]) == 1
    path, held = next(iter(ru["held_paths"].items()))
    assert path.startswith("disclosure.")
    assert held_sentences_blocker(result) == {"language": "ru", "paths": [path]}
    attested = attest_presentation(result, "ru", {path: "Врач: аллергии в анамнезе не указаны."}, master["revision"])
    views2, final, stages = _check(attested, faithful=faithful)
    assert stages == ["verify_plan_presentations"], stages          # one check, no translation
    assert final["revision"] == master["revision"]
    after = views2["review"]["languages"]["ru"]
    verdict = views2["attestation"]["sentences"][path]["verified"]
    assert verdict is faithful
    if faithful:
        assert "held_paths" not in after and after["reason"] == "doctor_text_verified"
        assert after["text_by_disclosure"][path.split(".", 1)[1]] == "Врач: аллергии в анамнезе не указаны."
    else:
        assert after == ru, "an unconfirmed doctor sentence changes nothing in the review row"
    assert views2["review"]["languages"]["uz"] == views["review"]["languages"]["uz"]
