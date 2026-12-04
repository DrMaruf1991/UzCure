"""Exact-term candidate availability, not clinical eligibility or prescription."""

import asyncio

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.models.exercise_library import ExerciseLibrary as Exercise
from tests.fixture_schema import copy_tables, create_tables, sqlite_portable


@pytest.fixture
def registry_db():
    engine = sa.create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    # ARRAY fields are NULL in these fixtures; SQLite needs portable DDL only.
    create_tables(engine, sqlite_portable(copy_tables(sa.MetaData(), Exercise)))
    with Session(engine) as db:
        yield db
    engine.dispose()


def row(identifier, conditions, **extra):
    return Exercise(
        exercise_id=identifier,
        # Each row its own name, as in the registry (RG-10: one slot per name).
        canonical_name=extra.pop("name", f"Movement {identifier.lower()}"),
        specialty=extra.pop("specialty", "neuro"),
        applicable_conditions=conditions,
        quality_score=extra.pop("quality_score", 100),
        difficulty_rank=extra.pop("difficulty_rank", None),
        is_active=True, approval_status="approved",
        video_status=extra.pop("video_status", "unavailable"),
        **extra,
    )


def pool(db, keywords, limit=40, regions=None):
    return asyncio.run(
        SqlExerciseRepo(db).pool_for(
            specialties=[], condition_keywords=keywords, body_regions=regions or [], limit=limit
        )
    )


def ids(rows):
    return [r.exercise_id for r in rows]


def test_captured_phrase_word_order_reaches_one_complete_registry_condition(registry_db):
    registry_db.add_all(
        [
            row("NEURO_MATCH", ["stroke_ischemic"]),
            row("NO_CROSS_CONDITION", ["stroke_hemorrhagic", "ischemic_heart_disease"]),
            row("NO_QUALIFIER_DROP", ["stroke"]),
            row("NO_PARTIAL_WORD", ["nonischemic_stroke"]),
            row("NAME_MATCH", [], name="Stroke-Ischemic recovery"),
        ]
    )
    registry_db.commit()
    # Both carry the term in one field; the row whose own listed indication is
    # the condition ranks before the row that only names it (RG-2).
    assert ids(pool(registry_db, ["ischemic stroke"])) == ["NEURO_MATCH", "NAME_MATCH"]
    assert ids(pool(registry_db, ["recurrent ischemic stroke"])) == []


def test_one_large_matching_target_cannot_hide_later_requested_targets(registry_db):
    registry_db.add_all(
        [row(f"CR_{i:03}", ["heart_failure"], specialty="cardiac") for i in range(45)]
        + [
            row("SWALLOW", ["dysphagia"]),
            row("KNEE", ["knee_osteoarthritis"], specialty="msk"),
            row("NEURO", ["diabetic_neuropathy"]),
        ]
    )
    registry_db.commit()
    got = ids(
        pool(
            registry_db,
            ["heart failure", "dysphagia", "knee osteoarthritis", "diabetic neuropathy"],
        )
    )
    assert len(got) == 40 and len(set(got)) == 40
    assert got[:4] == ["CR_000", "SWALLOW", "KNEE", "NEURO"]


def test_overlap_covers_multiple_targets_before_redundant_slots(registry_db):
    registry_db.add_all(
        [
            row("A_SHARED", ["alpha", "beta"]),
            row("B_ALPHA", ["alpha"]),
            row("C_BETA", ["beta"]),
            row("D_GAMMA", ["gamma"]),
        ]
    )
    registry_db.commit()
    assert ids(pool(registry_db, ["alpha", "beta", "gamma"], limit=2)) == ["A_SHARED", "D_GAMMA"]
    assert ids(pool(registry_db, ["alpha", "alpha", "beta", "gamma"], limit=4)) == [
        "A_SHARED",
        "D_GAMMA",
        "B_ALPHA",
        "C_BETA",
    ]


def test_more_matching_targets_than_budget_preserves_caller_order(registry_db):
    registry_db.add_all([row("A", ["alpha"]), row("B", ["beta"]), row("G", ["gamma"])])
    registry_db.commit()
    assert ids(pool(registry_db, ["gamma", "alpha", "beta"], limit=2)) == ["G", "A"]
    assert ids(pool(registry_db, ["alpha"], limit=0)) == []


def test_preserves_all_query_tokens_including_numeric_qualifiers(registry_db):
    registry_db.add_all(
        [
            row("TYPE2", ["diabetes_type_2"]),
            row("TYPE1", ["type_1_diabetes"]),
            row("CROSS", ["type_2", "diabetes"]),
            row("BARE", ["diabetes"]),
        ]
    )
    registry_db.commit()
    assert ids(pool(registry_db, ["type 2 diabetes"])) == ["TYPE2"]


def test_quality_difficulty_id_order_is_preserved_within_target_and_video_ignored(registry_db):
    registry_db.add_all(
        [
            row("Z", ["alpha"], quality_score=90, difficulty_rank=1, video_status="verified"),
            row("B", ["alpha"], quality_score=100, difficulty_rank=2),
            row("C", ["alpha"], quality_score=100, difficulty_rank=1),
            row("A", ["alpha"], quality_score=100, difficulty_rank=1),
        ]
    )
    registry_db.commit()
    assert ids(pool(registry_db, ["alpha"], 4)) == ["A", "C", "B", "Z"]


def test_no_match_does_not_fill_with_unrelated_rows_and_region_is_only_fallback(registry_db):
    registry_db.add_all(
        [
            row("A", ["alpha"], body_region="BALANCE"),
            row("B", ["beta"], body_region="BALANCE"),
            row("C", ["gamma"], body_region="OTHER"),
        ]
    )
    registry_db.commit()
    assert pool(registry_db, ["unmatched"]) == []
    assert ids(pool(registry_db, ["alpha"], 3, ["BALANCE"])) == ["A", "B"]


def test_query_count_is_bounded_and_late_target_survives_batch_boundary(registry_db):
    registry_db.add_all([row("FIRST", ["alpha"]), row("LAST", ["omega"])])
    registry_db.commit()
    sql = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "exercise_library" in statement:
            sql.append(statement)

    sa.event.listen(registry_db.get_bind(), "before_cursor_execute", capture)
    try:
        terms = ["alpha"] + [f"missing token {i}" for i in range(16)] + ["omega"]
        assert ids(pool(registry_db, terms, 2)) == ["FIRST", "LAST"]
    finally:
        sa.event.remove(registry_db.get_bind(), "before_cursor_execute", capture)
    # DB-6: one index snapshot read (conditions, names, labels together) and
    # one read of the selected rows, however many targets there are.
    assert len(sql) == 2
    assert "applicable_conditions" in sql[0] and "is_active" in sql[0]
