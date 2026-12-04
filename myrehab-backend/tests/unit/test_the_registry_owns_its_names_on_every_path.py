"""The registry's curated name and evidence reach the plan on the path that runs.

`exercise_library.display_name` is a curated, reviewed four-language field, and
the mandate forbids an LLM translating static exercise content per run. The
rebind that enforces this existed only in the incumbent `use_case.py`, which
the worker's three-layer path never enters, so every three-layer plan carried
the model's own translation:

  production job 43a8992943af431aa0a224a4ff547d4a (Uzbek): 6 of 6 exercises
    differed from the registry — "Kvadrisepsni qisish" delivered where the
    registry holds "Tizza to'g'ri holatda sonning old mushagini
    taranglashtirish";
  staging job 1f0ab329 (Russian): 6 of 6 differed;
  English plans delivered the internal `canonical_name` rather than the
    curated English display name.

The same rows carry `evidence_source` and `evidence_level`; they arrived at the
doctor as null on all 19 delivered exercises because nothing copied them.

Binding happens where the server already owns provenance — beside exercise_id,
origin and media state — after selection, so it cannot influence which exercise
was chosen.
"""

from __future__ import annotations

from dataclasses import fields as dataclass_fields

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.ports import RegistryExercise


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
    display_name_uz="Tizza to'g'ri holatda sonning old mushagini taranglashtirish",
    evidence_source="JOSPT 2012",
    evidence_level="A",
)


def _plan(name: str) -> dict:
    return {"phases": [{"exercises": [{"name": name, "registry_id": "ACL_QUAD_SET_001", "exercise_id": "ACL_QUAD_SET_001"}]}]}


def _exercise(plan: dict) -> dict:
    return plan["phases"][0]["exercises"][0]


def test_the_registry_name_replaces_the_model_translation():
    plan, _, rebound = bind_media(_plan("Kvadrisepsni qisish"), {ROW.exercise_id: ROW}, "uz")
    assert _exercise(plan)["name"] == ROW.display_name_uz
    assert rebound and rebound[0]["was"] == "Kvadrisepsni qisish"
    assert rebound[0]["now"] == ROW.display_name_uz


def test_each_language_gets_its_own_curated_name():
    for language, expected in (("en", ROW.display_name_en), ("ru", ROW.display_name_ru), ("uz", ROW.display_name_uz)):
        plan, _, _ = bind_media(_plan("something the model wrote"), {ROW.exercise_id: ROW}, language)
        assert _exercise(plan)["name"] == expected, language


def test_the_registry_grade_and_source_travel_with_it():
    plan, _, _ = bind_media(_plan("x"), {ROW.exercise_id: ROW}, "en")
    assert _exercise(plan)["evidence_source"] == "JOSPT 2012"
    assert _exercise(plan)["evidence_level"] == "A"


def test_an_exercise_the_registry_does_not_hold_keeps_the_author_s_name():
    """An invented exercise has no registry row, so its name is the only name."""
    plan = {"phases": [{"exercises": [{"name": "Author's own movement", "registry_id": None}]}]}
    bound, _, rebound = bind_media(plan, {}, "uz")
    assert _exercise(bound)["name"] == "Author's own movement"
    assert _exercise(bound)["ai_suggested"] is True
    assert rebound == []


def test_the_name_is_not_rebound_when_the_registry_agrees():
    plan, _, rebound = bind_media(_plan(ROW.display_name_en), {ROW.exercise_id: ROW}, "en")
    assert rebound == []
    assert _exercise(plan)["name"] == ROW.display_name_en


def test_the_run_states_what_it_rebound():
    from app.features.plan_generation.application import candidate_runner

    source = open(candidate_runner.__file__, encoding="utf-8").read()
    assert '"registry_names_rebound"' in source
