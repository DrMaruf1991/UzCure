"""v1154 removes the case-text keys of `__meta.safety` from stored engine plan rows (C1-10).

Upgrade and downgrade on a real SQLite table; the migration's key list equals the writer's.
"""
import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1154_plan_rows_without_safety_case_text.py"
CASE = "ZZCASE55 conflict quoted from the case"


def _migration():
    spec = importlib.util.spec_from_file_location("v1154", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw():
    return json.dumps(
        {
            "phases": [{"phase_number": 1}],
            "__meta": {
                "model": "m",
                "safety": {
                    "pipeline": "three-layer",
                    "media_bindings": [{"claim_path": "phases.0.exercises.0"}],
                    "disclosure_provenance": [{"text": CASE}],
                    "disclosed_absences": [CASE],
                    "evidence_query_audit": [{"query": CASE}],
                    "evidence_need_routing": [{"need": CASE}],
                    "registry_names_rebound": [{"was": CASE}],
                },
            },
        }
    )


def _run(*, down: bool):
    migration = _migration()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY, engine_version TEXT, ai_raw_response TEXT)"))
        conn.execute(text("INSERT INTO rehab_plans VALUES (1, 'v2', :r)"), {"r": _raw()})
        conn.execute(text("INSERT INTO rehab_plans VALUES (2, NULL, :r)"), {"r": _raw()})
        conn.execute(text("INSERT INTO rehab_plans VALUES (3, 'v2', NULL)"))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        if down:
            migration.downgrade()
        return {r[0]: r[1] for r in conn.execute(text("SELECT id, ai_raw_response FROM rehab_plans"))}


def test_upgrade_removes_the_case_text_and_keeps_what_delivery_reads():
    stored = _run(down=False)
    assert "ZZCASE55" not in stored[1]
    safety = json.loads(stored[1])["__meta"]["safety"]
    assert safety == {"pipeline": "three-layer", "media_bindings": [{"claim_path": "phases.0.exercises.0"}]}
    assert stored[2] == _raw() and stored[3] is None  # non-engine and empty rows untouched


def test_upgrade_is_idempotent_and_downgrade_restores_nothing():
    migration = _migration()
    once = migration.scrubbed(_raw())
    assert migration.scrubbed(once) is None
    assert "ZZCASE55" not in _run(down=True)[1]


def test_the_migration_and_the_writer_remove_the_same_keys():
    from app.features.plan_generation.infrastructure.plan_writer import SAFETY_META_CASE_TEXT_KEYS

    # Keys introduced after v1154 cannot be in a row it migrated: no row held them.
    introduced_later = {"safety_domain_audit"}  # B2B (2026-10-05)
    assert set(_migration().CASE_TEXT_KEYS) == set(SAFETY_META_CASE_TEXT_KEYS) - introduced_later


def test_one_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
    assert "v1154_plan_rows_without_safety_case_text" in {r.revision for r in script.walk_revisions()}
