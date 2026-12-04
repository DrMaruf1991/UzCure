"""Scheduling constants are bound to measured latency, never to a stale corpus.

ROOT (staging 84d10aad, 2026-10-13): AUTHOR_RESERVE 90 s / VERIFY_RESERVE 40 s
were measured on 2026-10-04 before AUTHOR wrote four languages, and the 240 s
target was also the kill clock. Three of four live jobs were cut mid-call
(706f author 133.0 s, 61b8 author 137.0 s, 47e0 verify 40.0 s) and no plan
reached the doctor. These tests fail whenever a reserve is below what staging
measured (a call cut while still running is a LOWER bound), or the execution
ceiling cannot fund the measured pipeline, or the target stops being 240 s.
"""
import json
from pathlib import Path

from app.features.plan_generation.application import dispatch_budget as b

ROOT = Path(__file__).resolve().parents[2]
MEASURED = json.loads((ROOT / "tests/fixtures/stage_latency_staging_20261013.json").read_text("utf-8"))
# 2026-10-17: the author at its bounded effort (low) and the assessment at the effort it is
# served at (medium, measured by replay); the record every reserve must stay above.
MEASURED_2 = json.loads((ROOT / "tests/fixtures/stage_latency_staging_20261017.json").read_text("utf-8"))
MEASURED = {**MEASURED, "calls": MEASURED["calls"] + MEASURED_2["calls"],
            "evidence_retrieval_max_s": max(MEASURED["evidence_retrieval_max_s"], MEASURED_2["evidence_retrieval_max_s"])}


def _served_max(stage: str) -> float:
    """The slowest call of `stage` at the effort it is served at (effort-less rows count)."""
    effort = MEASURED_2["served_effort"].get(stage)
    return max(c["latency_s"] for c in MEASURED["calls"] if c["stage"] == stage and c.get("effort", effort) == effort)


def test_a_fresh_attempt_funds_the_assessment_at_its_served_effort():
    """2026-10-17: ASSESS at medium measures 93 s; the bound (candidate_budget.effort_within_
    deadline, headroom 1.25) serves it only when the stage deadline is at least 1.25 x 93 s.
    The author reserve, re-measured at its bounded effort, is what makes that room."""
    from app.features.plan_generation.application.candidate_budget import stage_deadline
    assert stage_deadline("assess_patient_context") >= 1.25 * _served_max("assess_patient_context")
    assert b.AUTHOR_RESERVE_SECONDS > _served_max("author_grounded_rehabilitation_plan")


def _max(stage: str) -> float:
    return max(c["latency_s"] for c in MEASURED["calls"] if c["stage"] == stage)


def test_each_reserve_exceeds_every_measured_call_of_its_stage():
    # Strictly above: a cut call ran at least that long and still had not finished.
    assert b.AUTHOR_RESERVE_SECONDS > _max("author_grounded_rehabilitation_plan")
    assert b.VERIFY_RESERVE_SECONDS > _max("verify_complete_artifact")


def test_the_execution_ceiling_funds_the_measured_pipeline():
    # the assessment at the effort it is served at (its high replay, 180 s, is a measurement, not a budget)
    pipeline = (_served_max("assess_patient_context") + MEASURED["evidence_retrieval_max_s"]
                + b.AUTHOR_RESERVE_SECONDS + b.VERIFY_RESERVE_SECONDS
                + b.GENERATION_FINALIZATION_RESERVE_SECONDS)
    assert b.GENERATION_DEADLINE_SECONDS >= pipeline


def test_the_author_window_on_the_measured_en_job_exceeds_its_measured_need():
    # 706f reached author 62 s after admission; its window was 240-62-40-5 = 133 s.
    remaining = b.GENERATION_DEADLINE_SECONDS - 62.0 - b.GENERATION_FINALIZATION_RESERVE_SECONDS
    assert b.stage_seconds_available("author_grounded_rehabilitation_plan", remaining) > _max(
        "author_grounded_rehabilitation_plan")


def test_the_owner_target_stays_240_seconds_and_is_what_timing_reports(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.features.plan_generation.application.generation_timing import generation_timing

    monkeypatch.delenv(b.GENERATION_DEADLINE_ENV, raising=False)
    assert b.GENERATION_SLO_SECONDS == 240.0
    t0 = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    events = [{"id": 1, "at": t0, "event_type": "enqueued", "from_state": None, "to_state": "queued"},
              {"id": 2, "at": t0 + timedelta(seconds=1), "event_type": "claimed", "from_state": "queued", "to_state": "running"},
              {"id": 3, "at": t0 + timedelta(seconds=280), "event_type": "succeeded", "from_state": "running", "to_state": "succeeded"}]
    timing = generation_timing(created_at=t0, completed_at=t0 + timedelta(seconds=280), status="succeeded",
                               events=events, manual_retry_event="manual_retry",
                               machine_generation_complete=True, outcome="completed_four_language")
    assert timing["slo_objective_seconds"] == 240.0
    # A complete plan after 280 s is a reported miss, not a hidden one.
    assert timing["slo_exceeded"] is True
    assert timing["four_language_slo_met"] is False
