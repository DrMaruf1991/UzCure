"""REG-2: the registry is an exercise library, not a safety-rule system.

Staging 2026-10-10 (jobs 092c21f0 hip fracture POD 7, 8b29f360 TKA; exported plans
outputs/live-cases-v2/plans): `bind_media` overwrote every registry exercise's patient
instruction with the row's generic stored text, with no applicability check and no
label. The POD-7 patient read "Start day 1 post-op if possible" (HIP_FX_WALKING_001),
a stair row handed a TKA patient a heart-failure contraindication as her instruction
(CR_AEROBIC_STAIRS_001), and the hip patient's exercise carried the palliative row's
catalogue label "Module 7: Malignant neoplasm" as its evidence (PALLV3_001).

Invariants:
* the Author (Call 2, before Verify) declares per registry exercise whether the stored
  text applies to this patient as written (`instructions_basis`); a declared patient
  adaptation is never overwritten, and the generic text is never restored over it;
* registry text bound into `instructions` always carries its provenance label
  (`registry_provenance`: row id, version, language, applicability declaration);
* a row's catalogue evidence label is row provenance, never the exercise's evidence.

The rows below use the registry's own reviewed text (alembic/data/registry_exercise_text_v1143.json).
"""

from __future__ import annotations

import json
from dataclasses import fields as dataclass_fields
from pathlib import Path

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.ports import RegistryExercise

_TEXT = json.loads(
    (Path(__file__).resolve().parents[2] / "alembic/data/registry_exercise_text_v1143.json").read_text(encoding="utf-8")
)


def _row(exercise_id: str, **overrides) -> RegistryExercise:
    values: dict[str, object] = {}
    for f in dataclass_fields(RegistryExercise):
        annotation = str(f.type)
        if "list" in annotation:
            values[f.name] = []
        elif "dict" in annotation or "Mapping" in annotation:
            values[f.name] = {}
        elif "bool" in annotation:
            values[f.name] = False
        elif "int" in annotation and "None" not in annotation:
            values[f.name] = 0
        else:
            values[f.name] = None if "None" in annotation else ""
    text = _TEXT[exercise_id]
    values.update(
        exercise_id=exercise_id,
        canonical_name=text["name"]["en"],
        display_name_en=text["name"]["en"],
        display_name_ru=text["name"]["ru"],
        display_name_uz=text["name"]["uz-Latn"],
        display_name_uz_latn=text["name"]["uz-Latn"],
        display_name_uz_cyrl=text["name"]["uz-Cyrl"],
        instructions=dict(text["instructions"]),
        registry_version=5,
    )
    values.update(overrides)
    return RegistryExercise(**values)


WALK = _row("HIP_FX_WALKING_001")
STAIRS = _row("CR_AEROBIC_STAIRS_001")
PALLIATIVE = _row("PALLV3_001", evidence_source="Module 7: Malignant neoplasm", evidence_level="B")
ADAPTED = (
    "Walk with your walking frame and a supervisor, putting as much weight on the left leg as is "
    "comfortable; keep the left hip from turning inward."
)


def _bind(exercise: dict, row: RegistryExercise, *, include_media: bool = False, language: str = "en"):
    plan, ledger, rebound = bind_media(
        {"phases": [{"exercises": [exercise]}]}, {row.exercise_id: row}, language, include_media=include_media
    )
    return plan["phases"][0]["exercises"][0], ledger, rebound


def test_a_declared_patient_adaptation_survives_binding():
    """POD-7 hip: the Author judged "Start day 1 post-op" not true for this patient and adapted it."""
    authored = {"exercise_id": WALK.exercise_id, "name": "", "instructions": ADAPTED,
                "instructions_basis": "patient_adapted"}
    for include_media in (False, True):
        exercise, _, rebound = _bind(authored, WALK, include_media=include_media)
        assert exercise["instructions"] == ADAPTED
        assert "day 1 post-op" not in exercise["instructions"]
        assert not any(r.get("field") == "instructions" for r in rebound), rebound
        assert exercise["registry_provenance"]["instructions"] == "patient_adapted"


def test_registry_text_declared_not_applicable_is_never_restored():
    """An adaptation the verifier withheld (draft) leaves the field empty for the doctor;
    the generic text the Author judged inapplicable is never put back as the patient's."""
    authored = {"exercise_id": STAIRS.exercise_id, "name": "", "instructions": None,
                "instructions_basis": "patient_adapted"}
    exercise, _, _ = _bind(authored, STAIRS, include_media=True)
    assert "heart failure" not in (exercise.get("instructions") or "")
    assert exercise["registry_provenance"]["instructions"] == "none"


def test_registry_text_is_bound_with_its_provenance_label():
    authored = {"exercise_id": WALK.exercise_id, "name": "", "instructions": None,
                "instructions_basis": "registry_as_written"}
    exercise, _, _ = _bind(authored, WALK, language="ru")
    assert exercise["instructions"] == WALK.instructions["ru"]  # reused verbatim, never regenerated
    provenance = exercise["registry_provenance"]
    assert provenance["registry_id"] == WALK.exercise_id
    assert provenance["registry_version"] == 5
    assert provenance["instructions"] == "registry_text"
    assert provenance["instructions_language"] == "ru"
    assert provenance["instructions_applicability"] == "declared_as_written"


def test_undeclared_registry_text_is_labelled_unchecked_generic():
    """A legacy author output (no declaration) still gets the stored text, labelled as generic."""
    exercise, _, _ = _bind({"exercise_id": WALK.exercise_id, "name": "", "instructions": None}, WALK)
    assert exercise["instructions"] == WALK.instructions["en"]
    assert exercise["registry_provenance"]["instructions"] == "registry_text"
    assert exercise["registry_provenance"]["instructions_applicability"] == "not_declared"


def test_a_rows_catalogue_label_is_row_provenance_not_the_patients_evidence():
    authored = {"exercise_id": PALLIATIVE.exercise_id, "name": "", "instructions": None,
                "instructions_basis": "registry_as_written", "evidence_source": "Author guess"}
    exercise, ledger, _ = _bind(authored, PALLIATIVE, include_media=True)
    assert exercise["evidence_source"] == "" and exercise["evidence_level"] == ""
    provenance = exercise["registry_provenance"]
    assert provenance["catalogue_evidence_source"] == "Module 7: Malignant neoplasm"
    assert provenance["catalogue_evidence_level"] == "B"
    assert ledger[0]["registry_provenance"] == provenance


def test_an_authored_exercise_carries_no_registry_provenance():
    authored = {"exercise_id": None, "name": "Custom drill", "instructions": "Stand at the counter."}
    exercise, _, _ = _bind(authored, WALK, include_media=True)
    assert exercise["instructions"] == "Stand at the counter."
    assert exercise.get("registry_provenance") is None


def test_the_author_must_declare_applicability_on_the_strict_wire():
    """Required (nullable) on the strict wire, optional server-side for recorded outputs."""
    from app.features.plan_generation.application.llm_functions import plan_tool_schema
    from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema

    def exercise_schema(node):
        if isinstance(node, dict):
            props = node.get("properties") or {}
            if "instructions" in props and "sets" in props:
                return node
            for value in node.values():
                found = exercise_schema(value)
                if found:
                    return found
        if isinstance(node, list):
            for value in node:
                found = exercise_schema(value)
                if found:
                    return found
        return None

    wire = exercise_schema(_to_openai_strict_schema(plan_tool_schema()))
    assert "instructions_basis" in wire["properties"]
    assert "instructions_basis" in wire["required"]
    assert "registry_provenance" not in wire["properties"]  # server-owned


def test_a_legacy_stored_exercise_still_validates_and_keeps_its_fingerprint():
    """A stored plan written before REG-2 (catalogue label in evidence_source, no
    provenance) loads, and its media fingerprint is unchanged by the new fields."""
    from app.features.plan_generation.application.media_binding import exercise_fingerprint
    from app.features.plan_generation.domain.entities import Exercise

    legacy = {"exercise_id": WALK.exercise_id, "name": "Walk", "frequency": "daily", "days_per_week": 7,
              "notes": "", "instructions": WALK.instructions["en"], "evidence_source": "NICE",
              "evidence_level": "B", "media_state": "unavailable", "origin": "registry"}
    model = Exercise.model_validate(legacy)
    assert model.evidence_source == "NICE" and model.registry_provenance is None
    with_provenance = {**legacy, "registry_provenance": {"registry_id": WALK.exercise_id},
                       "instructions_basis": "registry_as_written"}
    assert exercise_fingerprint(with_provenance) == exercise_fingerprint(legacy)
