"""Exercise registry hit/miss test (Step 121).

Confirms the keyword-targeted pool builder finds condition-specific rows
when the keyword is in the case text. Without this targeting (the previous
bug), a TKR case would receive 50 generic MSK exercises and the LLM would
invent every TKR-specific one.
"""

from __future__ import annotations

import os

import pytest

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.exercise_repo import (
    SqlExerciseRepo,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="pool targeting test requires Postgres + seeded registry",
    ),
]


@pytest.fixture(autouse=True)
def _seeded_registry():
    """These pool-targeting assertions require a populated ``exercise_library``.
    The per-test truncate (conftest ``_pg_truncate_between_tests``) empties it,
    and nothing else in the test path seeds it — so without this the pool came
    back empty and the goldens failed on any Postgres DB that wasn't externally
    pre-seeded. Seed it from the real registries before each test so the goldens
    are self-sufficient and deterministic. ``seed_exercises`` is idempotent and
    fast (~2s for all 1,473 rows)."""
    from app.services.db_seeder import seed_exercises

    db = SessionLocal()
    try:
        seed_exercises(db)
        db.commit()
    finally:
        db.close()
    yield


@pytest.fixture
def repo():
    db = SessionLocal()
    try:
        yield SqlExerciseRepo(db)
    finally:
        db.close()


@pytest.mark.asyncio
async def test_tkr_case_pool_includes_knee_exercises(repo):
    pool = await repo.pool_for(
        specialties=["msk"],
        condition_keywords=["tkr", "knee", "post-op"],
        limit=50,
    )
    assert len(pool) > 0
    knee_count = sum(
        1 for ex in pool
        if "KNEE" in ex.exercise_id
        or "TKA" in ex.exercise_id
        or "ACL" in ex.exercise_id
        or "MENISC" in ex.exercise_id
    )
    # Smart pool MUST surface knee-specific rows for a TKR case.
    assert knee_count >= 30, (
        f"TKR pool returned only {knee_count} knee-specific exercises out of "
        f"{len(pool)}; the case-keyword filter regressed."
    )


@pytest.mark.asyncio
async def test_stroke_case_pool_includes_neuro_exercises(repo):
    pool = await repo.pool_for(
        specialties=["neuro"],
        condition_keywords=["stroke", "hemiparesis"],
        limit=50,
    )
    assert len(pool) > 0
    neuro_count = sum(1 for ex in pool if ex.specialty == "neuro")
    assert neuro_count == len(pool), "stroke pool should be neuro-only"


@pytest.mark.asyncio
async def test_unknown_keywords_do_not_force_match_specialty_top_n(repo):
    pool = await repo.pool_for(
        specialties=["msk"],
        condition_keywords=["zzz_no_match_xyz"],
        limit=20,
    )
    assert pool == []


@pytest.mark.asyncio
async def test_get_returns_known_id(repo):
    """Round-trip: fetch a TKA-specific exercise by id."""
    fetched = await repo.get(exercise_id="TKA_ANKLE_PUMP_001")
    if fetched is None:
        pytest.skip("TKA_ANKLE_PUMP_001 not seeded in this DB")
    assert fetched.exercise_id == "TKA_ANKLE_PUMP_001"
