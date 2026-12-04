"""Schema creation and populated catalogue integrity are distinct contracts."""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "filename", ["v1140_instruction_locales.py", "v1141_complete_instruction_locales.py"]
)
@pytest.mark.parametrize("populated", [False, True])
def test_only_a_completely_empty_registry_can_defer_data_release(filename, populated):
    spec = importlib.util.spec_from_file_location(
        "empty_registry_migration", ROOT / "alembic/versions" / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE exercise_library (exercise_id TEXT PRIMARY KEY, instructions JSON)"
        )
        if populated:
            conn.execute(
                module._table()
                .insert()
                .values(exercise_id="CLINICIAN_ONLY", instructions={"en": "Keep this"})
            )
        module.op = Operations(MigrationContext.configure(conn))
        if populated:
            with pytest.raises(ValueError, match="Missing canonical exercises"):
                module.upgrade()
        else:
            module.upgrade()
            assert (
                conn.execute(sa.select(sa.func.count()).select_from(module._table())).scalar_one()
                == 0
            )
