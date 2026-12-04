"""E5-10: no dormant clinical-rule store survives, as a table or as a model.

Owner rule: only the exercise registry, its four-language instructions and
videos are deterministic clinical data. Thirteen rule tables (one with 107
seeded per-condition precautions) kept live ORM models although no engine
module read them; any future reader would re-arm them.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

import app.models  # noqa: F401  (registers every model)
from app.db.database import Base
from tests.migrations._deploy_role_database import PG_TEST_URL, alembic_as_owner, deploy_role_database

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v1172_drop_dormant_clinical_rule_tables.py"


def _load(monkeypatch=None, connection=None):
    spec = importlib.util.spec_from_file_location("v1172", _PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    if monkeypatch is not None:
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    return migration


_DORMANT = {
    "advisory_templates", "comorbidity_priorities", "comorbidity_synergy_rules",
    "condition_data_rules", "condition_precautions", "contradiction_rules",
    "generation_configs", "guideline_versions", "non_rehab_icd_patterns",
    "pharmacogenomic_rules", "routing_trigger_rules", "session_templates", "stop_rules",
}


def test_no_model_maps_a_dormant_clinical_rule_table():
    mapped = _DORMANT & set(Base.metadata.tables)
    assert not mapped, f"rule tables still mapped by an ORM model: {sorted(mapped)}"
    assert set(_load().DROPPED_TABLES) == _DORMANT


@pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")
def test_upgrade_drops_every_rule_table_with_its_rows_and_downgrade_restores_empty_schema():
    # PostgreSQL, as the deploy's migration role: the downgrade now restores the exact
    # pre-v1172 DDL (pg_dump), which SQLite cannot run (E5 per-revision downgrade audit).
    with deploy_role_database("o47v1172") as db:
        alembic_as_owner(db, "upgrade", "v1171_deactivation_guard_reads_plan_exercises")
        engine = create_engine(db.superuser_url)
        try:
            with engine.begin() as connection:
                connection.execute(text(
                    "INSERT INTO condition_precautions (condition_code, condition_name) VALUES ('c', 'n')"
                ))
                before = set(inspect(connection).get_table_names())
            assert _DORMANT <= before

            alembic_as_owner(db, "upgrade", "v1172_drop_dormant_clinical_rule_tables")
            with engine.connect() as connection:
                tables = set(inspect(connection).get_table_names())
            assert not (_DORMANT & tables)
            assert "exercise_library" in tables, "the registry is not a rule store"

            alembic_as_owner(db, "downgrade", "v1171_deactivation_guard_reads_plan_exercises")
            with engine.connect() as connection:
                assert _DORMANT <= set(inspect(connection).get_table_names())
                assert connection.execute(text("SELECT COUNT(*) FROM condition_precautions")).scalar() == 0, (
                    "downgrade restored seeded rule rows"
                )
        finally:
            engine.dispose()


def test_the_assembled_backend_drops_the_host_copies_of_the_deleted_models():
    # assemble.sh deletes every `remove` path of host-integration/engine-removed-files.txt.
    listed = (Path(__file__).resolve().parents[2] / "host-integration/engine-removed-files.txt").read_text(
        encoding="utf-8")
    removed = {line.split("\t")[1] for line in listed.splitlines() if line.startswith("remove\t")}
    models = Path(app.models.__file__).parent
    for module in (
        "advisory_template", "comorbidity_priority", "comorbidity_synergy_rule", "condition_data_rule",
        "contradiction_rule", "generation_config", "guideline_version", "non_rehab_icd_pattern",
        "pharmacogenomic_rule", "routing_trigger_rule", "session_template", "stop_rule",
    ):
        assert not (models / f"{module}.py").exists()
        assert f"app/models/{module}.py" in removed, f"{module}.py would survive the host overlay"


@pytest.mark.parametrize("table", sorted(_DORMANT))
def test_no_engine_or_service_module_names_a_dropped_table(table):
    root = Path(__file__).resolve().parents[2] / "app"
    hits = [
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if f'"{table}"' in p.read_text(encoding="utf-8") or f"'{table}'" in p.read_text(encoding="utf-8")
    ]
    assert not hits, f"{table} is still named by {hits}"
