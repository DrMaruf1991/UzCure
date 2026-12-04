"""Staging jobs bbc6df55 and 61560468 (2026-10-10): a technical stop read as a
success by the row, the timing, the completion contract and the phase dial; a
provider credit stop classified as authentication; non-transient causes held
on a backoff loop instead of stopping. One recurrence guard per defect."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.generation_completion import (
    completion_progress_step,
    generation_completion,
)
from app.features.plan_generation.application.generation_outcome import technical_stop_record
from app.features.plan_generation.application.generation_timing import generation_timing
from app.features.plan_generation.domain.progress_steps import phases_for

T0 = datetime(2026, 10, 10, 8, 0, 0, tzinfo=timezone.utc)


def _draft(cause=dd.SOURCE_PERMISSION):
    return {
        "verdict": dd._VERDICT_BY_CAUSE[cause], "phases": [],
        "__meta": {"safety": {"doctor_draft": {"cause": cause}},
                   "artifact": {"delivery": dd.DOCTOR_DRAFT_DELIVERY}},
    }


# D1 ---------------------------------------------------------------------------
def test_d1_a_technical_stop_row_names_its_cause_and_class():
    assert technical_stop_record(_draft()) == ("GENERATION_DRAFT_SOURCE_PERMISSION", "validation")
    assert technical_stop_record(_draft(dd.SERVICE_UNAVAILABLE))[1] == "transient"
    assert technical_stop_record(_draft(dd.CLINICAL_QUESTION)) is None


def test_d1_the_class_is_one_the_schema_accepts():
    from app.models.plan_generation_episode import FAILURE_CLASSES

    for cause, verdict in dd._VERDICT_BY_CAUSE.items():
        if verdict == dd.TECHNICAL_VERDICT and cause != dd.PLAN_INCOMPLETE:
            code, klass = technical_stop_record(_draft(cause))
            assert klass in FAILURE_CLASSES and code == cause and len(code) <= 80


# D2 ---------------------------------------------------------------------------
def _events_with_hold():
    at = lambda s: (T0 + timedelta(seconds=s)).isoformat()  # noqa: E731
    return [
        {"event_type": "enqueued", "from_state": "created", "to_state": "queued", "at": at(0)},
        {"event_type": "claimed", "from_state": "queued", "to_state": "running", "at": at(2)},
        {"event_type": "ai_service_wait", "from_state": "running", "to_state": "queued", "at": at(45)},
        {"event_type": "claimed", "from_state": "queued", "to_state": "running", "at": at(150)},
        {"event_type": "result_persisted", "from_state": "running", "to_state": "succeeded", "at": at(156)},
    ]


def test_d2_a_hold_after_dispatch_is_generation_time_not_queue():
    timing = generation_timing(
        created_at=T0, completed_at=T0 + timedelta(seconds=156), status="succeeded",
        events=_events_with_hold(), manual_retry_event="manual_retry",
        machine_generation_complete=False, outcome="stopped_technical",
    )
    assert timing["intervals_known"], timing["timing_issues"]
    assert timing["queue_seconds"] == 2.0
    assert timing["wait_seconds"] == 105.0
    assert timing["generation_seconds"] == 154.0
    # A technical stop never meets the objective, however early it ended.
    assert timing["objective_met"] is False


def test_d2_only_a_completed_plan_inside_the_objective_meets_it():
    timing = generation_timing(
        created_at=T0, completed_at=T0 + timedelta(seconds=156), status="succeeded",
        events=_events_with_hold(), manual_retry_event="manual_retry",
        machine_generation_complete=True, outcome="completed_four_language",
    )
    assert timing["objective_met"] is True


# D3 ---------------------------------------------------------------------------
def test_d3_an_empty_draft_has_no_ready_locale_and_no_draft_to_present(monkeypatch):
    from app.features.plan_generation.application import generation_completion as gc

    # The live shape: four typed-notice rows that materialize as READY.
    views = {"master_revision": "r1",
             "presentations": {lang: {"state": "READY"} for lang in gc.LANGUAGES}}
    monkeypatch.setattr(gc, "active_contract", lambda result: ({"revision": "r1"}, views))
    monkeypatch.setattr(gc, "materialize_presentation", lambda *a, **k: None)
    completion = generation_completion(_draft())
    assert completion["plan_available"] is False
    assert completion["draft_available"] is False
    assert completion["ready_languages"] == []
    assert completion["state"] != "complete"
    assert set(completion["locale_states"].values()) == {"MISSING"}
    assert completion_progress_step("done", "succeeded", completion) == "done"
    # A plan with phases keeps the ordinary evidence.
    planned = {**_draft(), "phases": [{"phase": 1}]}
    assert generation_completion(planned)["ready_languages"] == list(gc.LANGUAGES)


# D4 ---------------------------------------------------------------------------
def test_d4_a_technical_stop_never_draws_later_phases_done():
    timeline = [{"stage": "assess_patient_context", "state": "complete",
                 "started_at": "a", "ended_at": "b"}]
    states = [r["state"] for r in phases_for("retrieve_evidence", "succeeded", timeline,
                                             outcome="stopped_technical")]
    assert states == ["done", "failed", "skipped"]
    # A completed plan is unchanged.
    assert [r["state"] for r in phases_for("done", "succeeded", timeline, outcome="completed_four_language")] == ["done"] * 3


# D5 ---------------------------------------------------------------------------
def test_d5_a_bound_spent_by_a_hold_names_the_hold_not_llm_timeout():
    outcome = SimpleNamespace(
        disposition="TECHNICAL_FAILURE", failure="llm_timeout", artifact=None,
        technical_failure={"code": "GENERATION_DEADLINE_REACHED"}, findings=[], calls=[],
        logical_stages=["assess_patient_context"], reached_steps=("retrieve_evidence",),
        paid_call_failed=None,
    )
    cause, hold = dd.held_cause(
        outcome, dd.draft_cause(outcome),
        {"code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 4},
    )
    assert cause == dd.SOURCE_PERMISSION and hold["code"] == "SOURCE_PERMISSION_REQUIRED"


# D6 + owner contract ------------------------------------------------------------
class _QuotaError(Exception):
    __module__ = "openai"
    status_code = 429
    body = {"error": {"type": "insufficient_quota", "code": "insufficient_quota",
                      "message": "You exceeded your current quota, please check your plan and billing details."}}


class _AuthError(Exception):
    __module__ = "openai"
    status_code = 401
    body = {"error": {"type": "invalid_request_error", "code": "invalid_api_key"}}


def test_d6_credit_exhaustion_is_a_quota_stop_not_auth_not_timeout():
    from app.features.plan_generation.application.technical_failure import technical_failure_summary
    from app.services.generation_episode import class_for_code

    summary = technical_failure_summary(_QuotaError("quota"))
    assert summary["code"] == "PROVIDER_QUOTA_EXHAUSTED"
    assert "AI service is unavailable" in summary["message"]
    assert class_for_code("PROVIDER_QUOTA_EXHAUSTED") is not None
    assert technical_failure_summary(_AuthError("auth"))["code"] == "PROVIDER_AUTH_FAILURE"


@pytest.mark.parametrize("code, alert", [
    ("PROVIDER_QUOTA_EXHAUSTED", "PROVIDER_CREDIT_EXHAUSTED"),
    ("PROVIDER_AUTH_FAILURE", "PROVIDER_AUTH_FAILED"),
    ("PROVIDER_REQUEST_INVALID", "PROVIDER_MODEL_INVALID"),
    ("PROVIDER_NOT_CONFIGURED", "PROVIDER_NOT_CONFIGURED"),
    ("SOURCE_PERMISSION_REQUIRED", "SOURCE_PERMISSION_REQUIRED"),
])
def test_owner_non_transient_causes_stop_immediately_with_an_alert_code(code, alert):
    from app.features.plan_generation.application.operator_alert import ALERT_CODES
    from app.features.plan_generation.jobs.ai_service_wait import is_transient, stop_alert_code

    assert stop_alert_code(code) == alert and alert in ALERT_CODES
    assert not is_transient(code)


@pytest.mark.parametrize("code", ["PROVIDER_RATE_LIMIT", "PROVIDER_5XX", "PROVIDER_UNAVAILABLE",
                                  "LLM_TIMEOUT", "EVIDENCE_SOURCE_UNREACHABLE"])
def test_owner_transient_causes_still_wait_and_resume(code):
    from app.features.plan_generation.jobs.ai_service_wait import is_transient, stop_alert_code

    assert stop_alert_code(code) is None
    assert is_transient(code) or code.startswith("PROVIDER_")


def test_owner_a_quota_stopped_run_is_not_delivered_as_an_empty_draft():
    from app.features.plan_generation.policy import failure_policy as fp

    outcome = SimpleNamespace(
        disposition="TECHNICAL_FAILURE", failure="provider_unavailable", artifact=None,
        technical_failure={"code": "PROVIDER_QUOTA_EXHAUSTED"}, paid_call_failed="assess_patient_context",
    )
    # Returned untouched: the runner raises the code and the worker fails the job.
    assert dd.resolution(outcome) == fp.AWAIT_SERVICE
