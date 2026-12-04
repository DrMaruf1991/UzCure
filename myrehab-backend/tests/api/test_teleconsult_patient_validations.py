from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.endpoints.teleconsult import (
    DOCTOR_ACTIVE_MEETING_STATUSES,
    MAX_DOCTOR_MEETINGS_PER_PATIENT,
    MAX_PENDING_BOOKINGS_PER_DOCTOR,
    MAX_PENDING_BOOKINGS_PER_PATIENT,
    _assert_completed_update_is_status_only,
    TeleconsultBookRequest,
    TeleconsultSessionUpdate,
    UPCOMING_VISIBLE_STATUSES,
)


def test_upcoming_visible_statuses_include_pending_and_scheduled() -> None:
    assert "pending" in UPCOMING_VISIBLE_STATUSES
    assert "scheduled" in UPCOMING_VISIBLE_STATUSES


def test_pending_booking_limits_are_two_for_patient_and_doctor() -> None:
    assert MAX_PENDING_BOOKINGS_PER_PATIENT == 2
    assert MAX_PENDING_BOOKINGS_PER_DOCTOR == 2


def test_doctor_active_meeting_cap_constants() -> None:
    assert MAX_DOCTOR_MEETINGS_PER_PATIENT == 5
    assert set(DOCTOR_ACTIVE_MEETING_STATUSES) == {"pending", "scheduled", "in_progress"}


def test_book_request_rejects_naive_datetime() -> None:
    naive_dt = datetime.now() + timedelta(hours=1)

    with pytest.raises(ValidationError):
        TeleconsultBookRequest(
            doctor_id=1,
            scheduled_at=naive_dt,
            duration_minutes=30,
            title="Consult",
        )


def test_book_request_rejects_past_datetime() -> None:
    past_dt = datetime.now(timezone.utc) - timedelta(minutes=1)

    with pytest.raises(ValidationError):
        TeleconsultBookRequest(
            doctor_id=1,
            scheduled_at=past_dt,
            duration_minutes=30,
        )


def test_book_request_normalizes_title_and_accepts_future_datetime() -> None:
    future_dt = datetime.now(timezone.utc) + timedelta(hours=2)

    payload = TeleconsultBookRequest(
        doctor_id=7,
        scheduled_at=future_dt,
        duration_minutes=45,
        title="  Rehab consult  ",
    )

    assert payload.title == "Rehab consult"
    assert payload.duration_minutes == 45


def test_update_request_rejects_invalid_status() -> None:
    with pytest.raises(ValidationError):
        TeleconsultSessionUpdate(status="draft")


def test_update_request_rejects_past_datetime() -> None:
    past_dt = datetime.now(timezone.utc) - timedelta(minutes=5)

    with pytest.raises(ValidationError):
        TeleconsultSessionUpdate(scheduled_at=past_dt)


def test_update_request_normalizes_title() -> None:
    payload = TeleconsultSessionUpdate(title="  Follow-up visit  ")

    assert payload.title == "Follow-up visit"


def test_completed_update_rejects_extra_fields() -> None:
    payload = TeleconsultSessionUpdate(status="completed", doctor_notes="done")

    with pytest.raises(HTTPException) as exc:
        _assert_completed_update_is_status_only(current_status="in_progress", data=payload)

    assert exc.value.status_code == 409


def test_completed_update_accepts_status_only_payload() -> None:
    payload = TeleconsultSessionUpdate(status="completed")

    _assert_completed_update_is_status_only(current_status="in_progress", data=payload)


