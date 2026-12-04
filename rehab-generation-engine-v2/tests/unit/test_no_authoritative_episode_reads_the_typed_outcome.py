"""IA-08: `no_authoritative_episode` is judged by the typed outcome, not by status alone.

A saved doctor draft (technical stop or clinical question) is persisted with
status `succeeded` and no generation episode; the condition reported every such
draft as a missing-episode violation. The success write records the typed outcome
on `result_persisted` (generation_outcome); the condition now reads it. Both ways:
a draft is not a violation; a completed plan without an episode, and a success
whose outcome is unrecorded, still are.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application.generation_condition import generation_condition
from tests.unit.test_generation_condition_enforces_the_call_contract import JOB, db  # noqa: F401


def _succeeded_without_episode(db, outcome):
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    now = datetime.now(timezone.utc)
    db.query(PlanGenerationJob).filter_by(id=JOB).update(
        {"status": "succeeded", "episode_id": None, "started_at": now, "completed_at": now})
    meta = {"notification_intent_version": 1}
    if outcome is not None:
        meta["outcome"] = outcome
    db.add(PlanGenerationEvent(job_id=JOB, from_state="running", to_state="succeeded",
                               event_type="result_persisted", meta=meta))
    db.commit()


@pytest.mark.parametrize("outcome", ["technical_stop", "clinical_question"])
def test_a_saved_draft_is_not_a_missing_episode(db, outcome):
    _succeeded_without_episode(db, outcome)
    assert "no_authoritative_episode" not in generation_condition(db, JOB)["violations"]


@pytest.mark.parametrize("outcome", ["completed", None, "unrecognized"])
def test_a_completed_or_unknown_success_without_an_episode_is_a_violation(db, outcome):
    _succeeded_without_episode(db, outcome)
    assert "no_authoritative_episode" in generation_condition(db, JOB)["violations"]
