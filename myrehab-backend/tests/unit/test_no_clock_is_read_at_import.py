"""No test module reads the clock when it is imported: a test's time is read when the test runs.

Root (proven 2026-10-08/09): `TODAY = clinic_today()` at module level in
tests/integration/test_a_superseded_plan_is_not_executable.py ran when pytest IMPORTED the module.
The full gate collected at 23:43 Asia/Tashkent and ran tests/integration after 00:00, so the fixtures
built yesterday's tasks while app/services/task_service.py checked the real clinic day and refused
them (409 "Only a task scheduled for today can be executed."). Six failures followed: that module,
tests/integration/test_plans_replaced_before_r2_are_expired.py (which imported its TODAY) and the
patient-history contract (task-actions-on-expired-plan.json drifted on the same refusal). Each passed
in isolation, because collection and execution were then seconds apart.

The same shape -- a clock value captured at import and used by tests that run later -- stood in
seventeen modules across the engine and the host: module-level `NOW = datetime.now(...)`, values
derived from it (`THIS_WEEK = NOW - timedelta(days=2)`), and clock reads inside
`@pytest.mark.parametrize` arguments, which are also built at collection.

The invariant this file enforces over every tests/**/*.py: nothing evaluated at import -- module
statements, class bodies, decorators (parametrize lists), default arguments -- and nothing in a
fixture wider than one test (scope session/package/module/class) calls the clock. A test takes its
time from the `clinic_day` / `now_utc` fixtures (tests/conftest.py), read once when it starts, or
reads the clock inside its own body or a function-scoped fixture.
"""
from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]

# A call is a clock read when the called name says so: datetime.now(), datetime.utcnow(), date.today(),
# datetime.today(), clinic_now(), clinic_today(), utc_now(), _now(), time.time().
_CLOCK_NAMES = {"now", "utcnow", "today", "time.time"}
_CLOCK_SUFFIXES = ("_now", "_today")
_WIDE_SCOPES = {"session", "package", "module", "class"}


def _called_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        if func.attr == "time" and isinstance(func.value, ast.Name) and func.value.id == "time":
            return "time.time"
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _is_clock_read(call: ast.Call) -> bool:
    name = _called_name(call).lower()
    return name in _CLOCK_NAMES or name.endswith(_CLOCK_SUFFIXES)


def _fixture_scope(decorator: ast.expr) -> str | None:
    """The scope of a `@pytest.fixture(scope=...)` decorator, 'function' for a bare one, else None."""
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
    if name != "fixture":
        return None
    if isinstance(decorator, ast.Call):
        for keyword in decorator.keywords:
            if keyword.arg == "scope":
                return keyword.value.value if isinstance(keyword.value, ast.Constant) else "dynamic"
    return "function"


class _ImportTimeClock(ast.NodeVisitor):
    """Collects clock reads that run at import, or that a fixture wider than one test captures."""

    def __init__(self) -> None:
        self.reads: list[tuple[int, str]] = []

    def visit_Call(self, node: ast.Call) -> None:
        if _is_clock_read(node):
            self.reads.append((node.lineno, ast.unparse(node)))
        self.generic_visit(node)

    def _visit_def(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Evaluated when the `def` statement runs (at import for a module-level def): decorators,
        # default values, annotations. The body runs when called -- unless the function is a fixture
        # wider than one test, whose value outlives the test that first requested it.
        for decorator in node.decorator_list:
            self.visit(decorator)
        self.visit(node.args)
        if node.returns is not None:
            self.visit(node.returns)
        scopes = {_fixture_scope(d) for d in node.decorator_list} - {None}
        if scopes & (_WIDE_SCOPES | {"dynamic"}):
            for statement in node.body:
                self.visit(statement)

    visit_FunctionDef = _visit_def
    visit_AsyncFunctionDef = _visit_def

    def visit_arguments(self, node: ast.arguments) -> None:
        for default in [*node.defaults, *(d for d in node.kw_defaults if d is not None)]:
            self.visit(default)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.visit(node.args)  # the body runs when the lambda is called, inside a test


def import_time_clock_reads(source: str) -> list[tuple[int, str]]:
    visitor = _ImportTimeClock()
    visitor.visit(ast.parse(source))
    return visitor.reads


def test_no_test_module_reads_the_clock_at_import():
    offenders = []
    files = sorted(p for p in TESTS.rglob("*.py") if "__pycache__" not in p.parts)
    assert len(files) > 100, f"scanned only {len(files)} files under {TESTS}: the scan itself is broken"
    for path in files:
        for line, call in import_time_clock_reads(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(TESTS.parent).as_posix()}:{line}: {call}")
    assert offenders == [], (
        f"{len(offenders)} clock read(s) at import time (or in a fixture wider than one test). The value "
        "is captured when pytest collects the module, minutes to hours before the test runs; across a "
        "midnight it is yesterday. Use the `clinic_day` / `now_utc` fixtures (tests/conftest.py) or read "
        "the clock inside the test:\n" + "\n".join(offenders)
    )


# The detector itself, on the shapes it must and must not flag -- so it cannot pass by going blind.
_FLAGGED = [
    "from app.core.clinic_time import clinic_today\nTODAY = clinic_today()\n",
    "from datetime import datetime, timezone\nNOW = datetime.now(timezone.utc)\n",
    "import datetime\nSTAMP = datetime.datetime.utcnow()\n",
    "from datetime import date, timedelta\nYESTERDAY = date.today() - timedelta(days=1)\n",
    "import time\nSTARTED = time.time()\n",
    "class T:\n    when = clinic_now()\n",
    "from app.services.x import _now\nNOW = _now()\n",
    "import pytest\n@pytest.mark.parametrize('cutoff', [datetime.now(timezone.utc)])\ndef test_x(cutoff): pass\n",
    "def helper(at=datetime.now(timezone.utc)):\n    return at\n",
    "import pytest\n@pytest.fixture(scope='module')\ndef now():\n    return datetime.now(timezone.utc)\n",
    "import pytest\n@pytest.fixture(scope='session')\ndef day():\n    return clinic_today()\n",
]
_NOT_FLAGGED = [
    "def test_x():\n    today = clinic_today()\n",
    "import pytest\n@pytest.fixture\ndef now_utc():\n    return datetime.now(timezone.utc)\n",
    "import pytest\n@pytest.fixture(scope='function')\ndef day():\n    return clinic_today()\n",
    "import pytest\n@pytest.mark.parametrize('cutoff', [lambda: datetime.now(timezone.utc)])\ndef test_x(cutoff): pass\n",
    "from datetime import datetime, timezone\nFIXED = datetime(2026, 10, 6, tzinfo=timezone.utc)\n",
    "class T:\n    def test_x(self):\n        return datetime.utcnow()\n",
    "STATE = unknown()\n",
]


def test_the_detector_flags_every_import_time_clock_shape():
    missed = [source for source in _FLAGGED if not import_time_clock_reads(source)]
    assert missed == []


def test_the_detector_leaves_run_time_clock_reads_alone():
    flagged = {source: import_time_clock_reads(source) for source in _NOT_FLAGGED}
    assert {source: reads for source, reads in flagged.items() if reads} == {}
