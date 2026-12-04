"""RG-10: a same-named registry exercise takes one pool slot, the variant that fits the case.

The registry lists one exercise under several specialties (48 name groups, 101 rows in the
reviewed source). Each variant took its own pool slot, so the author saw the same name two or
three times and other exercises lost their slots. Runs the real SqlExerciseRepo.
"""

import asyncio

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import registry_db, row  # noqa: F401

NAME = "Qzbreathing Drill"


def _pool(db, **kwargs):
    return asyncio.run(SqlExerciseRepo(db).pool_for(condition_keywords=["qzcondition"], limit=40, **kwargs))


def _seed(db):
    db.add_all([
        row("CARDIAC_VARIANT", ["qzcondition"], name=NAME, specialty="cardiac"),
        row("PULM_VARIANT", ["qzcondition"], name=NAME, specialty="pulmonary"),
        row("NEURO_VARIANT", ["qzcondition"], name=NAME.lower(), specialty="neuro"),
        row("OTHER_EXERCISE", ["qzcondition"], name="Qzother task", specialty="pulmonary"),
    ])
    db.commit()


def test_one_slot_per_name_and_the_freed_slots_serve_other_exercises(registry_db):
    _seed(registry_db)
    pool = _pool(registry_db, specialties=[])
    names = [r.canonical_name.casefold() for r in pool]
    assert len(names) == len(set(names)) == 2
    assert "OTHER_EXERCISE" in [r.exercise_id for r in pool]


def test_the_variant_of_the_named_population_holds_the_slot(registry_db):
    _seed(registry_db)
    assert sorted(r.exercise_id for r in _pool(registry_db, specialties=["pulmonary"])) == [
        "OTHER_EXERCISE", "PULM_VARIANT"
    ]


def test_an_exact_identity_the_case_named_holds_its_slot(registry_db):
    _seed(registry_db)
    pool = _pool(registry_db, specialties=["pulmonary"], functional_targets=["NEURO_VARIANT"])
    assert "NEURO_VARIANT" in [r.exercise_id for r in pool]
    assert [r.canonical_name.casefold() for r in pool].count(NAME.casefold()) == 1
