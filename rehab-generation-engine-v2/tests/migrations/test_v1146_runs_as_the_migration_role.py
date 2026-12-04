"""E4-1, CB v1145: v1146 and v1182 install the admission guard whatever the migrating role.

app/db/generation_admission.py raised ValueError for a role that is neither superuser nor
BYPASSRLS, so v1146 stopped `alembic upgrade head` under the deploy's migration role. The
first fix skipped the install for that role, which left every deployed database without a
guard (every enqueue: operator alert guard_unavailable). The count now scopes itself
(v1182, generation_admission_counts), so no privilege is needed and nothing is skipped.

Offline half: the revisions execute their SQL against a recording PostgreSQL-dialect
connection without consulting the role. The end-to-end proof as a real non-superuser
role is tests/migrations/test_generation_admission_under_the_deploy_roles.py (PostgreSQL).
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

from app.db import generation_admission

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"


class _Connection:
    def __init__(self):
        self.statements: list[str] = []
        self.dialect = type(
            "D", (), {"name": "postgresql",
                      "identifier_preparer": type("P", (), {"quote": staticmethod(lambda s: s)})()}
        )()

    def execute(self, clause, *args, **kwargs):
        sql = str(clause)
        self.statements.append(sql)
        assert "rolsuper" not in sql or "session_user" in sql, "the installer must not consult the role"

        class _R:
            def scalar_one(self):
                raise AssertionError("the installer reads nothing")

        return _R()


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(name: str, monkeypatch) -> list[str]:
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    connection = _Connection()
    migration = _load(name)
    migration.op = type("Op", (), {"get_bind": staticmethod(lambda: connection)})()
    migration.upgrade()
    return connection.statements


def test_v1146_installs_for_any_migrating_role(monkeypatch):
    created = " ".join(_run("v1146_generation_admission_bounds", monkeypatch))
    assert "check_generation_admission" in created and "admission_config" in created


def test_v1182_installs_the_self_scoping_count(monkeypatch):
    created = " ".join(_run("v1182_generation_admission_counts_every_clinic", monkeypatch))
    assert "generation_admission_counts" in created
    assert "set_config('app.bypass_rls', 'on', true)" in created


def test_the_application_installer_is_the_head_revision(monkeypatch):
    """ORM-built test schemas get exactly the SQL production gets from v1182."""
    tree = ast.parse((VERSIONS / "v1182_generation_admission_counts_every_clinic.py").read_text(encoding="utf-8"))
    frozen = {node.targets[0].id: ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and node.targets[0].id in ("COUNTS_SQL", "CHECK_SQL")}
    assert frozen["COUNTS_SQL"] == generation_admission.COUNTS_SQL
    assert frozen["CHECK_SQL"] == generation_admission.SQL
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    connection = _Connection()
    assert generation_admission.install_generation_admission(connection) is True
    assert generation_admission.COUNTS_SQL in connection.statements


def test_another_dialect_installs_nothing():
    connection = _Connection()
    connection.dialect.name = "sqlite"
    assert generation_admission.install_generation_admission(connection) is False
    assert connection.statements == []
