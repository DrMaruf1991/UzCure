"""E5: no revision commits or rolls back the transaction alembic runs it in.

14553b8142df's downgrade called `connection.commit()`. That ended the transaction
alembic opened for the whole run; every later step ran in a fresh transaction that
nobody committed, so `alembic downgrade base` exited 0 while PostgreSQL rolled back
everything after it (measured 2026-10-05: 146 tables and two version rows left).
A revision that must leave the transaction uses `op.get_context().autocommit_block()`,
which alembic resumes correctly.
"""
from __future__ import annotations

import re
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
_ENDS_TRANSACTION = re.compile(
    r"\.(commit|rollback)\(\s*\)|execute\(\s*[rbf]?[\"'](\s*)(COMMIT|ROLLBACK|END)\b",
    re.IGNORECASE,
)


def _code(source: str) -> str:
    # Comments only; a docstring that mentions COMMIT is not a call.
    return "\n".join(line.split("#", 1)[0] for line in source.splitlines())


def test_no_revision_commits_or_rolls_back_mid_run():
    offenders = sorted(
        path.name
        for path in VERSIONS.glob("*.py")
        if _ENDS_TRANSACTION.search(_code(path.read_text(encoding="utf-8")))
    )
    assert offenders == []


def test_the_guard_sees_the_old_14553b8142df_call():
    assert _ENDS_TRANSACTION.search("    connection.commit()\n")
    assert _ENDS_TRANSACTION.search('    op.execute("COMMIT")\n')
