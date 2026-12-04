"""UA-7, OM-67: only an approved registry row is offered to a generation.

The engine's registry reads (the pool, the vocabulary Call 1 targets with, and the
single-row lookup) filtered on `is_active` alone, while the doctor's edit lookup
(api/routes.py, edit_plan_job) accepts only `approval_status == 'approved'`. A row
imported for review (`pending_review`, `draft`) or with no recorded status reached
the author and could be prescribed; and a row inserted without a status was stored
as `approved` (model default and v832 server default), so an unreviewed insert
reached the pool. Runs the real SqlExerciseRepo over a real (SQLite) table.
"""

import asyncio

import pytest

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.models.exercise_library import ExerciseLibrary
from tests.unit.test_registry_target_coverage import registry_db  # noqa: F401


def _row(identifier, condition, status="approved", **extra):
    values = dict(
        exercise_id=identifier,
        canonical_name=f"Synthetic movement {identifier.lower()}",
        specialty="neuro",
        applicable_conditions=[condition],
        quality_score=100,
        is_active=True,
        video_status="unavailable",
        **extra,
    )
    if status != "<unset>":
        values["approval_status"] = status
    return ExerciseLibrary(**values)


def _pool(db, keyword):
    return asyncio.run(
        SqlExerciseRepo(db).pool_for(specialties=[], condition_keywords=[keyword], limit=40)
    )


@pytest.mark.parametrize("status", ["pending_review", "draft", "rejected", None])
def test_a_row_without_approval_is_not_offered(registry_db, status):
    registry_db.add_all([_row("APPROVED_ROW", "qzcondition"), _row("UNREVIEWED_ROW", "qzcondition", status)])
    registry_db.commit()
    assert [r.exercise_id for r in _pool(registry_db, "qzcondition")] == ["APPROVED_ROW"]
    repo = SqlExerciseRepo(registry_db)
    assert asyncio.run(repo.get(exercise_id="UNREVIEWED_ROW")) is None
    assert asyncio.run(repo.get(exercise_id="APPROVED_ROW")).exercise_id == "APPROVED_ROW"


def test_a_condition_only_an_unreviewed_row_lists_is_not_targetable(registry_db):
    registry_db.add_all([_row("APPROVED_ROW", "qzcondition"), _row("UNREVIEWED_ROW", "qzpending", "pending_review")])
    registry_db.commit()
    vocabulary = asyncio.run(SqlExerciseRepo(registry_db).vocabulary())
    assert "qzcondition" in vocabulary.conditions
    assert "qzpending" not in vocabulary.conditions
    assert _pool(registry_db, "qzpending") == []


def test_a_row_inserted_without_a_status_is_not_approved(registry_db):
    registry_db.add(_row("INSERTED_ROW", "qzcondition", "<unset>"))
    registry_db.commit()
    stored = registry_db.query(ExerciseLibrary).filter_by(exercise_id="INSERTED_ROW").one()
    assert stored.approval_status == "pending_review"
    assert _pool(registry_db, "qzcondition") == []
