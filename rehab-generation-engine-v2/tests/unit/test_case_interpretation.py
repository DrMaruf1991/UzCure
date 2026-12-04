"""The case is read against the registry's own index, not against a word list.

Executed against Postgres with rows shaped exactly like `cardiac_registry.py`,
a real post-MI case reached ZERO cardiac rows: it says "myocardial infarction"
and "primary PCI", the registry files those exercises under
`specialty='cardiac'`, `body_system='CARDIAC'` and
`applicable_conditions=['post_mi_stemi', ...]`, and no substring bridges the two.

A third pool tier used to hide that by filling with the registry's
highest-scoring rows regardless of the case. Removing it exposed the gap; this
closes it without adding another synonym table.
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

# Shaped exactly like app/services/registries/cardiac_registry.py and msk rows.
ROWS = [
    ("CR_WARMUP_SEATED_MARCH_001", "Seated Marching", "cardiac", "CARDIAC", "LOWER_EXTREMITY",
     ["post_mi_stemi", "post_cabg", "post_pci"]),
    ("CR_AEROBIC_TREADMILL_001", "Treadmill Walking", "cardiac", "CARDIAC", "LOWER_EXTREMITY",
     ["post_mi_stemi", "stable_angina"]),
    ("CR_CYCLE_ERGOMETER_001", "Cycle Ergometer", "cardiac", "CARDIAC", "LOWER_EXTREMITY",
     ["post_cabg"]),
    ("MSK_KNEE_EXT_001", "Seated knee extension", "msk", "MUSCULOSKELETAL", "KNEE",
     ["knee_oa", "post_tkr"]),
    ("MSK_PELVIC_TILT_001", "Pelvic tilt", "msk", "MUSCULOSKELETAL", "TRUNK", ["low_back_pain"]),
]

POST_MI = (
    "58-year-old man, 5 weeks after anterior ST-elevation myocardial infarction treated with "
    "primary PCI to the LAD. Ejection fraction 42 percent. On aspirin, ticagrelor, bisoprolol, "
    "ramipril and atorvastatin. Walks 200 metres before dyspnoea. Goal: return to office work."
)


@pytest.fixture()
def repo(pg_scratch_database):
    engine = create_engine(pg_scratch_database, future=True)
    drop_tables(engine, ExerciseLibrary)
    create_tables(engine, ExerciseLibrary)
    session = sessionmaker(bind=engine, future=True)()
    for i, (eid, name, spec, system, region, conds) in enumerate(ROWS):
        session.add(
            ExerciseLibrary(
                exercise_id=eid, canonical_name=name, specialty=spec, body_system=system,
                body_region=region, applicable_conditions=conds, category="aerobic",
                is_active=True, approval_status="approved", video_status="verified", quality_score=100 - i,
            )
        )
    session.commit()
    yield SqlExerciseRepo(session)
    session.close()


def test_vocabulary_is_read_from_the_registry(repo) -> None:
    vocab = asyncio.run(repo.vocabulary())
    assert vocab.specialties == ("cardiac", "msk")
    assert vocab.body_systems == ("CARDIAC", "MUSCULOSKELETAL")
    assert set(vocab.body_regions) == {"LOWER_EXTREMITY", "KNEE", "TRUNK"}
