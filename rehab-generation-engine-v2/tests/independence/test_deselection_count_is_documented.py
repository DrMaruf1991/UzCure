"""EXCLUDED_TESTS.md states the number of deselected test ids; it must equal tests/v2_non_engine_tests.txt.

Measured 2026-10-05: the document said 148 while the list held 208 ids.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_documented_count_matches_the_list():
    listed = [line for line in (ROOT / "tests" / "v2_non_engine_tests.txt").read_text(encoding="utf-8").splitlines()
              if line and not line.startswith("#")]
    if (ROOT / "ENGINE_FILES.txt").exists():
        # The assembled backend (host-integration/assemble.sh): host code is present, so assemble.sh
        # empties the list and every test runs; the documented count is the engine checkout's.
        assert listed == [], "the assembled backend deselects nothing"
        return
    stated = re.search(r"^(\d+) test ids", (ROOT / "EXCLUDED_TESTS.md").read_text(encoding="utf-8"), re.M)
    assert stated, "EXCLUDED_TESTS.md no longer states the deselected count"
    assert int(stated.group(1)) == len(listed)
