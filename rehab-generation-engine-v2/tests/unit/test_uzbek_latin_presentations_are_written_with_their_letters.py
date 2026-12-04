"""R-L1: a derived Uzbek-Latin presentation spells oʻ/gʻ with U+02BB, like every other Uzbek text.

The worker normalises Uzbek Latin only when the plan language is "uz"
(jobs/worker.py `_plan_language(outcome, cmd) == "uz"`, then normalise_uzbek_latin_tree). With
the English master the plan language is "en", so the derived uz presentation
(plan_presentations.derive_presentations) kept ASCII ' or U+2019: presentation_text_problem
checks numbers, copied English and script only. The owner of the fix is the derivation: every
uz text is normalised (app/core/uzbek_orthography.normalise_uzbek_latin) as it enters a READY
row, before anything is signed or hashed, so the row's revision is computed over the letters.
"""
from copy import deepcopy

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation

STOP = "Stop if the left knee hurts."
PLAN = {"untranslated_terms": ["INR"],
        "reassessment": ["Walk 20 metres twice a day.", "INR"],
        "phases": [{"goal": "Rise safely.", "exercises": [
            {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8, "notes": STOP}]}]}
UZ_TYPED = "O'ng tizza og’risa to‘xtang."
UZ_LETTERS = "Oʻng tizza ogʻrisa toʻxtang."


def _views(requested="uz"):
    master = p.make_master(deepcopy(PLAN))
    needed = sorted(set(p._authored_texts(master).values()) - {"INR"})
    pairs = {text: {lang: fixture_translation(text, lang) for lang in ("ru", "uz", "uz-cyrl")} for text in needed}
    pairs[STOP]["uz"] = UZ_TYPED
    fidelity = {text: {lang: True for lang in p.LANGUAGES[1:]} for text in needed}
    return master, pairs, p.derive_presentations(master=master, requested=requested, pairs=pairs, fidelity=fidelity)


def test_a_derived_uzbek_latin_text_is_stored_with_the_turned_comma():
    master, _, views = _views()
    row = views["presentations"]["uz"]
    assert row["state"] == "READY", row
    stored = [text for text in row["text_by_path"].values() if "tizza" in text]
    assert stored == [UZ_LETTERS]
    # The revision is the one of the letters actually stored.
    assert row["revision"] == p.content_revision([master["revision"], "uz", row["text_by_path"]])
    body = p.materialize_presentation(master, row, expected_language="uz")
    assert UZ_LETTERS in body["phases"][0]["exercises"][0]["notes"]


def test_cyrillic_russian_and_english_are_untouched():
    _, pairs, views = _views()
    for lang in ("ru", "uz-cyrl"):
        row = views["presentations"][lang]
        assert row["state"] == "READY"
        assert set(row["text_by_path"].values()) <= {pairs[text][lang] for text in pairs} | {"INR"}
    assert views["presentations"]["en"]["text_by_path"] == {}


def test_a_declared_untranslated_term_keeps_its_bytes():
    from app.features.plan_generation.application.plan_presentations import presented_text

    assert presented_text("O'Brien test: o'ng", "uz", ("O'Brien test",)) == "O'Brien test: oʻng"
    assert presented_text("O'ng", "ru") == "O'ng" and presented_text("O'ng", "uz-cyrl") == "O'ng"
