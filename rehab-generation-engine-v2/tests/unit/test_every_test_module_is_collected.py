"""A module that defines tests is a module pytest collects (B08-2).

`tests/unit/llm_error_classifier.py` held 15 test functions under a name that
`python_files = test_*.py` never matches, so none of them ran anywhere. It had
also gone stale: its successor, `test_llm_error_classifier.py`, was rewritten
for DPB-5 (a plain exception's text is never read as a provider status), and
the uncollected copy still asserted the refuted behaviour. A test nobody runs
is not evidence; a contradictory one is worse.

This walks every directory pytest.ini names in `testpaths` and refuses a
Python module that defines a `test_` function but whose file name pytest would
not collect.
"""

from __future__ import annotations

import configparser
import fnmatch
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_TEST_FUNCTION = re.compile(r"^\s*(?:async\s+)?def\s+test_\w*\s*\(", re.MULTILINE)


def _pytest_ini() -> configparser.SectionProxy:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(_ROOT / "pytest.ini", encoding="utf-8")
    return parser["pytest"]


def _lines(value: str) -> list[str]:
    return [
        line.split("#", 1)[0].strip()
        for line in value.splitlines()
        if line.split("#", 1)[0].strip()
    ]


def test_every_module_that_defines_tests_matches_python_files():
    ini = _pytest_ini()
    patterns = ini.get("python_files", "test_*.py").split()
    roots = [_ROOT / path for path in _lines(ini.get("testpaths", "tests"))]
    uncollected: list[str] = []
    for root in roots:
        files = [root] if root.is_file() else sorted(root.rglob("*.py"))
        for path in files:
            if "__pycache__" in path.parts or path.name in ("conftest.py", "__init__.py"):
                continue
            if any(fnmatch.fnmatch(path.name, pattern) for pattern in patterns):
                continue
            if _TEST_FUNCTION.search(path.read_text(encoding="utf-8", errors="replace")):
                uncollected.append(path.relative_to(_ROOT).as_posix())
    assert not uncollected, f"test functions pytest never collects: {uncollected}"
