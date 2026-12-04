"""C6-2: the job watchdog can never be shorter than the generation deadline plus its finalization tail.

Every provider call is cut to what remains of the one generation deadline (dispatch_budget), and a run's
deterministic tail follows its last call. A PLAN_V2_OUTCOME_TIMEOUT_SECONDS override below that killed a
job the deadline would have finished, as JOB_TIMEOUT, after its paid calls had completed. The settings now
refuse such a configuration at load instead of discovering it on a live job.
"""
import pytest

from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_DEADLINE_SECONDS,
    GENERATION_FINALIZATION_TAIL_SECONDS,
)
from app.features.plan_generation.settings import PlanV2Settings

FLOOR = int(GENERATION_DEADLINE_SECONDS + GENERATION_FINALIZATION_TAIL_SECONDS)


def test_a_watchdog_shorter_than_the_generation_deadline_is_refused_at_load():
    with pytest.raises(ValueError, match="generation deadline"):
        PlanV2Settings(PLAN_V2_OUTCOME_TIMEOUT_SECONDS=FLOOR - 10, PLAN_V2_PROVIDER_TIMEOUT_SECONDS=60)


def test_a_watchdog_at_the_floor_is_accepted():
    settings = PlanV2Settings(PLAN_V2_OUTCOME_TIMEOUT_SECONDS=FLOOR, PLAN_V2_PROVIDER_TIMEOUT_SECONDS=60)
    assert settings.PLAN_V2_OUTCOME_TIMEOUT_SECONDS == FLOOR


def test_the_shutdown_drain_and_the_watchdog_share_one_finalization_tail():
    from app.features.plan_generation.jobs import worker

    assert worker.DRAIN_FINALIZATION_SECONDS == GENERATION_FINALIZATION_TAIL_SECONDS
