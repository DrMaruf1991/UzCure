"""A case the registry does not cover must be reported as a miss.

`pool_for` fills in three tiers: body_region, then name/applicable_conditions,
then "generic specialty fill — last resort", which with `specialties=[]` orders
the WHOLE registry by video_status and quality_score. So a case that matches
nothing anatomically and nothing by condition still receives a full pool of the
registry's highest-scoring rows.

That matters beyond wasted prompt tokens. The use case decides whether external
evidence is REQUIRED with `exercise_required = not pool`. Tier 3 guarantees the
pool is never empty while any active exercise exists, so that proxy is always
False and the registry-miss path — the one that forces evidence retrieval and
fails closed when it is unreachable — is unreachable code.

The product rule is that the registry is a source of *candidates*, never a
source of *coverage*: if it holds nothing appropriate, the system must say so
and ground the plan in retrieved evidence instead of handing the model
knee-extension rows for a laryngectomy.
"""

from __future__ import annotations

import asyncio

import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.models.exercise_library import ExerciseLibrary
from tests.fixture_schema import create_tables, drop_tables

# Nothing here is laryngeal, vocal, pharyngeal or cervical. That is the point.
SEED = [
    ("EX_KNEE_1", "Seated knee extension", "LOWER_EXTREMITY", ["knee_oa", "post_tkr"]),
    ("EX_KNEE_2", "Straight leg raise", "LOWER_EXTREMITY", ["post_tkr"]),
    ("EX_KNEE_3", "Mini squat", "LOWER_EXTREMITY", ["knee_oa"]),
    ("EX_SHLD_1", "Pendulum swing", "UPPER_EXTREMITY", ["rotator_cuff_repair"]),
    ("EX_SHLD_2", "Scapular retraction", "UPPER_EXTREMITY", ["rotator_cuff_repair"]),
    ("EX_TRNK_1", "Pelvic tilt", "TRUNK", ["low_back_pain"]),
]


# F-07: one PostgreSQL variable, TEST_DATABASE_URL (the gate exports only that). This module drops
# and creates exercise_library, so it runs in the conftest's per-module scratch database on that
# server (pg_scratch_database), never in the shared migrated test database.


@pytest.fixture()
def repo(pg_scratch_database):
    engine = create_engine(pg_scratch_database, future=True)
    drop_tables(engine, ExerciseLibrary)
    create_tables(engine, ExerciseLibrary)
    session = sessionmaker(bind=engine, future=True)()
    for i, (ex_id, name, region, conditions) in enumerate(SEED):
        session.add(
            ExerciseLibrary(
                exercise_id=ex_id,
                canonical_name=name,
                specialty="msk",
                body_region=region,
                applicable_conditions=conditions,
                category="strength",
                is_active=True, approval_status="approved",
                video_status="verified",
                quality_score=100 - i,
            )
        )
    session.commit()
    yield SqlExerciseRepo(session)
    session.close()


def _pool(repo, keywords, limit=50):
    return asyncio.run(repo.pool_for(specialties=[], condition_keywords=keywords, limit=limit))


LARYNGECTOMY = [
    "total laryngectomy",
    "tracheoesophageal puncture",
    "voice prosthesis",
    "stoma",
    "oesophageal insufflation",
]


def test_a_matching_case_gets_matching_candidates(repo) -> None:
    """The tiers that key on the case must work — this is the control."""
    pool = _pool(repo, ["post_tkr", "knee"])
    assert pool, "a knee case must find the knee rows"
    assert any("knee" in e.canonical_name.lower() or "leg" in e.canonical_name.lower() for e in pool)


def test_an_uncovered_case_is_not_handed_unrelated_exercises(repo) -> None:
    """A laryngectomy case must not receive knee and shoulder rows.

    This is the behaviour the product rule forbids: the registry covers none of
    this case, and tier 3 answers with its highest-scoring rows anyway.
    """
    pool = _pool(repo, LARYNGECTOMY)
    names = [e.canonical_name for e in pool]
    assert pool == [], f"registry has nothing for this case, yet returned: {names}"


def test_the_miss_is_visible_to_the_caller(repo) -> None:
    """`exercise_required = not pool` is how the caller forces evidence retrieval.

    If an uncovered case still yields a pool, that expression is always False and
    the fail-closed path never runs.
    """
    assert not _pool(repo, LARYNGECTOMY), "an uncovered case must read as a registry miss"


def test_a_partial_match_is_not_topped_up_with_unrelated_rows(repo) -> None:
    """Knee rows are the honest answer for a knee case; six is a padded one.

    Keyworded the way _keywords_from_case actually produces them — whitespace
    tokens from the case, not registry condition codes. An earlier draft passed
    ["post_tkr"] alone and failed; executing _expand_condition_keywords showed
    it expands to nothing, so the assertion was wrong about the system rather
    than the system being wrong.
    """
    pool = _pool(repo, ["knee", "arthroplasty"])
    assert pool, "a knee case must reach the knee rows"
    assert len(pool) < len(SEED), (
        f"pool was padded to {len(pool)} of {len(SEED)} seeded rows; "
        "rows that matched nothing about the case were added as filler"
    )
    for e in pool:
        assert e.body_region != "TRUNK", f"{e.canonical_name} matches nothing in this case"


def test_an_empty_registry_is_a_miss_not_an_error(repo, pg_scratch_database) -> None:
    """No rows at all must behave the same as no matching rows."""
    engine = create_engine(pg_scratch_database, future=True)
    drop_tables(engine, ExerciseLibrary)
    create_tables(engine, ExerciseLibrary)
    empty = sessionmaker(bind=engine, future=True)()
    try:
        assert _pool(SqlExerciseRepo(empty), ["post_tkr"]) == []
    finally:
        empty.close()
