"""The registry pool is ranked for the case, not by the alphabet.

Staging 2026-09-29, job 3b9c1d8c (ischaemic stroke with knee osteoarthritis,
atrial fibrillation, CKD): every registry row has quality_score 100 and no
difficulty_rank, so the id tiebreak alone chose the pool. 327 rows matched
"ischemic stroke" and the 40-row pool held their alphabetical head
(ACTION_OBS, ADL_*, AQUA_*, CP_HIPPO, FACIAL_PALSY, MS_FES_WALK, NEURO_A*/B*);
knee osteoarthritis matched 0 rows because Call 1 named neuro/renal
specialties, not msk. Now: a condition found nowhere in the named specialties
is looked up registry-wide (a few rows, for coverage), rows whose PRIMARY
listed indication is the condition come first, and a large match is spread
across body regions in the order Call 1 named them.
"""

from __future__ import annotations

import os

import pytest

from app.db.database import SessionLocal
from app.features.plan_generation.infrastructure.exercise_repo import (
    _COMORBIDITY_FALLBACK_ROWS,
    SqlExerciseRepo,
    _spread_by_region,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="repo integration tests require Postgres; set DATABASE_URL",
    ),
]


def _row(eid, specialty, region, conditions):
    from app.models.exercise_library import ExerciseLibrary

    return ExerciseLibrary(exercise_id=eid, canonical_name=eid.replace("_", " ").title(), specialty=specialty,
                           is_active=True, approval_status="approved", body_region=region, applicable_conditions=conditions,
                           video_status="placeholder", quality_score=100, difficulty_rank=None)


@pytest.fixture(autouse=True)
def _seed():
    db = SessionLocal()
    try:
        rows = [_row(f"A_STROKE_MOTOR_{i}", "neuro", "MOTOR", ["stroke_ischemic", "parkinson"]) for i in range(6)]
        rows += [_row("Z_STROKE_GAIT_1", "neuro", "GAIT", ["stroke_ischemic"]),
                 _row("Z_STROKE_BAL_1", "neuro", "BAL", ["stroke_ischemic"]),
                 _row("ACL_KNEE_BIKE_1", "msk", "KNEE", ["acl_reconstruction", "total_knee_arthroplasty", "knee_osteoarthritis"]),
                 _row("OA_KNEE_WALK_1", "msk", "GENERAL", ["knee_osteoarthritis", "hip_osteoarthritis"])]
        rows += [_row(f"OA_EXTRA_{i}", "msk", "GENERAL", ["hip_osteoarthritis", "knee_osteoarthritis"]) for i in range(6)]
        db.add_all(rows)
        db.commit()
    finally:
        db.close()
    yield


async def _pool(**kw):
    db = SessionLocal()
    try:
        return [e.exercise_id for e in await SqlExerciseRepo(db).pool_for(**kw)]
    finally:
        db.close()


@pytest.mark.asyncio
async def test_a_large_match_is_spread_across_the_regions_the_case_named():
    pool = await _pool(specialties=["neuro"], condition_keywords=["ischemic stroke"], body_regions=["GAIT", "BALANCE", "MOTOR"], limit=4)
    assert "Z_STROKE_GAIT_1" in pool and "Z_STROKE_BAL_1" in pool, pool


@pytest.mark.asyncio
async def test_a_comorbidity_outside_the_named_specialties_is_still_reached_and_bounded():
    pool = await _pool(specialties=["neuro"], condition_keywords=["ischemic stroke", "knee osteoarthritis"], limit=40)
    knee = [e for e in pool if e.startswith(("OA_", "ACL_"))]
    assert knee, "knee osteoarthritis must reach the registry even though msk was not named"
    assert len(knee) <= _COMORBIDITY_FALLBACK_ROWS


@pytest.mark.asyncio
async def test_the_row_whose_primary_indication_is_the_condition_comes_first():
    pool = await _pool(specialties=["neuro"], condition_keywords=["ischemic stroke", "knee osteoarthritis"], limit=40)
    knee = [e for e in pool if e.startswith(("OA_", "ACL_"))]
    assert knee[0] == "OA_KNEE_WALK_1", knee


@pytest.mark.asyncio
async def test_a_named_specialty_that_covers_the_condition_is_still_exclusive():
    pool = await _pool(specialties=["msk"], condition_keywords=["knee osteoarthritis"], limit=40)
    assert pool and all(e.startswith(("OA_", "ACL_")) for e in pool)


def test_spreading_keeps_the_lead_and_every_row():
    bucket = ["a1", "a2", "a3", "g1", "b1"]
    region = {"a1": "MOTOR", "a2": "MOTOR", "a3": "MOTOR", "g1": "GAIT", "b1": "BAL"}
    spread = _spread_by_region(bucket, region, ["GAIT", "BALANCE"])
    assert spread[0] == "a1" and sorted(spread) == sorted(bucket)
    assert spread[:3] == ["a1", "g1", "b1"]
