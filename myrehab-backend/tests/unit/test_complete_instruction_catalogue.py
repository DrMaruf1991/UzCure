import importlib.util
import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
OLD = json.loads((ROOT / "alembic/data/registry_instructions_v1140.json").read_text(encoding="utf-8"))
NEW_PATH = ROOT / "alembic/data/registry_instructions_v1141.json"


def migration():
    spec = importlib.util.spec_from_file_location(
        "complete_instruction_migration",
        ROOT / "alembic/versions/v1141_complete_instruction_locales.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def catalogue():
    return json.loads(NEW_PATH.read_text(encoding="utf-8"))


def test_exact_complete_locale_contract():
    current = catalogue()
    assert len(current) == 2461
    assert sum(len(values) for values in current.values()) == 9844
    assert set(OLD) < set(current)
    assert {eid: current[eid] for eid in OLD} == OLD
    for values in current.values():
        assert set(values) == {"en", "ru", "uz-Latn", "uz-Cyrl"}
        assert all(isinstance(value, str) and value.strip() for value in values.values())
    assert migration()._catalogues() == (OLD, current)


@pytest.fixture
def connection():
    engine = sa.create_engine("sqlite:///:memory:")
    current = catalogue()
    with engine.begin() as conn:
        table = migration()._table()
        conn.exec_driver_sql("CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, instructions JSON)")
        conn.execute(
            table.insert(),
            [
                {"exercise_id": eid, "instructions": OLD.get(eid)}
                for eid in current
            ]
            + [{"exercise_id": "DOCTOR_ADDITION", "instructions": {"en": "Keep clinician text"}}],
        )
        yield conn
    engine.dispose()


def read(conn):
    table = migration()._table()
    return dict(conn.execute(sa.select(table.c.exercise_id, table.c.instructions)).all())


def test_roundtrip_repeat_and_unrelated_rows(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    before = read(connection)
    module.upgrade()
    module.upgrade()
    after = read(connection)
    assert {eid: after[eid] for eid in catalogue()} == catalogue()
    assert after["DOCTOR_ADDITION"] == before["DOCTOR_ADDITION"]
    module.downgrade()
    assert read(connection) == before


def test_preflight_conflict_causes_zero_writes(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    table = module._table()
    eid = next(eid for eid in catalogue() if eid not in OLD)
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions={"ru": "Clinician revision"}))
    before = read(connection)
    with pytest.raises(ValueError, match="Instruction edit conflict"):
        module.upgrade()
    assert read(connection) == before


def test_downgrade_preserves_later_edits_and_extra_locales(connection):
    module = migration()
    module.op = Operations(MigrationContext.configure(connection))
    module.upgrade()
    table = module._table()
    eid = next(eid for eid in catalogue() if eid not in OLD)
    edited = {**catalogue()[eid], "ru": "Later clinician revision", "de": "Additional locale"}
    connection.execute(table.update().where(table.c.exercise_id == eid).values(instructions=edited))
    module.downgrade()
    assert read(connection)[eid] == {"ru": "Later clinician revision", "de": "Additional locale"}
