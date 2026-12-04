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
    """REWRITTEN for REG-2: they travel as the ROW's provenance, not as the exercise's evidence.

    This test pinned the row's catalogue label into `evidence_source`, the field the
    doctor and patient read as this exercise's evidence. Staging 092c21f0 (hip
    fracture, 2026-10-10) then served the palliative row's "Module 7: Malignant
    neoplasm" as a hip patient's evidence. The grade and source still reach the plan
    (never null, the original concern), labelled as catalogue provenance.
    """
    plan, _, _ = bind_media(_plan("x"), {ROW.exercise_id: ROW}, "en")
    assert _exercise(plan)["registry_provenance"]["catalogue_evidence_source"] == "JOSPT 2012"
    assert _exercise(plan)["registry_provenance"]["catalogue_evidence_level"] == "A"
    assert _exercise(plan)["evidence_source"] == "" and _exercise(plan)["evidence_level"] == ""


def test_stale_or_authored_grade_and_source_cannot_override_selected_registry_row():
    """REWRITTEN for REG-2 (see above): an authored or stale label never survives, and
    the selected row's label is its provenance, not this exercise's evidence."""
    original = _plan("x")
    _exercise(original).update(evidence_source="Different source", evidence_level="A+")
    bound, _, _ = bind_media(original, {ROW.exercise_id: ROW}, "en")
    assert _exercise(bound)["evidence_source"] == "" and _exercise(bound)["evidence_level"] == ""
    assert _exercise(bound)["registry_provenance"]["catalogue_evidence_source"] == ROW.evidence_source
    assert _exercise(bound)["registry_provenance"]["catalogue_evidence_level"] == ROW.evidence_level
    assert _exercise(original)["evidence_source"] == "Different source"


def test_missing_registry_grade_and_source_do_not_inherit_unrelated_claims():
    row = _row(ROW.exercise_id, display_name_en="Recorded exercise")
    original = _plan("x")
    _exercise(original).update(evidence_source="Unrelated guideline", evidence_level="A")
    bound, _, _ = bind_media(original, {row.exercise_id: row}, "en")
    assert _exercise(bound)["evidence_source"] == ""
    assert _exercise(bound)["evidence_level"] == ""


def test_an_authored_exercise_cannot_claim_a_registry_grade_without_a_registry_row():
    original = {"phases": [{"exercises": [{
        "name": "Authored exercise", "evidence_source": "Unbound guideline",
        "evidence_level": "A", "evidence_pmids": ["12345678"],
    }]}]}
    bound, _, _ = bind_media(original, {}, "en")
    assert _exercise(bound)["evidence_source"] == ""
    assert _exercise(bound)["evidence_level"] == ""
    assert _exercise(bound)["evidence_pmids"] == ["12345678"]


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
