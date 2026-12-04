"""Ratchet: from v1188 on, a downgrade that destroys stored data proves it holds none first.

The PostgreSQL behaviour is proven by test_a_downgrade_never_destroys_recorded_history.py
for the five revisions that lacked it (R3, 2026-10-09). This static guard keeps the class
closed for every later revision: a downgrade() of a revision after v1187 (staging and
preview were promoted from v1187; every revision since is on the recovery path of that
release) that drops a table or a column, or changes a column's type, must first reach a
refusal: a `raise`, or a call to a function whose name says it refuses or proves
(`refuse_if_present` from alembic/frozen/history_preservation_20261009.py,
v1203's `_prove_no_native_bindings`). A drop with no refusal before it fails here.

Blind spot, stated: this sees the shape, not the predicate. Whether the refusal looks at
the right rows is what the PostgreSQL test proves for the revisions it names.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
FIRST = 1188
_SQL_DESTROYS = re.compile(r"\bDROP\s+(TABLE|COLUMN)\b|\bALTER\s+COLUMN\s+\w+\s+(SET\s+DATA\s+)?TYPE\b", re.I)
_GUARD = re.compile(r"refuse|prove", re.I)


def _number(path: Path) -> int | None:
    match = re.match(r"v(\d+)_", path.name)
    return int(match.group(1)) if match else None


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _destroys(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        name = _name(node.func)
        if name in {"drop_table", "drop_column"}:
            return True
        if name == "alter_column" and any(k.arg == "type_" for k in node.keywords):
            return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(_SQL_DESTROYS.search(node.value))
    return False


def _guards(node: ast.AST) -> bool:
    if isinstance(node, ast.Raise):
        return True
    return isinstance(node, ast.Call) and bool(_GUARD.search(_name(node.func)))


def _unguarded(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name == "downgrade":
            nodes = sorted(
                (n for n in ast.walk(fn) if hasattr(n, "lineno")),
                key=lambda n: (n.lineno, n.col_offset),
            )
            for node in nodes:
                if _guards(node):
                    return False
                if _destroys(node):
                    return True
    return False


def _revisions():
    return sorted(p for p in VERSIONS.glob("v*.py") if (_number(p) or 0) >= FIRST)


def test_the_guard_reads_the_window():
    names = {p.name for p in _revisions()}
    assert "v1188_submission_deadline.py" in names and "v1208_exercise_media_registrations.py" in names


def test_the_guard_sees_an_unguarded_drop(tmp_path):
    probe = tmp_path / "v9999_probe.py"
    probe.write_text("def downgrade():\n    op.drop_table('t')\n", encoding="utf-8")
    assert _unguarded(probe)
    probe.write_text(
        "def downgrade():\n    _history().refuse_if_present(b, 't', 'TRUE', 'x')\n    op.drop_table('t')\n",
        encoding="utf-8",
    )
    assert not _unguarded(probe)
    probe.write_text("def downgrade():\n    op.execute('ALTER TABLE t ALTER COLUMN c TYPE date')\n", encoding="utf-8")
    assert _unguarded(probe)


def test_no_destructive_downgrade_after_v1187_is_unguarded():
    unguarded = [p.name for p in _revisions() if _unguarded(p)]
    assert unguarded == [], f"downgrades that destroy data without a refusal first: {unguarded}"
