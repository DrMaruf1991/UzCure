"""P1-T11 fixture-targeting fix (P4-T4 Concern 1, 2026-09-12).

The four-language release gate ran 16 real jobs against the seeded exercise
registry (1,473 rows on local PostgreSQL) and every one of them stopped at
``CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY`` after one call.
``_assess_answer``'s ``registry_targeting`` picked the first specialty and the
first body region INDEPENDENTLY and named the condition keyword
``"rehabilitation"`` — a `_CONDITION_STOPWORDS` entry, so tier 1 of
``ExerciseRepo.pool_for`` never ran a single query, and nothing guaranteed the
independently-picked specialty/region pair co-occurred for tier 2 either.

This never showed up in ``test_fixture_mode_runs_the_candidate_offline.py``
because that file's pipeline runs against ``BenchExerciseRepo``'s 24-row
bench pool, which returns its pool unconditionally and never actually reads
``condition_keywords``.

This test feeds the fixture's real layer-1 answer to the REAL
``SqlExerciseRepo.pool_for`` over ALL 1,473 rows of the real 14 exercise
registries (not a hand-picked subset), loaded from the same source
``app/services/db_seeder.seed_exercises`` reads in production.
"""

from __future__ import annotations

import asyncio
import json

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application.llm_functions import (
    ASSESS_PATIENT_CONTEXT_PROMPT,
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
)
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.features.plan_generation.infrastructure.fixture_provider import FixtureLLMProvider
from app.models.exercise_library import ExerciseLibrary
from app.services.db_seeder import seed_exercises
from tests.fixture_schema import copy_tables, sqlite_portable

# `ExerciseLibrary.equipment_materials` / `.exercise_tags` are PostgreSQL ARRAY
# columns SQLite cannot render, and `seed_exercises` never populates either.
# The SQLite schema is therefore DERIVED from the model (RC-019): the shared
# builder copies `exercise_library` with every table it references by foreign
# key and renders the ARRAY columns of those copies as JSON. A hand-written
# CREATE TABLE fell behind the model twice (`instructions`, 2ea5663a, and
# `video_managed_object_id`, fb0d453); a derived one cannot.


def _sqlite_registry_schema() -> sa.MetaData:
    metadata = sa.MetaData()
    sqlite_portable(copy_tables(metadata, ExerciseLibrary))
    return metadata


def test_the_sqlite_registry_schema_is_the_model_schema():
    """Every model column and every foreign-key target, by construction."""
    metadata = _sqlite_registry_schema()
    derived = metadata.tables["exercise_library"]
    assert [c.name for c in derived.columns] == [c.name for c in ExerciseLibrary.__table__.columns]
    for table in metadata.tables.values():
        for fk in table.foreign_keys:
            assert fk.column.table.metadata is metadata


@pytest.fixture
def repo():
    """A SqlExerciseRepo over all 1,473 real seeded rows (14 registries), on an
    isolated in-memory SQLite database of its own — never the shared
    test_myrehab.db, and no product code changed to get there."""
    engine = sa.create_engine(
        "sqlite:///:memory:",
        # `pool_for`'s `_read` hops onto a worker thread (`db_in_thread`); a
        # bare `:memory:` engine hands out a fresh, empty database per
        # connection, so the seeded rows would be invisible from that thread.
        connect_args={"check_same_thread": False},
        poolclass=sa.pool.StaticPool,
    )
    _sqlite_registry_schema().create_all(engine)
    db = sessionmaker(bind=engine)()
    seeded = seed_exercises(db)
    assert seeded == 1473, f"expected the real 14-registry seed (1473 rows), got {seeded}"
    try:
        yield SqlExerciseRepo(db)
    finally:
        db.close()


def _assess_request(vocabulary: dict[str, list[str]]) -> LLMRequest:
    """The same request `CandidatePipeline._assess` sends in production —
    real prompt, real schema, real payload shape — so the fixture answers
    exactly the request it would answer in a real job."""
    payload = {
        "case": "Adult with third-degree burns to the forearm after a workplace accident.",
        "source_ids": ["case_history"],
        "target_language": "en",
        "registry_vocabulary": vocabulary,
    }
    return LLMRequest(
        system=[{"type": "text", "text": ASSESS_PATIENT_CONTEXT_PROMPT}],
        user_message=json.dumps(payload, ensure_ascii=False, sort_keys=True),
        tool_schema=PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
        tool_name="assess_patient_context",
        generation_stage="assess_patient_context",
    )


def test_fixture_layer1_targeting_finds_rows_in_the_real_seeded_registry(repo):
    vocabulary = asyncio.run(repo.vocabulary())
    request = _assess_request(
        {
            "specialties": list(vocabulary.specialties),
            "body_regions": list(vocabulary.body_regions),
            "body_systems": list(vocabulary.body_systems),
        }
    )

    response = asyncio.run(FixtureLLMProvider().call_with_tool(request))
    targeting = response.tool_input["registry_targeting"]

    pool = asyncio.run(
        repo.pool_for(
            specialties=targeting["specialties"],
            condition_keywords=targeting["condition_keywords"],
            body_regions=targeting["body_regions"],
            limit=50,
        )
    )
    assert pool, (
        f"fixture layer-1 targeting {targeting} matched nothing in the real "
        "1,473-row seeded registry — every offline job would stop at "
        "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY after one call "
        "(P4-T4 Concern 1)"
    )
    assert all(ex.specialty == targeting["specialties"][0] for ex in pool)
