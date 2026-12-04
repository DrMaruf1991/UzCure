"""UA-8: the registry pool size has one source.

`SqlExerciseRepo.pool_for` and the `ExerciseRepo` port defaulted `limit` to 50 while
the pipeline passed 40, so a caller that omitted the limit received a different pool
than generation does. The limit is now required, and the pipeline's default is the
one constant `ports.REGISTRY_POOL_LIMIT` (decision HX L-13: 40 rows).
"""

import asyncio
import inspect

import pytest

from app.features.plan_generation.application import ports
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import registry_db, row  # noqa: F401


def test_the_repository_has_no_pool_size_of_its_own(registry_db):
    registry_db.add_all([row(f"ROW_{i:03}", ["qzcondition"]) for i in range(60)])
    registry_db.commit()
    with pytest.raises(TypeError):
        asyncio.run(SqlExerciseRepo(registry_db).pool_for(specialties=[], condition_keywords=["qzcondition"]))
    rows = asyncio.run(SqlExerciseRepo(registry_db).pool_for(
        specialties=[], condition_keywords=["qzcondition"], limit=ports.REGISTRY_POOL_LIMIT
    ))
    assert len(rows) == ports.REGISTRY_POOL_LIMIT == 40


def test_port_and_pipeline_name_the_same_size():
    port_limit = inspect.signature(ports.ExerciseRepo.pool_for).parameters["limit"]
    repo_limit = inspect.signature(SqlExerciseRepo.pool_for).parameters["limit"]
    assert port_limit.default is inspect.Parameter.empty
    assert repo_limit.default is inspect.Parameter.empty
    pipeline_default = inspect.signature(CandidatePipeline.__init__).parameters["registry_pool_limit"].default
    assert pipeline_default == ports.REGISTRY_POOL_LIMIT
