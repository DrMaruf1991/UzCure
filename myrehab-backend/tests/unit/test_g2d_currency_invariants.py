"""Graph 10 — currency is a database invariant, and the process proves it.

Production once ran with the single-current-plan index INVALID: a concurrent
build failed on a duplicate, the retry matched the name with IF NOT EXISTS,
and the migration was marked done. An index that exists is not an index that
enforces. These tests pin both halves of the fix: the migration asserts
validity (a failed build fails the deploy), and the probed health check
reports enforcement on every request.
"""
from __future__ import annotations

from pathlib import Path

from app.db.critical_invariants import CRITICAL_INDEXES, check, evaluate

REPO = Path(__file__).resolve().parents[2]
MIGRATION = REPO / "alembic/versions/v1100_assert_current_plan_index_valid.py"


def test_the_migration_asserts_validity_rather_than_assuming_it():
    src = MIGRATION.read_text(encoding="utf-8")
    assert "indisvalid" in src and "RAISE EXCEPTION" in src
    assert "down_revision = \"v1099_plan_generation_calls\"" in src
    assert "DROP INDEX CONCURRENTLY IF EXISTS" in src, "an invalid build is dropped, a valid one is not"
    assert "cleanup_duplicate_current_plans" in src, "the message names the remedy"


def test_an_invalid_index_is_reported_as_not_enforcing():
    block = evaluate([
        {"name": "uq_rehab_plans_one_current_per_patient_clinic", "valid": False, "ready": True, "uniq": True},
        {"name": "uq_generation_episode_sequence", "valid": True, "ready": True, "uniq": True},
    ])
    assert block["all_enforcing"] is False
    by_name = {i["name"]: i for i in block["indexes"]}
    assert by_name["uq_rehab_plans_one_current_per_patient_clinic"]["enforcing"] is False
    assert by_name["uq_generation_episode_sequence"]["enforcing"] is True


def test_a_missing_index_is_reported_as_not_enforcing():
    block = evaluate([])
    assert block["all_enforcing"] is False
    assert all(i["present"] is False and i["enforcing"] is False for i in block["indexes"])


def test_all_valid_indexes_report_enforcing():
    rows = [{"name": i.name, "valid": True, "ready": True, "uniq": True} for i in CRITICAL_INDEXES]
    assert evaluate(rows)["all_enforcing"] is True


def test_a_non_postgres_connection_reports_not_applicable_never_a_false_pass():
    class _Dialect:
        name = "sqlite"

    class _Conn:
        dialect = _Dialect()

    block = check(_Conn())
    assert block["all_enforcing"] is None and block["dialect"] == "sqlite"


def test_health_attests_the_invariants():
    src = (REPO / "app/main.py").read_text(encoding="utf-8")
    assert "db_invariants" in src and "critical_invariants import check" in src
