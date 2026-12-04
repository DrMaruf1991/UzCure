"""v984 migration — verify rehab_plans canonical values + CHECK constraints.

Skipped on SQLite (the test default conftest engine) — v984's CHECK constraint
and the data backfill apply to real Postgres only. Run with
`DATABASE_URL=postgresql://... pytest -m integration` to exercise.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.db.database import engine


pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="v984 backfill + CHECK constraint apply only to Postgres",
)


CANONICAL_STATUSES = {
    "draft", "validated", "approved", "delivered", "active", "paused",
    "completed", "expired", "rejected", "blocked",
}
CANONICAL_VERDICTS = {"OK", "RESTRICT", "HARD_RESTRICT"}


@pytest.mark.integration
def test_no_legacy_statuses_remain():
    """After v984 backfill, only canonical PlanStatus values may appear."""
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT DISTINCT status FROM rehab_plans WHERE status IS NOT NULL")
        ).fetchall()
    statuses = {r[0] for r in rows}
    assert statuses.issubset(CANONICAL_STATUSES), (
        f"Non-canonical statuses still present: {statuses - CANONICAL_STATUSES}"
    )


@pytest.mark.integration
def test_no_legacy_safety_verdicts_remain():
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT DISTINCT safety_verdict FROM rehab_plans WHERE safety_verdict IS NOT NULL")
        ).fetchall()
    verdicts = {r[0] for r in rows}
    assert verdicts.issubset(CANONICAL_VERDICTS), (
        f"Non-canonical safety verdicts: {verdicts - CANONICAL_VERDICTS}"
    )


@pytest.mark.integration
def test_status_check_constraint_blocks_invalid_insert():
    """CHECK constraint must reject any future write with a legacy synonym."""
    from sqlalchemy.exc import IntegrityError

    with engine.connect() as conn:
        # Quick existence check first — if the constraint isn't present, the
        # write below would succeed and corrupt DB; assert the constraint is
        # registered.
        constraint = conn.execute(text("""
            SELECT 1 FROM information_schema.table_constraints
             WHERE table_name = 'rehab_plans'
               AND constraint_name = 'ck_rehab_plans_status_canonical'
        """)).first()
        assert constraint is not None, "v984 CHECK constraint missing"

        with pytest.raises(IntegrityError):
            conn.execute(text("""
                INSERT INTO rehab_plans
                  (clinic_id, diagnosis, status, output_language)
                VALUES (1, 'test', 'draft_auto', 'en')
            """))
            conn.commit()
