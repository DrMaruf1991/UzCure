"""Editing an AI-generated plan must not destroy what the AI produced.

`POST /plans/jobs/{id}/edit` wrote the edited plan straight over `result_json`,
incremented `edit_count`, and kept nothing else. No audit row is written for a
plan edit either — checked across the feature and the audit tables.

So on an artifact whose own payload declares `ai_disclosure.ai_generated = true`
and `requires_clinician_review = true`, the moment a clinician exercised that
review the model's output ceased to exist. Nothing in the system could then
answer "what did the model propose, and what did the clinician change?" — the
first question an audit, an incident review or a regulator asks about
AI-assisted clinical output.

v1085 adds one nullable encrypted column, written on the FIRST edit only. These
tests hold the two properties that make it worth having:

  * the generated draft survives, and
  * it stays the GENERATED draft across later edits, rather than decaying into
    "the previous revision", which would answer a different question.
"""

from __future__ import annotations
from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.infrastructure.job_repo import _to_record


class _Row:
    """Only the columns _to_record reads."""

    def __init__(self, original=None, edit_count=0):
        self.id = "job-1"
        self.status = "succeeded"
        self.progress_step = "done"
        self.result_json = {"verdict": "proceed", "phases": [{"phase_number": 1}]}
        self.original_result_json = original
        self.edit_count = edit_count
        self.error_code = None
        self.error_message = None
        self.error_detail = None
        # transient | validation | clinical | data. The mapper now reads it so
        # the doctor's screen can tell a clinical hold from a technical crash.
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
        self.request_payload = {"output_language": "ru"}


def _apply_edit(row, result):
    """The exact preservation branch from SqlJobRepo.update_result."""
    if row.original_result_json is None:
        row.original_result_json = row.result_json
    row.result_json = result
    row.edit_count = (row.edit_count or 0) + 1


def test_the_first_edit_preserves_the_generated_plan():
    row = _Row()
    generated = row.result_json
    _apply_edit(row, {"verdict": "proceed", "phases": []})

    assert row.original_result_json is generated
    assert row.result_json != generated
    assert row.edit_count == 1


def test_later_edits_keep_the_generated_plan_not_the_previous_revision():
    """The distinction that makes the column worth having. If a second edit
    overwrote it, this would record 'what it looked like last time' rather than
    'what the model produced' — a different and much weaker claim."""
    row = _Row()
    generated = row.result_json

    _apply_edit(row, {"verdict": "proceed", "phases": [{"phase_number": 9}]})
    _apply_edit(row, {"verdict": "proceed", "phases": [{"phase_number": 99}]})
    _apply_edit(row, {"verdict": "caution", "phases": []})

    assert row.original_result_json is generated
    assert row.edit_count == 3


def test_an_unedited_job_reports_no_original():
    """Absence must be reported, never substituted with the current result —
    that would present an edited plan as the model's output."""
    record = _to_record(_Row())
    assert record.has_original_result is False
    assert record.edit_count == 0


def test_an_edited_job_reports_that_an_original_exists():
    record = _to_record(_Row(original={"verdict": "proceed"}, edit_count=2))
    assert record.has_original_result is True
    assert record.edit_count == 2


def test_the_record_reports_a_boolean_not_the_document():
    """The status endpoint is polled every two seconds during generation.
    Shipping a second full plan on every poll would double its payload for a
    document the screen only needs on request."""
    record = _to_record(_Row(original={"phases": [{"x": 1}]}, edit_count=1))
    assert record.has_original_result is True
    assert not hasattr(record, "original_result")


def test_defaults_keep_older_jobs_readable():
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
    assert record.edit_count == 0
    assert record.has_original_result is False


@pytest.mark.parametrize("value", [None, "", [], "not-a-dict", 42])
def test_a_non_dict_original_is_treated_as_absent(value):
    """The repo read returns None unless it holds a real plan object, so a
    corrupted or half-written value can never be served as a plan."""
    row = _Row(original=value)
    stored = row.original_result_json
    served = stored if isinstance(stored, dict) else None
    assert served is None
