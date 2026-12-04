"""A registry exercise's "how to perform" text is the reviewed catalogue text.

Measured on staging 2026-09-29: every canonical exercise holds reviewed
instructions in four languages (catalogue v1143), yet the author rewrote them
on every plan in the patient's language and only the NAME was bound back from
the registry (candidate_pipeline.bind_media). Authoring time rose with the
target script (Uzbek Cyrillic ~2x English) and wrong-script prose triggered
repair calls. The stored text is now bound beside the name, before
verification; a non-registry exercise keeps the author's text.
"""

from __future__ import annotations

from dataclasses import fields as dataclass_fields

import pytest

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.ports import RegistryExercise

INSTRUCTIONS = {
    "en": "Lie on your back with the knee straight. Tighten the front thigh muscle and hold 5 seconds.",
    "ru": "Лягте на спину, колено прямое. Напрягите переднюю мышцу бедра и удерживайте 5 секунд.",
    "uz-Latn": "Chalqancha yoting, tizza toʻgʻri. Son old mushagini taranglab, 5 soniya ushlab turing.",
    "uz-Cyrl": "Чалқанча ётинг, тизза тўғри. Сон олд мушагини таранглаб, 5 сония ушлаб туринг.",
}


def _row(exercise_id: str, **overrides):
    values: dict[str, object] = {}
    for f in dataclass_fields(RegistryExercise):
        annotation = str(f.type)
        if "list" in annotation:
            values[f.name] = []
        elif "dict" in annotation or "Mapping" in annotation:
            values[f.name] = {}
        elif "int" in annotation:
            values[f.name] = 0
        elif "float" in annotation:
            values[f.name] = 0.0
        elif "bool" in annotation:
            values[f.name] = False
        else:
            values[f.name] = ""
    values.update(exercise_id=exercise_id, canonical_name="Quadriceps setting")
    values.update(overrides)
    return RegistryExercise(**values)


ROW = _row(
    "ACL_QUAD_SET_001",
    display_name_en="Quadriceps setting in extension",
    display_name_ru="Изометрическое напряжение квадрицепса",
    display_name_uz="Tizza toʻgʻri holatda son old mushagini taranglashtirish",
    display_name_uz_latn="Tizza toʻgʻri holatda son old mushagini taranglashtirish",
    display_name_uz_cyrl="Тизза тўғри ҳолатда сон олд мушагини таранглаштириш",
    instructions=INSTRUCTIONS,
)


def _plan(exercise: dict) -> dict:
    return {"phases": [{"exercises": [exercise]}]}


@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", INSTRUCTIONS["en"]), ("ru", INSTRUCTIONS["ru"]), ("uz", INSTRUCTIONS["uz-Latn"]), ("uz-cyrl", INSTRUCTIONS["uz-Cyrl"])],
)
def test_registry_instructions_are_bound_in_the_requested_language(language, expected):
    authored = {"exercise_id": ROW.exercise_id, "name": "x", "instructions": None, "notes": "Left leg only; stop at 4/10 pain."}
    plan, _, rebound = bind_media(_plan(authored), {ROW.exercise_id: ROW}, language, include_media=False)
    exercise = plan["phases"][0]["exercises"][0]
    assert exercise["instructions"] == expected
    assert exercise["notes"] == "Left leg only; stop at 4/10 pain."  # the patient-specific part is the author's
    # Filling an EMPTY field with the stored text is not a rebind: the ledger
    # records replacements of the author's text only (a draft whose withheld
    # instruction was refilled used to be reported as "canonical clinical
    # text changed after independent verification" and failed the job).
    assert not any(r.get("field") == "instructions" for r in rebound), rebound


def test_an_authored_paraphrase_of_a_registry_exercise_is_replaced():
    """An UNDECLARED rewrite of reviewed text is a regeneration, and is replaced.

    REG-2 (staging 2026-10-10, jobs 092c21f0 / 8b29f360) resolves the tension with
    "Do not regenerate validated instructions": this test used to pin that EVERY
    authored text on a registry exercise is overwritten by the row's generic text,
    which delivered "Start day 1 post-op" to a POD-7 patient and a heart-failure
    caution to a TKA patient as their instructions. The legitimate intent kept
    here: a paraphrase or re-translation the Author did not declare as a patient
    adaptation is replaced by the reviewed text. A DECLARED adaptation
    (instructions_basis='patient_adapted', the Author's applicability decision
    before Verify) is kept: tests/unit/test_registry_text_is_library_provenance_not_patient_instruction.py.
    """
    authored = {"exercise_id": ROW.exercise_id, "name": "x", "instructions": "Kvadrisepsni qisib turing."}
    plan, _, rebound = bind_media(_plan(authored), {ROW.exercise_id: ROW}, "uz", include_media=False)
    assert plan["phases"][0]["exercises"][0]["instructions"] == INSTRUCTIONS["uz-Latn"]
    assert any(r.get("field") == "instructions" and r["was"] == "Kvadrisepsni qisib turing." for r in rebound)


def test_a_non_registry_exercise_keeps_its_authored_instructions():
    authored = {"exercise_id": None, "name": "Custom drill", "instructions": "Stand at the counter and shift weight."}
    plan, _, rebound = bind_media(_plan(authored), {ROW.exercise_id: ROW}, "en", include_media=False)
    assert plan["phases"][0]["exercises"][0]["instructions"] == "Stand at the counter and shift weight."
    assert not any(r.get("field") == "instructions" for r in rebound)


def test_a_registry_row_without_stored_instructions_keeps_the_authored_text():
    bare = _row("BARE_001", display_name_en="Bare", instructions={})
    authored = {"exercise_id": "BARE_001", "name": "Bare", "instructions": "Author text."}
    plan, _, _ = bind_media(_plan(authored), {"BARE_001": bare}, "en", include_media=False)
    assert plan["phases"][0]["exercises"][0]["instructions"] == "Author text."


def test_binding_does_not_mutate_the_callers_plan():
    authored = {"exercise_id": ROW.exercise_id, "name": "x", "instructions": None}
    original = _plan(authored)
    bind_media(original, {ROW.exercise_id: ROW}, "ru", include_media=False)
    assert original["phases"][0]["exercises"][0]["instructions"] is None
