"""GET /plans/jobs/{id} may read from JobRecord only what JobRecord has.

Production 2026-09-05, build 3294488 (06:54Z) to 943a79e: every job detail
read returned HTTP 500 (request_id 799180a5-9aa1-43a8-b752-58f58277599e) —
the route had gained ``patient_id=record.patient_id`` and JobRecord had no
such field. The list endpoint worked, the health probe was green, the unit
suites were green, and the doctor could not open any job. Found by a live
probe through the Explore door, not by a test.

Two guards, so this class of defect cannot pass again:
  1. the record states its patient, from the row;
  2. every ``record.<attr>`` the route source reads is a JobRecord field.
"""
from __future__ import annotations

import dataclasses
import inspect
import re
from datetime import datetime, timezone
from types import SimpleNamespace

from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import JobStatusResponse
from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.infrastructure.job_repo import _to_record


def _row(**overrides):
    base = dict(
        id="ab" * 16,
        status="needs_clinician_input",
        progress_step="clinical_context_review",
        result_json={"artifact_type": "clinical_context_assessment"},
        error_code=None,
        error_message=None,
        error_detail=None,
        failure_class=None,
        created_at=datetime(2026, 9, 5, 6, 5, tzinfo=timezone.utc),
        generation_deadline_at=None,  # migrated legacy rows retain creation-based deadline
        started_at=datetime(2026, 9, 5, 6, 5, 1, tzinfo=timezone.utc),
        completed_at=datetime(2026, 9, 5, 6, 10, tzinfo=timezone.utc),
        worker_id=None,
        last_heartbeat_at=None,
        heartbeat_at=None,
        attempt_count=1,
        stage_usage_json=None,
        request_payload={"output_language": "en", "patient_id": 181},
        edit_count=0,
        original_result_json=None,
        # A held job's own account of itself. Stored since 2026-09-07 on the
        # clinical-pause path as well as the failure path, so the ending most in
        # need of explanation can describe itself.
        failure_trace_json={
            "self_report": {
                "contract_version": "partial-self-report/1.0.0",
                "reached_stage": "assess_patient_context",
                "stage_timings_ms": {"assess_patient_context": 72964},
                "failure_stage": "clinical_context_review",
                "attempt_count": 1,
            }
        },
        patient_id=181,
        doctor_id=1,
        clinic_id=1,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_the_record_states_its_patient_from_the_row():
    record = _to_record(_row())
    assert record.patient_id == 181


def test_a_held_job_states_its_own_condition_on_the_record():
    """A clinical pause is a terminal state, and until 2026-09-07 it was the
    only ending that could not say what happened to it: the worker wrote the
    report to a log line because `mark_needs_clinician_input` took only the
    assessment, and `failure_trace` appeared nowhere in the API."""
    record = _to_record(_row())
    assert record.self_report is not None
    assert record.self_report["reached_stage"] == "assess_patient_context"
    assert record.self_report["stage_timings_ms"]["assess_patient_context"] == 72964


def test_a_row_without_the_column_does_not_break_the_read():
    """The defect this file exists for: a route reading a field the row does not
    carry turned every job detail into a 500 for 24 minutes."""
    row = _row()
    del row.failure_trace_json
    assert _to_record(row).self_report is None


def test_the_status_response_is_built_from_the_record_without_error():
    record = _to_record(_row())
    response = JobStatusResponse(
        job_id=record.job_id,
        status=record.status,
        progress_step=record.progress_step,
        patient_id=record.patient_id,
        output_language=record.output_language,
        edit_count=record.edit_count,
        has_original_result=record.has_original_result,
        result=record.result,
        error_code=record.error_code,
        failure_class=record.failure_class,
        error_message=record.error_message,
        created_at=record.created_at,
        started_at=record.started_at,
        completed_at=record.completed_at,
    )
    assert response.patient_id == 181


def test_every_record_attribute_the_route_reads_is_a_record_field():
    fields = {f.name for f in dataclasses.fields(JobRecord)}
    src = inspect.getsource(routes)
    read = set(re.findall(r"\brecord\.([a-zA-Z_][a-zA-Z0-9_]*)", src))
    missing = sorted(read - fields)
    assert not missing, f"the route reads record.{missing} and JobRecord has no such field"
