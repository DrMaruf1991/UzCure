"""DD-9 (v1100): CONCURRENTLY index DDL is never issued from inside a DO block or function.

PostgreSQL refuses `CREATE/DROP INDEX CONCURRENTLY` from a function body ("cannot be
executed from a function"); a DO block is one. v1100 EXECUTEd `DROP INDEX
CONCURRENTLY` inside `DO $$ ... $$`, so the branch that exists to repair an INVALID
index left by a failed concurrent build failed the migration instead.

Whole class: every migration's source is scanned. The v1100 repair is driven with a
recording connection (the PostgreSQL statement order; the DDL itself is PG-only).
"""
from __future__ import annotations

import importlib.util
import re
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
_BODY = re.compile(r"(?:DO\s*\$\$|AS\s*\$\$)(.*?)\$\$", re.IGNORECASE | re.DOTALL)


def test_no_migration_issues_concurrent_index_ddl_from_a_function_body():
    offenders = [
        path.name
        for path in sorted(VERSIONS.glob("*.py"))
        for body in _BODY.findall(path.read_text(encoding="utf-8"))
        if "CONCURRENTLY" in body.upper()
    ]
    assert offenders == []


class _Recorder:
    def __init__(self, invalid):
        self.invalid = invalid
        self.statements: list[str] = []
        self.dialect = type("D", (), {"name": "postgresql"})()

    def exec_driver_sql(self, sql):
        self.statements.append(" ".join(sql.split()))
        invalid = self.invalid

        class _R:
            def scalar(self):
                return invalid

        return _R()


def _v1100(recorder):
    path = next(VERSIONS.glob("v1100_*.py"))
    spec = importlib.util.spec_from_file_location("v1100", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class _Op:
        def get_bind(self):
            return recorder

        def execute(self, sql):
            recorder.statements.append(" ".join(str(sql).split()))

        def get_context(self):
            class _Ctx:
                @contextmanager
                def autocommit_block(self):
                    yield

            return _Ctx()

    module.op = _Op()
    return module


@pytest.mark.parametrize("invalid", [True, False, None])
def test_v1100_drops_only_an_invalid_index_with_a_top_level_statement(invalid):
    recorder = _Recorder(invalid)
    try:
        _v1100(recorder).upgrade()
    except Exception:  # the assertion DO block needs a real database; order is what matters
        pass
    drops = [s for s in recorder.statements if s.upper().startswith("DROP INDEX CONCURRENTLY")]
    assert len(drops) == (1 if invalid else 0), recorder.statements
    assert not [s for s in recorder.statements if s.upper().startswith("DO") and "CONCURRENTLY" in s.upper()]
