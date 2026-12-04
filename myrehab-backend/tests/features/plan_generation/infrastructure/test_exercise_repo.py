"""SqlExerciseRepo integration tests (Steps 66 + 67).

Hits the real DB (per project rule: no DB mocks for repo tests). Uses the
seeded `exercise_library` rows (1 498 rows across 16 specialties).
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
        reason="repo integration tests require Postgres; set DATABASE_URL",
    ),
]


@pytest.fixture(autouse=True)
def _seed_exercise_library():
    """Seed a small, deterministic exercise set these repo tests query.

    The Postgres harness builds schema only (no data) and TRUNCATEs every table
    between tests, so the registry must be (re)seeded per test. We insert a
    minimal, intentional set rather than the full 1 498-row registry: a couple of
    MSK rows and one neuro row, all with non-'verified' video_status and no
    video_url — exactly what the pool/video assertions below require (MSK pool
    non-empty + every MSK row has_verified_video=False; at least one neuro row).
    """
    from app.models.exercise_library import ExerciseLibrary

    db = SessionLocal()
    try:
        db.add_all(
            [
                ExerciseLibrary(
                    exercise_id="TST_MSK_KNEE_1",
                    canonical_name="Knee extension",
                    specialty="msk",
                    is_active=True,
                    body_region="knee",
                    applicable_conditions=["knee"],
                    video_status="placeholder",
                    video_url=None,
                    quality_score=8,
                    difficulty_rank=1,
                ),
                ExerciseLibrary(
                    exercise_id="TST_MSK_HIP_1",
                    canonical_name="Hip bridge",
                    specialty="msk",
                    is_active=True,
                    body_region="hip",
                    applicable_conditions=["hip"],
                    video_status="placeholder",
                    video_url=None,
                    quality_score=7,
                    difficulty_rank=2,
                ),
                ExerciseLibrary(
                    exercise_id="TST_NEURO_1",
                    canonical_name="Balance training",
                    specialty="neuro",
                    is_active=True,
                    body_region="balance",
                    applicable_conditions=["stroke"],
                    video_status="placeholder",
                    video_url=None,
                    quality_score=7,
                    difficulty_rank=1,
                ),
            ]
        )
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


# ──────────────────────────────────────────────────────────────────────────
# Step 66 — Pool query
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pool_for_msk_returns_msk_only(repo):
    pool = await repo.pool_for(specialties=["msk"], condition_keywords=["knee"], limit=20)
    assert pool, "msk pool should not be empty"
    assert all(ex.specialty == "msk" for ex in pool)


@pytest.mark.asyncio
async def test_pool_respects_limit(repo):
    pool = await repo.pool_for(
        specialties=["msk", "neuro"], condition_keywords=["stroke"], limit=10
    )
    assert len(pool) <= 10


@pytest.mark.asyncio
async def test_condition_lookup_batches_index_then_loads_covered_rows(repo):
    """Four full recorded cases spent 12-16 SQL round trips on one pool."""
    import sqlalchemy as sa

    statements = []
    engine = repo._db.get_bind()
    def capture(conn, cursor, statement, parameters, context, executemany):
        if "exercise_library" in statement:
            statements.append(statement)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        pool = await repo.pool_for(specialties=[], condition_keywords=["stroke", "knee", "bridge"], limit=3)
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert [ex.exercise_id for ex in pool] == ["TST_NEURO_1", "TST_MSK_KNEE_1", "TST_MSK_HIP_1"]
    assert len(statements) == 3  # owned-condition vocabulary + bounded index + selected rows
    assert "applicable_conditions" in statements[0] and "is_active" in statements[0]


@pytest.mark.asyncio
async def test_a_late_registry_term_is_not_lost_at_a_query_batch_boundary(repo):
    # No clinical token cap: an instruction late in a long history still counts.
    pool = await repo.pool_for(
        specialties=[], condition_keywords=[f"unmatched token {i}" for i in range(96)] + ["stroke"], limit=3,
    )
    assert [ex.exercise_id for ex in pool] == ["TST_NEURO_1"]


@pytest.mark.asyncio
async def test_equal_registry_ranks_have_a_stable_final_order(repo):
    from app.models.exercise_library import ExerciseLibrary

    # Changing the SQL query shape changed 9/50 equal-rank candidates in P1.
    # An immutable registry id settles ties without adding a clinical rule.
    with SessionLocal() as db:
        for suffix in ('Z', 'A'):
            db.add(ExerciseLibrary(
                exercise_id=f'TST_TIE_{suffix}', canonical_name=f'Tie fixture {suffix}',
                specialty='msk', applicable_conditions=['unique_tie_probe'], is_active=True,
                quality_score=99, difficulty_rank=1, video_status='placeholder',
            ))
        db.commit()
    pool = await repo.pool_for(specialties=[], condition_keywords=['unique_tie_probe'], limit=1)
    assert [ex.exercise_id for ex in pool] == ['TST_TIE_A']


@pytest.mark.asyncio
async def test_pool_empty_specialties_returns_some(repo):
    """No specialty filter → falls back to query bound only by `is_active`."""
    pool = await repo.pool_for(specialties=[], condition_keywords=[], limit=5)
    assert len(pool) <= 5


@pytest.mark.asyncio
async def test_pool_unknown_specialty_returns_empty(repo):
    pool = await repo.pool_for(
        specialties=["nonexistent_specialty"],
        condition_keywords=[],
        limit=10,
    )
    assert pool == []


# ──────────────────────────────────────────────────────────────────────────
# Step 67 — Video status flag
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_has_verified_video_only_when_status_verified(repo):
    """In dev DB, every exercise has video_status='placeholder' so
    has_verified_video must be False everywhere."""
    pool = await repo.pool_for(specialties=["msk"], condition_keywords=[], limit=20)
    for ex in pool:
        # placeholder status → has_verified_video must be False
        assert ex.has_verified_video is False
        # video_url stripped when not verified
        assert ex.video_url is None


@pytest.mark.asyncio
async def test_verified_video_surfaces_url_and_flag(repo):
    """Recorded content review of this exact asset/exercise authorizes binding."""
    import hashlib

    from app.core.registry_media_authority import exercise_content_fingerprint
    from app.db.database import SessionLocal
    from app.models.exercise_library import ExerciseLibrary

    db = SessionLocal()
    try:
        row = ExerciseLibrary(
            exercise_id="TST_MSK_VERIFIED_1",
            canonical_name="Verified drill",
            specialty="msk",
            is_active=True,
            body_region="knee",
            applicable_conditions=["knee"],
            video_status="verified",
            video_url="https://videos.myrehab.uz/msk/verified_1.mp4",
            quality_score=9,
            difficulty_rank=1,
        )
        db.add(row)
        db.flush()
        db.refresh(row)
        # Synthetic test authority only; no catalogue label fabricates review.
        row.video_content_sha256 = hashlib.sha256(b"synthetic reviewed video fixture").hexdigest()
        row.video_content_review = {
            "status": "approved",
            "reviewed_by": "synthetic-fixture-reviewer",
            "reviewed_at": "2026-10-01T00:00:00Z",
            "video_url": row.video_url,
            "content_sha256": row.video_content_sha256,
            "exercise_fingerprint": exercise_content_fingerprint(row),
        }
        db.commit()
    finally:
        db.close()

    ex = await repo.get(exercise_id="TST_MSK_VERIFIED_1")
    assert ex is not None
    assert ex.has_verified_video is True
    assert ex.video_url == "https://videos.myrehab.uz/msk/verified_1.mp4"


@pytest.mark.asyncio
async def test_verified_status_without_content_review_remains_preview_only(repo):
    from app.models.exercise_library import ExerciseLibrary

    url = "https://videos.myrehab.uz/msk/unreviewed_fixture.mp4"
    with SessionLocal() as db:
        row = db.query(ExerciseLibrary).filter_by(exercise_id="TST_NEURO_1").one()
        row.video_status = "verified"
        row.video_url = url
        db.commit()

    ex = await repo.get(exercise_id="TST_NEURO_1")
    assert ex is not None
    assert ex.has_verified_video is False
    assert ex.video_url is None
    assert ex.video_content_review is None
    assert ex.video_review_candidate_url == url


@pytest.mark.asyncio
async def test_get_known_exercise_id(repo):
    fetched = await repo.get(exercise_id="TST_NEURO_1")
    assert fetched is not None
    assert fetched.exercise_id == "TST_NEURO_1"


@pytest.mark.asyncio
async def test_get_unknown_exercise_id_returns_none(repo):
    fetched = await repo.get(exercise_id="DOES_NOT_EXIST_999")
    assert fetched is None


@pytest.mark.asyncio
async def test_pool_preserves_clinical_applicability_envelope(repo):
    """Candidate retrieval must not discard the facts suitability needs."""
    from app.db.database import SessionLocal
    from app.models.exercise_library import ExerciseLibrary

    db = SessionLocal()
    try:
        db.add(
            ExerciseLibrary(
                exercise_id="TST_TKA_ENVELOPE_1",
                canonical_name="Short Arc Quadriceps",
                specialty="msk",
                is_active=True,
                body_region="KNEE",
                category="strength",
                allowed_phases=["subacute"],
                applicable_conditions=["total_knee_arthroplasty"],
                contraindications=["unstable_implant"],
                precautions=["monitor_wound"],
                evidence_source="ESSKA 2016",
                evidence_level="B",
                evidence_pmids=["27113423"],
                default_sets="2-3",
                default_reps="10-15",
                default_hold="5 seconds",
                default_frequency="3 times daily",
                progression_criteria="stable pain and swelling",
                supervision_level="initial supervision",
                dosage_ranges={"sets_min": 1, "sets_max": 3},
                video_status="placeholder",
            )
        )
        db.commit()
    finally:
        db.close()

    pool = await repo.pool_for(
        specialties=["msk"], condition_keywords=["total_knee_arthroplasty"], limit=50
    )
    candidate = next(ex for ex in pool if ex.exercise_id == "TST_TKA_ENVELOPE_1")
    assert candidate.applicable_conditions == ["total_knee_arthroplasty"]
    assert candidate.allowed_phases == ["subacute"]
    assert candidate.evidence_source == "ESSKA 2016"
    assert candidate.evidence_level == "B"
    assert candidate.evidence_pmids == ["27113423"]
    assert candidate.default_frequency == "3 times daily"
    assert candidate.progression_criteria == "stable pain and swelling"


# ──────────────────────────────────────────────────────────────────────────
# Batched AI-suggested audit writes (latency root fix)
# ──────────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_log_ai_suggested_many_persists_all_rows_in_one_batch(repo):
    from app.features.plan_generation.application.ports import AiSuggestedExerciseLog
    from app.models.plan_generation_job import AiSuggestedExercise

    logs = [
        AiSuggestedExerciseLog(
            name=f"Invented Move {i}",
            condition="knee meniscus repair",
            doctor_id=1,
            clinic_id=1,
            plan_job_id="JOB_BATCH_1",
        )
        for i in range(12)
    ]
    await repo.log_ai_suggested_many(logs=logs)

    db = SessionLocal()
    try:
        rows = (
            db.query(AiSuggestedExercise)
            .filter(AiSuggestedExercise.plan_job_id == "JOB_BATCH_1")
            .all()
        )
    finally:
        db.close()
    assert len(rows) == 12
    assert {r.status for r in rows} == {"pending_review"}


@pytest.mark.asyncio
async def test_log_ai_suggested_single_is_compat_wrapper_over_batch(repo):
    from app.models.plan_generation_job import AiSuggestedExercise

    await repo.log_ai_suggested(
        name="Solo Move",
        condition="stroke",
        doctor_id=1,
        clinic_id=1,
        plan_job_id="JOB_SOLO_1",
    )
    db = SessionLocal()
    try:
        rows = (
            db.query(AiSuggestedExercise)
            .filter(AiSuggestedExercise.plan_job_id == "JOB_SOLO_1")
            .all()
        )
    finally:
        db.close()
    assert len(rows) == 1
    assert rows[0].name == "Solo Move"


@pytest.mark.asyncio
async def test_log_ai_suggested_many_empty_is_noop(repo):
    await repo.log_ai_suggested_many(logs=[])  # must not raise
