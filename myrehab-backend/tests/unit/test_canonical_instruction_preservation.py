import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from app.models.exercise_library import ExerciseLibrary
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.scripts.check_canonical_registry_integrity import inspect_instruction_integrity

BASELINE = json.loads((Path(__file__).resolve().parents[2] / "alembic/data/registry_instructions_v1139.json").read_text(encoding="utf-8"))
TRANSLATIONS = json.loads((Path(__file__).resolve().parents[2] / "alembic/data/registry_instructions_v1140.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("language,key", [("en", "en"), ("ru", "ru"), ("uz", "uz-Latn"), ("uz-Latn", "uz-Latn"), ("uz-cyrl", "uz-Cyrl"), ("uz-Cyrl", "uz-Cyrl")])
def test_static_translations_reach_generation_without_a_provider(language, key):
    for eid, translations in TRANSLATIONS.items():
        row = ExerciseLibrary(exercise_id=eid, canonical_name=eid, specialty="msk", instructions=translations)
        wire = CandidatePipeline._candidate_row(_row_to_registry(row), language)
        assert wire["instructions"] == {key: translations[key]}


def test_deployment_gate_detects_missing_cyrillic_instruction():
    rows = [SimpleNamespace(exercise_id=k, instructions=v.copy()) for k, v in TRANSLATIONS.items()]
    assert inspect_instruction_integrity(rows, TRANSLATIONS) == []
    rows[0].instructions.pop("uz-Cyrl")
    assert inspect_instruction_integrity(rows, TRANSLATIONS) == [{"kind": "missing_canonical_instruction", "id": rows[0].exercise_id, "language": "uz-Cyrl"}]

@pytest.mark.parametrize("language,key", [("en","en"),("ru","ru"),("uz","uz-Latn"),("uz-cyrl","en")])
def test_existing_source_survives_orm_repository_and_wire(language,key):
    source = BASELINE["PULM_DIAPHRAGM_BREATH_001"]
    row = ExerciseLibrary(exercise_id="PULM_DIAPHRAGM_BREATH_001", canonical_name="Breathing", specialty="pulmonary", instructions=source)
    candidate = _row_to_registry(row)
    assert candidate.instructions == source
    wire = CandidatePipeline._candidate_row(candidate,language)
    assert wire["instructions"] == {key:source[key]}
    assert len(wire["instructions"]) == 1


def test_missing_translation_is_not_fabricated_or_called_cyrillic():
    assert all("uz-Cyrl" not in instructions for instructions in BASELINE.values())


def test_instruction_integrity_detects_loss_even_with_unchanged_exercise_count():
    rows=[SimpleNamespace(exercise_id=k,instructions=v.copy()) for k,v in BASELINE.items()]
    assert len(rows)==410
    assert inspect_instruction_integrity(rows,BASELINE)==[]
    rows[0].instructions.pop("ru")
    assert inspect_instruction_integrity(rows,BASELINE)==[{"kind":"missing_canonical_instruction","id":rows[0].exercise_id,"language":"ru"}]


def test_versioned_migration_persists_exact_source_and_preserves_rows():
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path=Path(__file__).resolve().parents[2]/"alembic/versions/v1139_registry_instructions.py"
    spec=importlib.util.spec_from_file_location("instruction_migration",path)
    migration=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine=sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, canonical_name TEXT)")
        connection.execute(sa.text("INSERT INTO exercise_library VALUES (:id, :name)"),[{"id":key,"name":"unchanged"} for key in BASELINE]+[{"id":"DOCTOR_ADDITION","name":"preserve"}])
        migration.op=Operations(MigrationContext.configure(connection))
        migration.upgrade()
        values=connection.execute(sa.text("SELECT exercise_id, instructions FROM exercise_library")).all()
        assert len(values)==411
        assert {key:json.loads(value) for key,value in values if value is not None}==BASELINE
        assert connection.execute(sa.text("SELECT canonical_name FROM exercise_library WHERE exercise_id='DOCTOR_ADDITION'")).scalar()=="preserve"
        migration.downgrade()
        assert len(connection.execute(sa.text("SELECT * FROM exercise_library")).all())==411
