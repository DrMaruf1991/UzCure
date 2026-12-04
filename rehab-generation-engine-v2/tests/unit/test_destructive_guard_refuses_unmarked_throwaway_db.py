"""RC-026 negative: the destructive-target guard keeps refusing an unmarked database.

The teardown errors in tests/migrations/test_erasure_real_schema.py were fixed in
the test (its engine swap is now undone before the autouse truncation), never by
relaxing this guard. A throwaway drift-gate database without the test marker
must still be refused. Adapted from the independent auditor's probe
work/claude-audit/engine-a265056/tests/unit/test_claude_audit_drift_guard.py.
"""

import pytest
from sqlalchemy import create_engine

from tests.conftest import _is_forbidden_test_db, assert_safe_destructive_target


def test_throwaway_drift_db_without_the_test_marker_is_refused():
    url = "postgresql+psycopg2://owner@127.0.0.1:5432/drift_gate_bcab773531f3"
    assert _is_forbidden_test_db(url) is True
    engine = create_engine(url)
    try:
        with pytest.raises(RuntimeError, match="not a dedicated test database"):
            assert_safe_destructive_target(engine)
    finally:
        engine.dispose()


def test_the_same_database_with_the_test_marker_is_accepted():
    assert _is_forbidden_test_db("postgresql+psycopg2://owner@127.0.0.1:5432/drift_gate_test_bcab773531f3") is False
