"""RC-031 (owner decision 2026-10-08): a registry name that one specialty lists
twice with different safety levels is withheld from generation and disclosed;
a write that would create such a conflict is refused; a same-name row of
another specialty stays offerable and is disclosed.

Reproduced LIVE first (2026-10-09, preview and staging, read-only probe
D:/claude-uzcure/integrity/rc031_probe.py on engine e6fb709): the deployed
`registry_by_need` offered SPINE_DEAD_BUG_001 (msk, low) and
SPINE_LBP_DEAD_BUG_001 (msk, very_low) together for the need "Dead Bug
Exercise", with no disclosure, and `pool_for` silently kept one of them.

Identity is `exercise_id`. The name is never the handle; a name group only
decides whether its rows are well posed enough to be offered at all.

Postgres only (the registry has ARRAY columns): TEST_DATABASE_URL, in this module's scratch database.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.models.exercise_library import ExerciseLibrary
from tests.fixture_schema import create_tables, drop_tables

# F-07: one PostgreSQL variable, TEST_DATABASE_URL (the gate exports only that). This module drops
# and creates exercise_library, so it runs in the conftest's per-module scratch database on that
# server (pg_scratch_database), never in the shared migrated test database.

_TEXT = {"en": "Lie on your back.", "ru": "Лягте на спину.", "uz-Latn": "Chalqancha yoting.", "uz-Cyrl": "Чалқанча ётинг."}


def _row(exercise_id: str, name: str, specialty: str, safety: str | None, **extra) -> ExerciseLibrary:
    values = dict(
        exercise_id=exercise_id,
        canonical_name=name,
        display_name={"en": name, "ru": f"ru {name}", "uz-Latn": f"uz {name}", "uz-Cyrl": f"cy {name}"},
        instructions=dict(_TEXT),
        specialty=specialty,
        safety_level=safety,
        body_region="TRUNK",
        applicable_conditions=["low_back_pain"],
        is_active=True,
        approval_status="approved",
        video_status="placeholder",
        quality_score=100,
    )
    values.update(extra)
    return ExerciseLibrary(**values)


# The two msk rows are the live pair awaiting clinician review (same ids,
# same levels as the reviewed registry source), so seeding them is not a new
# conflict. NEURO_DEAD_BUG_X is a fictitious other-population variant.
SEED = [
    ("SPINE_DEAD_BUG_001", "Dead Bug Exercise", "msk", "low"),
    ("SPINE_LBP_DEAD_BUG_001", "Dead Bug Exercise", "msk", "very_low"),
    ("NEURO_DEAD_BUG_X", "Dead Bug Exercise", "neuro", "moderate"),
    ("MSK_PELVIC_TILT_X", "Pelvic Tilt", "msk", "low"),
]
CONFLICTED = {"SPINE_DEAD_BUG_001", "SPINE_LBP_DEAD_BUG_001"}


@pytest.fixture()
def session(pg_scratch_database):
    engine = create_engine(pg_scratch_database, future=True)
    drop_tables(engine, ExerciseLibrary)
    create_tables(engine, ExerciseLibrary)
    db = sessionmaker(bind=engine, future=True)()
    db.add_all([_row(*seed) for seed in SEED])
    db.commit()
    yield db
    db.rollback()
    db.close()
    drop_tables(engine, ExerciseLibrary)
    engine.dispose()


def _need(repo: SqlExerciseRepo, query: str) -> dict:
    return asyncio.run(repo.registry_by_need(
        needs=[{"need_id": "n1", "query": query}], plan_language="en", top_k=5,
    ))


def test_a_same_specialty_safety_conflict_is_never_offered_by_need_retrieval(session, monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.embedding_provider.build_embedding_provider",
        lambda: (_ for _ in ()).throw(RuntimeError("no provider in this test")),
    )
    found = _need(SqlExerciseRepo(session), "Dead Bug Exercise")
    offered = {c["exercise_id"] for need in found["needs"] for c in need["candidates"]}
    assert not offered & CONFLICTED, offered
    assert "NEURO_DEAD_BUG_X" in offered
    assert not {row.exercise_id for row in found["exercises"]} & CONFLICTED


def test_the_withheld_group_and_the_other_population_variant_are_disclosed(session, monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.embedding_provider.build_embedding_provider",
        lambda: (_ for _ in ()).throw(RuntimeError("no provider in this test")),
    )
    audit = _need(SqlExerciseRepo(session), "Dead Bug Exercise")["audit"]
    identity = audit["registry_identity"]
    withheld = identity["withheld_conflict_groups"]
    assert [sorted(m["exercise_id"] for m in g["members"]) for g in withheld] == [sorted(CONFLICTED)]
    assert withheld[0]["specialty"] == "msk"
    assert {m["safety_level"] for m in withheld[0]["members"]} == {"low", "very_low"}
    assert identity["needs_naming_withheld_group"] == [{"need_index": 0, "exercise_ids": sorted(CONFLICTED)}]
    assert identity["canonical_names"]["NEURO_DEAD_BUG_X"] == "Dead Bug Exercise"
    variants = identity["offered_with_other_population_variants"]
    assert variants == [{
        "exercise_id": "NEURO_DEAD_BUG_X", "specialty": "neuro", "safety_level": "moderate",
        "variants": [
            {"exercise_id": "SPINE_DEAD_BUG_001", "specialty": "msk", "safety_level": "low", "withheld": True},
            {"exercise_id": "SPINE_LBP_DEAD_BUG_001", "specialty": "msk", "safety_level": "very_low", "withheld": True},
        ],
    }]


def test_every_other_generation_read_withholds_the_same_rows(session):
    repo = SqlExerciseRepo(session)
    pool = asyncio.run(repo.pool_for(
        specialties=["msk"], condition_keywords=["low_back_pain"], functional_targets=["Dead Bug Exercise"], limit=10,
    ))
    assert not {row.exercise_id for row in pool} & CONFLICTED
    assert "MSK_PELVIC_TILT_X" in {row.exercise_id for row in pool}
    assert not set(asyncio.run(repo.rows_for(sorted(CONFLICTED)))) & CONFLICTED
    assert all(asyncio.run(repo.get(exercise_id=i)) is None for i in CONFLICTED)


def _refused(db, action) -> str:
    action(db)
    with pytest.raises(Exception) as caught:
        db.commit()
    db.rollback()
    return str(caught.value)


def test_a_write_that_creates_a_new_conflict_is_refused(session):
    session.add(_row("MSK_PELVIC_TILT_Y", "Pelvic tilt", "msk", "high"))
    assert "REGISTRY_IDENTITY_CONFLICT" in _refused(session, lambda db: None)
    assert session.query(ExerciseLibrary).filter_by(exercise_id="MSK_PELVIC_TILT_Y").first() is None

    tilt = session.query(ExerciseLibrary).filter_by(exercise_id="MSK_PELVIC_TILT_X").one()
    session.add(_row("MSK_PELVIC_TILT_Y", "Pelvic Tilt", "msk", "low"))
    session.commit()  # same name, same level: no conflict
    second = session.query(ExerciseLibrary).filter_by(exercise_id="MSK_PELVIC_TILT_Y").one()
    message = _refused(session, lambda db: setattr(second, "safety_level", "moderate"))
    assert "REGISTRY_IDENTITY_CONFLICT" in message and "MSK_PELVIC_TILT_Y" in message
    assert tilt.exercise_id == "MSK_PELVIC_TILT_X"


def test_a_new_member_cannot_join_a_group_awaiting_clinician_review(session):
    session.add(_row("SPINE_DEAD_BUG_NEW", "Dead bug exercise", "msk", "moderate"))
    assert "REGISTRY_IDENTITY_CONFLICT" in _refused(session, lambda db: None)


def test_resolving_or_retiring_a_conflicted_row_is_allowed(session):
    rows = {r.exercise_id: r for r in session.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(CONFLICTED))}
    # An edit inside the pinned group that adds no member is not a new conflict.
    rows["SPINE_DEAD_BUG_001"].change_reason = "clinician review pending"
    session.commit()
    # Aligning the levels resolves the conflict, and the rows are offered again.
    rows["SPINE_LBP_DEAD_BUG_001"].safety_level = "low"
    session.commit()
    repo = SqlExerciseRepo(session)
    assert set(asyncio.run(repo.rows_for(sorted(CONFLICTED)))) == CONFLICTED
    # Retiring a row never needs permission from the guard.
    rows["SPINE_LBP_DEAD_BUG_001"].is_active = False
    session.commit()


def test_an_unknown_safety_level_conflicts_with_a_known_one(session):
    """UNKNOWN never becomes SAFE: a row with no recorded level is not 'the same'."""
    session.add(_row("MSK_BIRD_DOG_X", "Bird Dog", "msk", "low"))
    session.commit()
    session.add(_row("MSK_BIRD_DOG_Y", "Bird Dog", "msk", None))
    assert "REGISTRY_IDENTITY_CONFLICT" in _refused(session, lambda db: None)
