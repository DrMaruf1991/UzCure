"""The generation condition counts paid work nobody received (C2-1).

Live (staging, 2026-10-04): `generation_condition_clean` was logged for 23 of
23 jobs, including a0ec0a4d (three completed paid calls, about $0.47, then
failed `evidence_unavailable`), aa715cc2 and df81cf0a (failed after a paid
Call 1) and the four five-call jobs (2ef18d9e, 9165eaad, a884ecb1, 98889e1b).
Its only waste rule counted calls with `success=False`; a completed call whose
result was thrown away, or a call beyond one per logical layer, was invisible.

The contract itself is unchanged (a bounded repair and its recheck stay inside
logical call 3, so they are not violations). What changes is that the record
names the spend: `waste` lists it, and `clean` is true only when neither a
violation nor waste is present. The worker logs `generation_condition_clean`
on `clean` alone.
"""

from __future__ import annotations

import logging

from app.features.plan_generation.application.generation_condition import generation_condition
from tests.unit.test_generation_condition_enforces_the_call_contract import (  # noqa: F401
    JOB, A, Q, R, V, W, db,
)


def _paid(db, *rows):
    from app.models.llm_usage_log import LLMUsageLog

    start = db.query(LLMUsageLog).count()
    for offset, (stage, success, cost) in enumerate(rows, start=start + 1):
        db.add(
            LLMUsageLog(
                provider="openai", model="gpt-5.6-terra", job_id=JOB, attempt_no=1,
                stage=stage, success=success, physical_call_id=offset,
                outcome="completed" if success else "timeout", estimated_cost_usd=cost,
            )
        )
    db.commit()


def _status(db, status):
    from datetime import datetime, timezone

    from app.models.plan_generation_job import PlanGenerationJob

    values = {"status": status}
    if status == "succeeded":  # a coherent delivered job, so only waste can make it unclean
        now = datetime.now(timezone.utc)
        values.update(episode_id="episode-1", started_at=now, completed_at=now)
    db.query(PlanGenerationJob).filter_by(id=JOB).update(values)
    db.commit()


def test_a_failed_job_that_bought_completed_calls_is_not_clean(db):
    _status(db, "failed")
    _paid(db, (A, True, 0.05), (W, True, 0.30), (V, True, 0.12))
    condition = generation_condition(db, JOB)
    assert condition["violations"] == []
    assert condition["waste"] == ["discarded_paid_calls:3:$0.4700"]
    assert condition["clean"] is False


def test_a_job_stopped_after_call_one_is_not_clean(db):
    _status(db, "failed")
    _paid(db, (A, True, 0.04))
    assert generation_condition(db, JOB)["waste"] == ["discarded_paid_calls:1:$0.0400"]


def test_calls_beyond_one_per_layer_are_named_with_their_cost(db):
    _status(db, "succeeded")
    _paid(db, (A, True, 0.05), (W, True, 0.30), (V, True, 0.12), (R, True, 0.10), (Q, True, 0.038))
    condition = generation_condition(db, JOB)
    assert "physical_calls_beyond_three:2:$0.1380" in condition["waste"]
    assert condition["clean"] is False


def test_a_three_call_delivered_job_is_clean(db):
    _status(db, "succeeded")
    _paid(db, (A, True, 0.05), (W, True, 0.30), (V, True, 0.12))
    condition = generation_condition(db, JOB)
    assert condition["waste"] == [] and condition["violations"] == []
    assert condition["clean"] is True


def test_the_worker_does_not_log_clean_for_paid_waste(caplog):
    from app.features.plan_generation.jobs import worker

    waste = {"violations": [], "waste": ["discarded_paid_calls:3:$0.4700"], "clean": False,
             "llm": {"physical_calls": 3}}
    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        worker._log_generation_condition("job-1", waste)
    text = caplog.text
    assert "generation_condition_paid_waste" in text and "discarded_paid_calls:3" in text
    assert "generation_condition_clean" not in text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        worker._log_generation_condition(
            "job-2", {"violations": [], "waste": [], "clean": True, "llm": {"physical_calls": 3}}
        )
    assert "generation_condition_clean" in caplog.text
