"""A doctor's edit of one registry exercise text never closes every language.

Locale audit D3/D4 (2026-10-07): revise_master keeps a registry binding only
while its text is unchanged; an edited instruction becomes a MISSING binding,
and one MISSING binding used to refuse every presented locale. An edited text is
the doctor's own English: under the three-call contract (owner, 2026-10-09) the
doctor-edit refresh (presentation_propagation) translates and checks it in its
one translation request and one check, like any authored sentence, while the
untouched registry texts stay the reviewed ones and are never translated.
"""
from copy import deepcopy
from types import SimpleNamespace

from app.features.plan_generation.application import plan_presentations as p
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed, refresh, translation_of

INSTRUCTION = "Stand up from a firm chair with armrests and sit down slowly."
PLAN = {"reassessment": ["Walk 20 metres twice a day."], "phases": [{"goal": "Rise safely.", "exercises": [
    {"exercise_id": "EX-1", "name": "Sit to stand", "instructions": INSTRUCTION, "sets": 2, "reps": 8},
    {"exercise_id": "EX-2", "name": "Heel raise", "instructions": "Rise onto your toes holding a rail.", "sets": 2, "reps": 10}]}]}
EDITED = "phases.0.exercises.0.instructions"
DOCTOR = "Stand up from a firm chair without using your hands."


def _row(identifier, name, instruction, names, texts):
    return SimpleNamespace(exercise_id=identifier, registry_content_sha256=identifier[-1] * 64, canonical_name=name,
                           display_name_en=name, display_name_ru=names[0], display_name_uz_latn=names[1],
                           display_name_uz_cyrl=names[2],
                           instructions={"en": instruction, "ru": texts[0], "uz-Latn": texts[1], "uz-Cyrl": texts[2]})


ROWS = [_row("EX-1", "Sit to stand", INSTRUCTION, ("Вставание", "Turish", "Туриш"),
             ("Вставайте медленно.", "Sekin turing.", "Секин туринг.")),
        _row("EX-2", "Heel raise", "Rise onto your toes holding a rail.", ("Подъём на носки", "Barmoq", "Бармоқ"),
             ("Поднимайтесь на носки.", "Barmoqlarda ko'tariling.", "Бармоқларда кўтарилинг."))]
REVIEWED = {"ru": ("Вставание", "Подъём на носки", "Поднимайтесь на носки."),
            "uz": ("Turish", "Barmoq", "Barmoqlarda ko'tariling."),
            "uz-cyrl": ("Туриш", "Бармоқ", "Бармоқларда кўтарилинг.")}


def _generated():
    master = p.make_master(deepcopy(PLAN), ROWS)
    pairs = author_pairs(master)
    return master, p.derive_presentations(master=master, requested="ru", pairs=pairs, fidelity=confirmed(pairs))


def test_one_edited_registry_instruction_is_translated_and_the_rest_stay_reviewed():
    master, generated = _generated()
    assert all(generated["presentations"][lang]["state"] == "READY" for lang in p.LANGUAGES)
    edited = deepcopy(PLAN)
    edited["phases"][0]["exercises"][0]["instructions"] = DOCTOR
    revised = p.revise_master(edited, master)
    assert revised["registry_text_bindings"][EDITED]["state"] == "MISSING"
    previous = p.invalidate_presentations(revised, generated, master)
    double = RefreshDouble()
    views, _, _, _ = refresh(revised, double, requested="ru", previous=previous, previous_master=master)
    # One translation and one check, of the doctor's sentence alone.
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert double.translated_paths() == [EDITED]
    assert set(double.checked()) == {EDITED}
    for lang, (name, other_name, other_instruction) in REVIEWED.items():
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert row["text_by_path"][EDITED] == translation_of(DOCTOR, lang)
        body = p.materialize_presentation(revised, row, expected_language=lang)
        first, second = body["phases"][0]["exercises"]
        assert first["instructions"] == translation_of(DOCTOR, lang)
        # The untouched exercise and the unedited name keep their reviewed texts.
        assert (first["name"], second["name"], second["instructions"]) == (name, other_name, other_instruction)
    assert views["displayed_language"] == "ru"


def test_an_edited_registry_instruction_the_check_rejects_closes_only_its_language():
    master, generated = _generated()
    edited = deepcopy(PLAN)
    edited["phases"][0]["exercises"][0]["instructions"] = DOCTOR
    revised = p.revise_master(edited, master)
    double = RefreshDouble(judge=lambda row, lang, text: lang != "uz")
    views, _, _, _ = refresh(revised, double, requested="ru",
                             previous=p.invalidate_presentations(revised, generated, master), previous_master=master)
    uz = views["presentations"]["uz"]
    # Decision 2 (2026-10-16): the doctor's edited sentence is an authored text; the one translation the check did
    # not confirm is HELD by name and Uzbek is delivered with it marked (it closed the language before).
    assert uz["state"] == "READY" and uz["reason"] == p.HELD_SENTENCES_REASON
    assert list(uz["held_paths"]) == [EDITED] and uz["held_paths"][EDITED]["problem"] == "semantic_fidelity_not_verified"
    assert uz["text_by_path"][EDITED] == uz["held_paths"][EDITED]["text"]
    assert views["presentations"]["ru"]["state"] == views["presentations"]["uz-cyrl"]["state"] == "READY"
    assert not views["presentations"]["ru"].get("held_paths") and not views["presentations"]["uz-cyrl"].get("held_paths")


def test_an_unedited_plan_never_sends_registry_text_for_translation():
    master = p.make_master(deepcopy(PLAN), ROWS)
    assert "phases.0.exercises.0.instructions" not in p._authored_texts(master)
    assert "phases.0.exercises.1.name" not in p._authored_texts(master)
    double = RefreshDouble()
    refresh(master, double, registry_proofs={})
    registry_paths = {path for path, b in master["registry_text_bindings"].items() if b["state"] == "BOUND"}
    assert registry_paths and not registry_paths & set(double.translated_paths())
