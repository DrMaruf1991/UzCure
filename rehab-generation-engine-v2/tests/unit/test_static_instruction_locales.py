"""Data/migration tests run without any translation provider or application DB."""
import importlib.util
import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
OLD = json.loads((ROOT / "alembic/data/registry_instructions_v1139.json").read_text(encoding="utf-8"))
NEW = json.loads((ROOT / "alembic/data/registry_instructions_v1140.json").read_text(encoding="utf-8"))


def migration():
    spec = importlib.util.spec_from_file_location("static_instruction_migration", ROOT / "alembic/versions/v1140_instruction_locales.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_source_identity_and_four_languages():
    assert len(NEW) == 410
    assert NEW.keys() == OLD.keys()
    for eid, values in NEW.items():
        assert set(values) == {"en", "ru", "uz-Latn", "uz-Cyrl"}
        assert values["en"] == OLD[eid]["en"]
        assert all(isinstance(v, str) and v.strip() and "\ufffd" not in v for v in values.values())
        assert any("а" <= c.lower() <= "я" for c in values["uz-Cyrl"])
        assert not any("а" <= c.lower() <= "я" for c in values["uz-Latn"])
    assert migration()._catalogues() == (OLD, NEW)


def test_corrected_movement_limits_and_warnings_are_stored():
    neck = NEW["SPINE_CERV_ROM_LAT_001"]
    assert "Не поднимайте плечо" in neck["ru"]
    assert "Yelkani ko‘tarmang" in neck["uz-Latn"]
    assert "Елкани кўтарманг" in neck["uz-Cyrl"]
    covid = NEW["PULM_COVID_RESISTANCE_001"]
    assert "ТОЛЬКО" in covid["ru"] and "PEM" in covid["ru"]
    assert "FAQAT" in covid["uz-Latn"] and "PEM" in covid["uz-Latn"]
    assert "ФАҚАТ" in covid["uz-Cyrl"]
    assert "8 секунд" in NEW["SPINE_LBP_CURL_UP_001"]["ru"]
    assert "50%" in NEW["ANKLE_FX_WB_PROGRESSION_001"]["uz-Cyrl"]


@pytest.fixture
def connection():
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        table = migration()._table()
        conn.exec_driver_sql("CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, instructions JSON)")
        conn.execute(table.insert(), [{"exercise_id": k, "instructions": v} for k, v in OLD.items()] + [{"exercise_id": "DOCTOR_ADDITION", "instructions": {"en": "Keep clinician text"}}])
        yield conn
    engine.dispose()


def read(conn):
    table = migration()._table()
    return dict(conn.execute(sa.select(table.c.exercise_id, table.c.instructions)).all())


def test_migration_roundtrip_and_repeat_preserve_unrelated_rows(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    before = read(connection)
    module.upgrade()
    module.upgrade()
    after = read(connection)
    assert {k: after[k] for k in NEW} == NEW
    assert after["DOCTOR_ADDITION"] == before["DOCTOR_ADDITION"]
    module.downgrade()
    assert read(connection) == before


def test_preflight_conflict_writes_nothing(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    table = module._table()
    eid = list(OLD)[-1]
    edited = {**OLD[eid], "ru": "Clinician revision"}
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=edited))
    before = read(connection)
    with pytest.raises(ValueError, match="Instruction edit conflict"):
        module.upgrade()
    assert read(connection) == before


def test_downgrade_preserves_later_edits(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    module.upgrade()
    table = module._table()
    eid = next(iter(NEW))
    edited = {**NEW[eid], "ru": "Later clinician revision", "de": "Additional locale"}
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=edited))
    module.downgrade()
    assert read(connection)[eid] == {**OLD[eid], "ru": "Later clinician revision", "de": "Additional locale"}
