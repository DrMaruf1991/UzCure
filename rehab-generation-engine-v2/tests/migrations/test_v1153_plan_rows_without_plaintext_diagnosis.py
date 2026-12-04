"""v1153 removes the plaintext diagnosis copies from stored engine plan rows (E5-1 diagnosis, W6-e).

Runs the revision's upgrade and downgrade on a real SQLite table; the chain keeps one head.
"""
import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1153_plan_rows_without_plaintext_diagnosis.py"
DIAG = "Synthetic diagnosis QZ-81"


def _migration():
    spec = importlib.util.spec_from_file_location("v1153", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw(diagnosis):
    return json.dumps({"plan_metadata": {"patient_id": "7", "diagnosis_short": diagnosis}, "phases": [{}]})


ROWS = [
    # id, engine_version, plan_text, ai_raw_response
    (1, "v2", f"{DIAG} — 1 phases over 6 weeks", _raw(DIAG)),
    (2, "v2", f"{DIAG} — фаз: 1; недель: 6\n\nMDT amendment: keep", _raw(DIAG)),
    (3, "v2", DIAG[:10], _raw(DIAG)),  # the writer's 2000-character cut fell inside the diagnosis
    (4, "v2", "Doctor's own summary", _raw(DIAG)),
    (5, None, f"{DIAG} — manual", _raw(DIAG)),  # not an engine row
    (6, "v2", "Rehabilitation — 1 phases over 6 weeks", _raw("")),
    (7, "v2", None, None),
]


def _run(direction):
    migration = _migration()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY, engine_version TEXT, plan_text TEXT, "
                "ai_raw_response TEXT)"
            )
        )
        for row in ROWS:
            conn.execute(text("INSERT INTO rehab_plans VALUES (:a, :b, :c, :d)"), dict(zip("abcd", row)))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        if direction == "down":
            migration.downgrade()
        return {r[0]: r for r in conn.execute(text("SELECT id, plan_text, ai_raw_response FROM rehab_plans"))}


def test_upgrade_removes_only_the_engine_copies():
    stored = _run("up")
    assert stored[1][1] == "1 phases over 6 weeks"
    assert stored[2][1] == "фаз: 1; недель: 6\n\nMDT amendment: keep"
    assert stored[3][1] is None
    assert stored[4][1] == "Doctor's own summary"
    for plan_id in (1, 2, 3, 4):
        assert json.loads(stored[plan_id][2])["plan_metadata"] == {"patient_id": "7", "diagnosis_short": ""}
        assert DIAG not in (stored[plan_id][1] or "") + stored[plan_id][2]
    assert stored[5][1:] == ROWS[4][2:]  # a non-engine row is untouched
    assert stored[6][1:] == ROWS[5][2:]
    assert stored[7][1:] == (None, None)


def test_upgrade_is_idempotent():
    migration = _migration()
    once = migration.scrubbed(ROWS[0][2], ROWS[0][3])
    assert migration.scrubbed(once[0], once[1]) is None


def test_downgrade_runs_and_restores_no_plaintext():
    stored = _run("down")
    assert all(DIAG not in (r[1] or "") + (r[2] or "") for i, r in stored.items() if i != 5)


def test_the_chain_has_one_head_and_it_is_reachable():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(ROOT / "alembic"))
    assert len(script.get_heads()) == 1
    revisions = {revision.revision for revision in script.walk_revisions()}
    assert "v1153_plan_rows_without_plaintext_diagnosis" in revisions
