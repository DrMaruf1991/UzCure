"""v1152 scrubs the plaintext patient name from stored plan rows (E5-1); runs on a real SQLite table."""
import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text

PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "v1152_plan_rows_without_patient_name.py"


def _migration():
    spec = importlib.util.spec_from_file_location("v1152", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_blanks_the_name_and_keeps_everything_else(monkeypatch):
    migration = _migration()
    engine = create_engine("sqlite://")
    rows = {
        1: {"plan_metadata": {"patient_id": "7", "patient_name": "Stored Name"}, "phases": [{"phase_number": 1}]},
        2: {"plan_metadata": {"patient_id": "8", "patient_name": ""}, "phases": []},
        3: {"phases": []},
    }
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY, ai_raw_response TEXT)"))
        for plan_id, value in rows.items():
            conn.execute(text("INSERT INTO rehab_plans VALUES (:id, :raw)"), {"id": plan_id, "raw": json.dumps(value)})
        conn.execute(text("INSERT INTO rehab_plans VALUES (4, NULL)"))
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn, raising=False)
        migration.upgrade()
        stored = {i: (json.loads(r) if r else None) for i, r in conn.execute(text("SELECT id, ai_raw_response FROM rehab_plans"))}
    assert stored[1]["plan_metadata"] == {"patient_id": "7", "patient_name": ""}
    assert stored[1]["phases"] == [{"phase_number": 1}]
    assert stored[2] == rows[2] and stored[3] == rows[3] and stored[4] is None
    assert "Stored Name" not in json.dumps(stored)
