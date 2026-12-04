"""Plan v2 API DTO tests (Step 81)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.features.plan_generation.api.schemas import (
    GeneratePlanRequestDTO,
    JobEnqueuedResponse,
    JobStatusResponse,
)

HISTORY = "Sixty-eight year old man eight weeks after right total knee arthroplasty, walking with a cane, pain three of ten, cleared for progressive strengthening by his surgeon."


# ──────────────────────────────────────────────────────────────────────────
# GeneratePlanRequestDTO
# ──────────────────────────────────────────────────────────────────────────


def test_minimal_request():
    dto = GeneratePlanRequestDTO(case_history_text=HISTORY)
    assert dto.patient_id is None
    assert dto.clinician_override is False


def test_extra_field_forbidden():
    with pytest.raises(ValidationError):
        GeneratePlanRequestDTO(
            case_history_text=HISTORY, foo="bar"  # type: ignore[call-arg]
        )


def test_case_history_too_short():
    with pytest.raises(ValidationError):
        GeneratePlanRequestDTO(case_history_text="short")


def test_long_case_history_is_preserved_for_measured_context_handling():
    """Up to 900 words the history is kept byte-for-byte; beyond it the doctor
    is told to shorten it. It is never truncated (owner's rule, 2026-09-29)."""
    source = " ".join(["arthroplasty"] * 900)
    assert GeneratePlanRequestDTO(case_history_text=source).case_history_text == source
    with pytest.raises(ValidationError, match="CASE_HISTORY_TOO_LONG"):
        GeneratePlanRequestDTO(case_history_text=source + " extra")


@pytest.mark.parametrize(
    "lang",
    ["english", "russian", "uzbek", "en", "ru", "uz"],
)
def test_output_language_accepted_aliases(lang):
    dto = GeneratePlanRequestDTO(case_history_text=HISTORY, output_language=lang)
    assert dto.output_language == lang


def test_invalid_output_language_rejected():
    with pytest.raises(ValidationError):
        GeneratePlanRequestDTO(case_history_text=HISTORY, output_language="french")


def test_invalid_gender_rejected():
    with pytest.raises(ValidationError):
        GeneratePlanRequestDTO(
            case_history_text=HISTORY, patient_gender="other"  # type: ignore[arg-type]
        )


# ──────────────────────────────────────────────────────────────────────────
# Response DTOs
# ──────────────────────────────────────────────────────────────────────────


def test_job_enqueued_response_status_locked():
    res = JobEnqueuedResponse(job_id="abc", status="queued")
    assert res.status == "queued"
    with pytest.raises(ValidationError):
        JobEnqueuedResponse(job_id="abc", status="weird")  # type: ignore[arg-type]


def test_job_status_response_full():
    res = JobStatusResponse(
        job_id="abc",
        status="succeeded",
        progress_step="done",
        result={"phases": []},
        error_code=None,
        error_message=None,
        created_at="2026-05-05T00:00:00",
        started_at="2026-05-05T00:00:01",
        completed_at="2026-05-05T00:00:42",
    )
    assert res.status == "succeeded"
    assert res.result == {"phases": []}


def test_job_status_response_status_locked():
    with pytest.raises(ValidationError):
        JobStatusResponse(
            job_id="abc",
            status="weird",  # type: ignore[arg-type]
            progress_step="x",
            created_at="2026-05-05",
        )


@pytest.mark.parametrize(
    "verdict",
    ["proceed", "caution", "contraindicated", "insufficient_information", "evidence_unavailable"],
)
def test_job_status_response_carries_every_verdict_including_abstentions(verdict):
    """Root fix: the job status response MUST carry the fail-closed abstentions
    (contraindicated / insufficient_information / evidence_unavailable) verbatim.
    The prior proceed|caution Literal forced the route to collapse an emergency
    abstention to 'caution' — downgrading a stop to a mild caution in the doctor's
    inbox badge and status."""
    res = JobStatusResponse(
        job_id="abc",
        status="succeeded",
        progress_step="done",
        verdict=verdict,  # type: ignore[arg-type]
        created_at="2026-05-05T00:00:00",
    )
    assert res.verdict == verdict
