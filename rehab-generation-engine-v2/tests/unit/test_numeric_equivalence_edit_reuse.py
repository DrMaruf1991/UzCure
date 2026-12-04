"""The same quantity evidence must survive read, edit and registry reuse."""
import asyncio
from copy import deepcopy
import json
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.localized_edit import pending_master
from app.features.plan_generation.application.presentation_propagation import propagate, WIRE_KEY, PropagationRefused
from tests.unit.test_numeric_equivalence_evidence import EN, TEXTS, alignments, evidence
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed
from tests.unit.test_a_doctor_edited_registry_text_is_presented_in_every_language import _row


@pytest.mark.parametrize("language", p.LANGUAGES)
@pytest.mark.parametrize("mode", ["complete", "missing", "false"])
def test_edits_in_all_four_languages_bind_the_final_english_pair_in_the_same_check(language, mode):
    path = "phases.0.goal"
    final_texts = {**TEXTS, "uz": "2-hujjatni ko'ring; 4-kuni."}
    original = EN if language == "en" else final_texts[language]
    body = {"phases": [{"goal": original, "exercises": []}]}
    master = p.make_master(body)
    if language != "en":
        master = pending_master(master, language=language, body=body,
            pending={path: original}, saved={path: original}, mapped={})
    requests = []

    async def call(request):
        requests.append(request)
        payload = json.loads(request.user_message)
        from app.features.plan_generation.application.presentation_refresh import PRESENTATION_DISPATCH_FIELDS
        assert set(payload) <= set(PRESENTATION_DISPATCH_FIELDS)
        if request.tool_name == p.TRANSLATE_STAGE:
            answer = {"translations": {identifier: {
                key: EN if key == "en" else final_texts[next(lang for lang, wire in WIRE_KEY.items() if wire == key)]
                for key in row["targets"]} for identifier, row in payload["source"]["entries"].items()}}
        else:
            numeric_required = [{"id": identifier, "language": language}
                for identifier, row in payload["source"]["entries"].items()
                for language in row.get("numeric_equivalence", {}).get("required_languages", [])]
            answer = {"faithful": {identifier: {key: mode != "false" for key in targets}
                       for identifier, targets in payload["translations"].items()}, "issues": [],
                      "numeric_equivalence": [] if mode == "missing" else [
                          {**item, "alignments": alignments()} for item in numeric_required]}
            for item in numeric_required:
                pair = payload["source"]["entries"][item["id"]]["numeric_equivalence"]
                if item["language"] == "uz":
                    assert pair["targets"]["uz"] == p.presented_text(final_texts["uz"], "uz")
        return SimpleNamespace(tool_input=answer)

    kwargs = dict(master=master, requested=language, reuse={}, call=call,
        record=lambda *args: None, outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 150)
    if language != "en" and mode != "complete":
        with pytest.raises(PropagationRefused, match="NORMALIZATION_UNVERIFIED"):
            asyncio.run(propagate(**kwargs))
    else:
        views, final, provenance = asyncio.run(propagate(**kwargs))
        for lang in TEXTS:
            row = views["presentations"][lang]
            assert row["state"] == ("READY" if mode == "complete" else "UNVERIFIED")
            if mode == "complete":
                assert p.materialize_presentation(final, row, expected_language=lang)["phases"][0]["goal"] == p.presented_text(final_texts[lang], lang)
        if language != "en":
            assert provenance["sentences"][path]["text"] == original
        if mode == "complete":
            reuse = {lang: p.reusable_texts(final, p._verified_texts(final, views, lang) or {}) for lang in TEXTS}
            kept, _, _ = asyncio.run(propagate(**{**kwargs, "master": final, "reuse": reuse,
                "numeric_evidence": p.reusable_numeric_evidence(final, views)}))
            assert all(kept["presentations"][lang]["state"] == "READY" for lang in TEXTS)
    assert [request.tool_name for request in requests] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]


@pytest.mark.parametrize("unverified", [False, True])
def test_registry_quantity_evidence_survives_stale_and_unverified_remainder_refresh(unverified):
    registry = _row("EX-1", "Document review", EN,
        ("Проверка документов", "Hujjat tekshiruvi", "Ҳужжат текшируви"),
        (TEXTS["ru"], TEXTS["uz"], TEXTS["uz-cyrl"]))
    body = {"phases": [{"goal": "Review documents.", "exercises": [
        {"exercise_id": "EX-1", "name": "Document review", "instructions": EN}]}]}
    master = p.make_master(body, [registry])
    pairs = author_pairs(master)
    fidelity = confirmed(pairs, reject=lambda english, lang: unverified and english == "Review documents.")
    generated = p.derive_presentations(master=master, requested="ru", pairs=pairs,
        fidelity=fidelity, numeric_evidence=evidence())
    if unverified:
        newer, previous = master, generated
    else:
        edited = deepcopy(body)
        edited["phases"][0]["goal"] = "Review each document."
        newer = p.revise_master(edited, master)
        previous = p.invalidate_presentations(newer, generated, master)
    numeric = p.reusable_numeric_evidence(newer, previous)
    assert set(numeric[EN]) == set(TEXTS)
    double = RefreshDouble()
    views, _, _ = asyncio.run(propagate(master=newer, requested="ru", reuse={
        lang: p.reusable_texts(newer, p._verified_texts(newer, previous, lang) or {}) for lang in TEXTS},
        call=double, record=lambda *args: None, outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 150,
        registry_proofs={lang: p.registry_proofs(previous, lang) for lang in TEXTS}, numeric_evidence=numeric))
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert double.translated_paths() == ["phases.0.goal"]
    for lang in TEXTS:
        row = views["presentations"][lang]
        assert row["state"] == "READY"
        assert p.materialize_presentation(newer, row, expected_language=lang)["phases"][0]["exercises"][0]["instructions"] == TEXTS[lang]


def test_structural_reuse_never_normalizes_an_already_verified_registry_authoritative_pair_again():
    texts = {**TEXTS, "uz": "2-hujjatni ko'ring; 4-kuni."}
    registry = _row("EX-1", "Document review", EN,
        ("Проверка документов", "Hujjat tekshiruvi", "Ҳужжат текшируви"),
        (texts["ru"], texts["uz"], texts["uz-cyrl"]))
    body = {"phases": [{"goal": EN, "exercises": [
        {"exercise_id": "EX-1", "name": "Document review", "instructions": EN}]}]}
    master = p.make_master(body, [registry])
    pairs = author_pairs(master)
    from app.features.plan_generation.application.numeric_equivalence import bind_evidence
    proofs = {EN: {lang: bind_evidence(EN, text, lang, alignments()) for lang, text in texts.items()}}
    generated = p.derive_presentations(master=master, requested="uz", pairs=pairs,
        fidelity=confirmed(pairs), numeric_evidence=proofs)
    assert all(generated["presentations"][lang]["state"] == "READY" for lang in TEXTS)
    edited = deepcopy(body)
    edited["phases"][0]["day_start"] = 2
    newer = p.revise_master(edited, master)
    reused = p.invalidate_presentations(newer, generated, master)
    for lang in TEXTS:
        assert reused["presentations"][lang]["state"] == "READY"
        assert reused["presentations"][lang]["text_by_path"]["phases.0.goal"] == texts[lang]
