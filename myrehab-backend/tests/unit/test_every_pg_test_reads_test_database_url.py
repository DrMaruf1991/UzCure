"""F-07 (Fable red-team, b90074c): every PostgreSQL test reads ONE variable, TEST_DATABASE_URL.

The release gate exports TEST_DATABASE_URL. Tests that read another name for the same kind of
database (RATE_LIMIT_TEST_DATABASE_URL, PG_TEST_URL, REPO_TEST_DATABASE_URL,
SOURCE_PERMISSION_TEST_DATABASE_URL, BOOTSTRAP_TEST_DATABASE_URL, ...) found it unset and SKIPPED:
the full gate full-b90074c-01 skipped 18 polling-capacity tests, the only PostgreSQL registry-read
guard and others that way. A guard that never runs is a defect.

This test parses every tests/**/*.py (AST) and fails on any read -- os.environ.get(...),
os.getenv(...), os.environ[...] -- of a database-URL / DSN variable other than:
  * TEST_DATABASE_URL, the one variable;
  * DATABASE_URL and APP_DATABASE_URL, which tests/conftest.py PINS to TEST_DATABASE_URL (or to
    the local SQLite file when it is unset) before any test runs, so reading them reads the same
    database. Writing them (setdefault / assignment) is not a read and is not matched.
A test that needs its own database creates it on that server (conftest `pg_scratch_database`,
tests/migrations/test_schema_drift_gate._throwaway_migrated_db, _deploy_role_database).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
DATABASE_VARIABLE = re.compile(r"(DATABASE_URL|DSN|PG_[A-Z_]*URL|POSTGRES[A-Z_]*URL|_DB_URL)$")
ALLOWED = {"TEST_DATABASE_URL", "DATABASE_URL", "APP_DATABASE_URL"}
_READERS = {"os.environ.get", "os.getenv", "environ.get", "getenv"}


def _reads(source: str) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(source)):
        name = None
        if isinstance(node, ast.Call) and ast.unparse(node.func) in _READERS and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            name = node.args[0].value
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) \
                and ast.unparse(node.value) in {"os.environ", "environ"} \
                and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            name = node.slice.value
        if name and DATABASE_VARIABLE.search(name) and name not in ALLOWED:
            found.append((node.lineno, name))
    return found


def test_the_scanner_sees_every_reading_form():
    for sample in ('os.environ.get("RATE_LIMIT_TEST_DATABASE_URL")', "os.getenv('PG_TEST_URL')",
                   'x = os.environ["REPO_TEST_DATABASE_URL"]', 'getenv("BOOTSTRAP_TEST_DATABASE_URL")',
                   'os.environ.get("PATIENT_HTML_CONTRACT_DATABASE_URL", "")', 'os.getenv("GATE_DSN")'):
        assert _reads(sample), sample
    for sample in ('os.environ.get("TEST_DATABASE_URL")', 'os.environ.setdefault("DATABASE_URL", "sqlite://")',
                   'os.environ["DATABASE_URL"] = url', 'os.environ.get("APP_DATABASE_URL", "")',
                   'os.environ.get("OPENAI_API_KEY")'):
        assert not _reads(sample), sample


def test_no_test_reads_a_second_database_variable():
    offenders = []
    for path in sorted(TESTS.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for line, name in _reads(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(TESTS.parent).as_posix()}:{line}: {name}")
    assert offenders == [], (
        "PostgreSQL tests must read TEST_DATABASE_URL (the gate exports only that); these read "
        "another variable and skip in the gate:\n" + "\n".join(offenders)
    )
