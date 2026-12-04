"""v1101 is self-contained and keeps its meaning (SPEC-X10).

The revision used to import `retire_wrong_scope_rows` (and through it the runtime
`_UNSCOPED_INTERVENTIONS` list) from app/services/cached_evidence_store.py. That
list is a hardcoded clinical-domain table and is gone from app/; a migration must
not change meaning when later code moves, so v1101 now states its four terms and
its rule itself. This pins both: it imports nothing from app/, and on a real
SQLite `evidence_cache` table it retires exactly the rows the rule names.
"""
import ast
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "alembic" / "versions" / "v1101_retire_wrong_scope_evidence_rows.py"
CUTOFF = datetime(2026, 9, 4, tzinfo=timezone.utc)
BEFORE, AFTER = CUTOFF - timedelta(days=3), CUTOFF + timedelta(days=1)

# (intervention, result_count, refreshed_at, is_active) -> retired?
ROWS = [
    ("drug interaction", 3, BEFORE, True, True),
    ("Drug Interaction AND warfarin AND apixaban", 2, BEFORE, True, True),
    ("dietary supplement", 1, BEFORE, True, True),
    ("diet therapy", 4, BEFORE, True, True),
    ("clinical practice guideline", 5, BEFORE, True, True),
    ("drug interaction", 0, BEFORE, True, False),  # empty: already a miss
    ("diet therapy", 2, AFTER, True, False),  # written after the cutoff
    ("dietary supplement", 2, None, True, False),  # NULL refreshed_at: already miss-equivalent
    ("clinical practice guideline", 2, BEFORE, False, False),  # already inactive
    ("rehabilitation", 7, BEFORE, True, False),
    ("exercise therapy", 7, BEFORE, True, False),
    ("drug interactions review", 3, BEFORE, True, False),  # leading term is not one of the four
]


def _migration():
    spec = importlib.util.spec_from_file_location("v1101", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _table(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE evidence_cache (id INTEGER PRIMARY KEY, condition VARCHAR(255) NOT NULL, "
            "intervention VARCHAR(255) NOT NULL, lookup_key VARCHAR(64) NOT NULL UNIQUE, "
            "result_count INTEGER, refreshed_at DATETIME, is_active BOOLEAN)"
        ))
        for i, (intervention, count, refreshed, active, _retired) in enumerate(ROWS):
            conn.execute(
                text("INSERT INTO evidence_cache (id, condition, intervention, lookup_key, result_count, "
                     "refreshed_at, is_active) VALUES (:i, 'c', :iv, :k, :n, :r, :a)"),
                {"i": i, "iv": intervention, "k": f"k{i}", "n": count, "r": refreshed, "a": active},
            )


def test_the_revision_imports_nothing_from_app():
    tree = ast.parse(PATH.read_text(encoding="utf-8"))
    modules = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)] + [
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    ]
    assert not [m for m in modules if m and m.split(".")[0] == "app"], modules


@pytest.mark.parametrize("apply", [False, True])
def test_it_retires_exactly_the_wrong_scope_rows(apply):
    engine = create_engine("sqlite://")
    _table(engine)
    with engine.begin() as conn:
        result = _migration().retire_wrong_scope_rows(conn, written_before=CUTOFF, apply=apply)
    expected = {i for i, row in enumerate(ROWS) if row[-1]}
    assert result["retired"] == len(expected) == 5
    assert result["interventions"] == sorted(
        {"drug interaction", "Drug Interaction AND warfarin AND apixaban", "dietary supplement",
         "diet therapy", "clinical practice guideline"}
    )
    assert result["applied"] is apply
    with engine.connect() as conn:
        inactive = {r[0] for r in conn.execute(text("SELECT id FROM evidence_cache WHERE NOT is_active"))}
    already = {i for i, row in enumerate(ROWS) if not row[3]}
    assert inactive == (expected | already if apply else already)


def test_nothing_to_retire_writes_nothing():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE evidence_cache (id INTEGER PRIMARY KEY, intervention VARCHAR(255), "
            "result_count INTEGER, refreshed_at DATETIME, is_active BOOLEAN)"
        ))
        conn.execute(text("INSERT INTO evidence_cache VALUES (1, 'rehabilitation', 3, :r, 1)"), {"r": BEFORE})
        result = _migration().retire_wrong_scope_rows(conn, written_before=CUTOFF, apply=True)
    assert result == {"interventions": [], "retired": 0, "applied": False}
