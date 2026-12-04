"""The job status must say what language the plan body is written in.

Measured live on uzcure.com: a clinician reading the Uzbek-Cyrillic interface
opened a finished plan and got 9,683 Latin characters inside it, unlabelled.
The plan was correct — it was written in the patient's language, which is what
it is for — but nothing on the screen said so, so the mix read as a defect.

The client could not say so either, because it had no way to know:
`output_language` was resolved at submission, stored on the job, echoed by
approve, and then omitted from every status read. This holds the thread from
the stored payload through to the HTTP response.

Translating clinical content to match the reader's interface is NOT the fix and
is not what this enables — a rehabilitation plan is a clinical artifact in the
patient's language. Naming its language is.
"""

from __future__ import annotations
from datetime import datetime, timezone

from app.features.plan_generation.api.schemas import JobStatusResponse
from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.infrastructure.job_repo import _to_record


class _Row:
    """The columns _to_record reads, nothing more."""

    def __init__(self, request_payload):
        self.id = "job-1"
        self.status = "succeeded"
        self.progress_step = "done"
        self.result_json = {"verdict": "proceed"}
        self.error_code = None
        self.error_message = None
        self.error_detail = None
        self.failure_class = None
        self.created_at = datetime.now(timezone.utc)
        self.generation_deadline_at = None
        self.started_at = None
        self.completed_at = None
        self.heartbeat_at = None
        self.worker_id = None
        self.attempt_count = 1
        # RC-46: per-stage attribution the mapper now reads.
        self.stage_usage_json = None
        # v1085 columns: _to_record reads both.
        self.edit_count = 0
        self.original_result_json = None
        self.request_payload = request_payload


def test_the_stored_plan_language_reaches_the_record():
    record = _to_record(_Row({"output_language": "uz", "patient_id": 7}))
    assert record.output_language == "uz"


def test_a_job_without_a_stored_language_reports_none_not_a_guess():
    """Fail closed: absent is absent. A default of "en" would have the screen
    assert a language the job never resolved."""
    assert _to_record(_Row({})).output_language is None
    assert _to_record(_Row(None)).output_language is None


def test_an_empty_string_is_not_reported_as_a_language():
    assert _to_record(_Row({"output_language": ""})).output_language is None


def test_the_response_schema_carries_it():
    response = JobStatusResponse(
        job_id="job-1",
        status="succeeded",
        progress_step="done",
        created_at="2026-08-23T00:00:00+00:00",
        output_language="uz",
    )
    assert response.output_language == "uz"
    assert "output_language" in response.model_dump()


def test_it_stays_optional_so_older_jobs_still_serialize():
    """Jobs submitted before this field existed must still read back."""
    response = JobStatusResponse(
        job_id="job-0",
        status="running",
        progress_step="llm_call",
        created_at="2026-08-23T00:00:00+00:00",
    )
    assert response.output_language is None


def test_the_record_default_is_none():
    record = JobRecord(
        job_id="j",
        status="queued",
        progress_step="",
        result=None,
        error_code=None,
        error_message=None,
        created_at="",
        started_at=None,
        completed_at=None,
    )
    assert record.output_language is None
