"""Every ID a resolution names keeps a ledger row.

Measured 2026-10-05: the resolution files are read in name order, so b2b's entry (NEVER-FAIL-d4, -d6, -d8, -d18)
created NEVER-FAIL-d4's row before never-fail.json was read; never-fail's entry "d4, d5, d9, d13, d19, d21" then
matched that row by d4, and d5, d9, d13, d19, d21 were printed as unmatched and left the ledger (4 row groups).
"""
import importlib.util
from pathlib import Path

import pytest

from tests._git_history import missing_history, source_root

ROOT = Path(__file__).resolve().parents[2]
SOURCE = source_root(ROOT)

# scripts/build_defect_inheritance_ledger.py builds the ledger from this repository's history when it loads
# (`git diff`, `git grep`, `git log` against the baseline): every test here loads it, so every test needs it.
_NO_HISTORY = missing_history(ROOT)
pytestmark = pytest.mark.skipif(_NO_HISTORY is not None, reason=f"loads the ledger builder: {_NO_HISTORY}")


@pytest.fixture
def ledger(monkeypatch):
    spec = importlib.util.spec_from_file_location("ledger_builder", SOURCE / "scripts" / "build_defect_inheritance_ledger.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROWS", [])
    monkeypatch.setattr(module, "UNMATCHED", [])
    return module


def test_a_packed_entry_after_a_row_taken_by_its_first_id_keeps_its_other_ids(ledger, monkeypatch):
    entries = [
        ("b2b", {"ids": "NEVER-FAIL-d4, NEVER-FAIL-d6", "status": "ELIMINATED", "fix_commit": "", "test": ""}),
        ("never-fail", {"ids": "NEVER-FAIL-d4, NEVER-FAIL-d5, NEVER-FAIL-d9", "status": "ELIMINATED",
                        "fix_commit": "", "test": ""}),
        ("b2b", {"ids": "NEW-prescription-time", "status": "ELIMINATED", "fix_commit": "", "test": ""}),
    ]
    monkeypatch.setattr(ledger, "resolution_entries", lambda: iter(entries))
    ledger.apply_resolutions()
    carried = set().union(*(ledger.row_ids(r) for r in ledger.ROWS))
    assert {"NEVER-FAIL-d4", "NEVER-FAIL-d5", "NEVER-FAIL-d6", "NEVER-FAIL-d9", "NEW-prescription-time"} <= carried
    assert ledger.UNMATCHED == []
    v2_found = next(r for r in ledger.ROWS if "NEW-prescription-time" in ledger.row_ids(r))
    assert v2_found["status"] == ledger.E and "b2b" in v2_found["repro"]


def test_the_repository_ledger_loses_no_resolution_id():
    """The real resolutions against the real source rows (the module applies them when it loads)."""
    spec = importlib.util.spec_from_file_location("ledger_builder_full", SOURCE / "scripts" / "build_defect_inheritance_ledger.py")
    full = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(full)
    assert full.UNMATCHED == []


def test_a_later_entry_for_part_of_a_row_leaves_the_others_status(ledger, monkeypatch):
    """never-fail's entry listed d4, d5, d9 together; b2b's later entry for d4 alone may not restate d5 and d9."""
    entries = [
        ("never-fail", {"ids": "NEVER-FAIL-d4, NEVER-FAIL-d5, NEVER-FAIL-d9", "status": "ELIMINATED",
                        "fix_commit": "", "test": ""}),
        ("b2b", {"ids": "NEVER-FAIL-d4", "status": "OPEN-NEEDS-FIX", "fix_commit": "", "test": ""}),
    ]
    monkeypatch.setattr(ledger, "resolution_entries", lambda: iter(entries))
    ledger.apply_resolutions()
    status = {i: r["status"] for r in ledger.ROWS for i in ledger.row_ids(r)}
    assert status["NEVER-FAIL-d4"] == ledger.F
    assert status["NEVER-FAIL-d5"] == status["NEVER-FAIL-d9"] == ledger.E


def test_waves_apply_oldest_first():
    """spec-a.json (added 00:51) before b2a.json (02:24) and b2b.json (04:01), whatever their names sort as."""
    # The order is each file's adding commit; the assembled backend is a `git archive` export with no
    # history, where every wave reads as uncommitted (measured 2026-10-06). The module mark skips it there.
    spec = importlib.util.spec_from_file_location("ledger_builder_order", SOURCE / "scripts" / "build_defect_inheritance_ledger.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    waves = list(dict.fromkeys(w for w, _ in module.resolution_entries()))
    assert waves.index("spec-a") < waves.index("b2a") < waves.index("b2b")


def test_a_row_reads_the_pre_fix_run_of_its_own_fix_commit(ledger, monkeypatch):
    """One test file, two rows, two fix commits: each row's proof is the run on ITS fix's parent."""
    monkeypatch.setattr(ledger, "RUNS", {"tests/unit/test_shared.py": {
        "head": [3, 0, 0], "pre": "historical", "pre_by_commit": {"aaaaaaa": [3, 0, 0], "bbbbbbb": [0, 0, 3]}}})
    _, ok, fails = ledger.run_text("tests/unit/test_shared.py", "bbbbbbb")
    assert ok and fails
    _, ok, fails = ledger.run_text("tests/unit/test_shared.py", "aaaaaaa")
    assert ok and not fails, "another row's failing run may not prove this row"
    _, ok, fails = ledger.run_text("tests/unit/test_shared.py", None)
    assert ok and fails, "a row with no v2 fix keeps the file's historical proof"


def test_a_fix_older_than_v2_is_proven_only_by_a_recorded_reproduction(ledger, monkeypatch):
    entries = [
        ("w", {"ids": "OLD-1", "status": "ELIMINATED", "fix_commit": "", "test": "tests/unit/test_x.py",
               "fail_before": "old engine export 6a240767: the defect reproduced"}),
        ("w", {"ids": "OLD-2", "status": "ELIMINATED", "fix_commit": "", "test": "tests/unit/test_x.py",
               "fail_before": "n/a"}),
    ]
    monkeypatch.setattr(ledger, "resolution_entries", lambda: iter(entries))
    ledger.apply_resolutions()
    rows = {r["ids"]: r for r in ledger.ROWS}
    assert rows["OLD-1"]["predates_v2_repro"] and not rows["OLD-2"]["predates_v2_repro"]
