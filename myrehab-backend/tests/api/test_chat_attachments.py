import io
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import messages
from app.core.config import settings
from app.core.storage import upload_root
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview
from app.models.message import Message, MessageType
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.user import User
from tests.fixture_schema import create_tables, drop_tables


def _msg(**kw):
    base = dict(
        id=5,
        sender_role="patient",
        content="",
        message_type=MessageType.IMAGE,
        created_at=datetime.now(timezone.utc),
        read_at=None,
        is_deleted=False,
        edited_at=None,
        attachment_path="ab.png",
        attachment_name="knee.png",
        attachment_size=42,
        attachment_mime="image/png",
    )
    base.update(kw)
    return Message(**base)


def test_response_carries_the_attachment_by_message_id():
    body = messages._build_message_response(_msg(), SimpleNamespace(role="patient"), "Dr", "Pat")
    assert body["attachment_url"] == "/api/messages/files/5"
    assert (body["attachment_name"], body["attachment_size"], body["attachment_mime"]) == (
        "knee.png",
        42,
        "image/png",
    )
    assert body["content"] == ""


def test_text_messages_have_no_attachment_fields():
    body = messages._build_message_response(
        _msg(
            message_type=MessageType.TEXT,
            content="hi",
            attachment_path=None,
            attachment_name=None,
            attachment_size=None,
            attachment_mime=None,
        ),
        SimpleNamespace(role="patient"),
        "Dr",
        "Pat",
    )
    assert body["attachment_url"] is None


def test_captionless_attachment_previews_by_type():
    assert messages._last_message_preview(_msg()) == "[image]"


# =============================================================================
# Upload routes (Task 3) -- real SQLite, endpoint functions called directly.
# =============================================================================

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

TABLES = [
    Clinic.__table__,
    User.__table__,
    Doctor.__table__,
    DoctorReview.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    Message.__table__,
]


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "CHAT_ATTACHMENTS_ENABLED", True)
    monkeypatch.setattr("app.services.notification_router.notify", lambda *a, **kw: None)
    create_tables(engine, TABLES)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        drop_tables(engine, TABLES)


def _add(db, obj):
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj


@pytest.fixture
def notify_calls(db, monkeypatch):
    """Replace the `db` fixture's no-op `notify` with a spy that records the
    kwargs of every call, so a test can assert on what a push notification
    actually carries (see R2: the filename must never be in it)."""
    calls = []
    monkeypatch.setattr(
        "app.services.notification_router.notify",
        lambda *a, **kw: calls.append(kw),
    )
    return calls


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
PDF = b"%PDF-1.7\n" + b"\0" * 32


def _pair(db):
    clinic = _add(
        db, Clinic(name="c", slug="c", city="T", is_active=True, max_patients=9, max_doctors=9)
    )
    doctor = _add(db, User(role="doctor", is_active=True, full_name="Dr"))
    _add(db, Doctor(user_id=doctor.id, is_verified=True))
    pat_user = _add(db, User(role="patient", is_active=True, full_name="Pat"))
    patient = _add(
        db, Patient(clinic_id=clinic.id, user_id=pat_user.id, enrollment_status="active")
    )
    rel = _add(
        db,
        DoctorPatient(
            clinic_id=clinic.id,
            doctor_id=doctor.id,
            patient_id=patient.id,
            role="primary",
            status="active",
        ),
    )
    return clinic, doctor, pat_user, patient, rel


def test_patient_sends_a_captionless_image(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)

    body = messages.send_file_to_doctor(
        background_tasks=BackgroundTasks(),
        file=UploadFile(file=io.BytesIO(PNG), filename="knee.png"),
        caption=None,
        doctor_id=None,
        current_user=pat_user,
        db=db,
        clinic_id=clinic.id,
    )

    stored = db.query(Message).one()
    assert stored.message_type == MessageType.IMAGE and stored.content == ""
    assert body.attachment_url == f"/api/messages/files/{stored.id}"


def test_doctor_sends_a_document_with_a_caption(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)

    body = messages.send_file_to_patient(
        background_tasks=BackgroundTasks(),
        patient_id=patient.id,
        file=UploadFile(file=io.BytesIO(PDF), filename="plan.pdf"),
        caption="Your plan",
        current_user=doctor,
        db=db,
        clinic_id=clinic.id,
    )

    assert body.content == "Your plan" and body.attachment_mime == "application/pdf"


def test_uploads_are_off_until_enabled(db, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_ATTACHMENTS_ENABLED", False)
    clinic, doctor, pat_user, patient, rel = _pair(db)
    with pytest.raises(HTTPException) as exc:
        messages.send_file_to_doctor(
            background_tasks=BackgroundTasks(),
            file=UploadFile(file=io.BytesIO(PNG), filename="a.png"),
            caption=None,
            doctor_id=None,
            current_user=pat_user,
            db=db,
            clinic_id=clinic.id,
        )
    assert exc.value.status_code == 404


def test_uploads_to_patient_are_off_until_enabled(db, monkeypatch):
    """R4: the mirror of the above on the doctor->patient route. Removing
    `_require_attachments_enabled()` from `send_file_to_patient` alone must
    also break this."""
    monkeypatch.setattr(settings, "CHAT_ATTACHMENTS_ENABLED", False)
    clinic, doctor, pat_user, patient, rel = _pair(db)
    with pytest.raises(HTTPException) as exc:
        messages.send_file_to_patient(
            background_tasks=BackgroundTasks(),
            patient_id=patient.id,
            file=UploadFile(file=io.BytesIO(PDF), filename="plan.pdf"),
            caption=None,
            current_user=doctor,
            db=db,
            clinic_id=clinic.id,
        )
    assert exc.value.status_code == 404


# =============================================================================
# R2: a push notification must never carry the attachment's original filename.
# =============================================================================


@pytest.mark.parametrize(
    "as_patient, caption",
    [
        (True, None),
        (True, "Here is the scan"),
        (False, None),
        (False, "Your plan is ready"),
    ],
)
def test_notification_never_carries_the_attachment_filename(db, notify_calls, as_patient, caption):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    filename = "MRI_left_knee.png" if as_patient else "MRI_left_knee.pdf"
    payload = PNG if as_patient else PDF

    if as_patient:
        messages.send_file_to_doctor(
            background_tasks=BackgroundTasks(),
            file=UploadFile(file=io.BytesIO(payload), filename=filename),
            caption=caption,
            doctor_id=None,
            current_user=pat_user,
            db=db,
            clinic_id=clinic.id,
        )
    else:
        messages.send_file_to_patient(
            background_tasks=BackgroundTasks(),
            patient_id=patient.id,
            file=UploadFile(file=io.BytesIO(payload), filename=filename),
            caption=caption,
            current_user=doctor,
            db=db,
            clinic_id=clinic.id,
        )

    assert len(notify_calls) == 1
    call = notify_calls[0]
    assert "MRI_left_knee" not in call["title"]
    assert "MRI_left_knee" not in call["body"]
    kind = "image" if as_patient else "file"
    expected_body = caption if caption else messages._ATTACHMENT_PUSH_LABEL[kind]
    assert call["body"] == expected_body


# =============================================================================
# R3: clinic and assignment scoping on the doctor->patient route.
# =============================================================================


def test_doctor_gets_404_for_a_patient_in_a_different_clinic(db):
    """The assignment is real, but scoped to clinic_b; the doctor is asking
    under clinic_a. If `clinic_id=clinic_id` were ever dropped from
    `_relation_for_doctor`'s `active_assignment_filter(...)` call, the
    doctor_id/patient_id match alone would find this row and this test would
    fail (no HTTPException raised)."""
    clinic_a = _add(
        db, Clinic(name="a", slug="a", city="T", is_active=True, max_patients=9, max_doctors=9)
    )
    clinic_b = _add(
        db, Clinic(name="b", slug="b", city="T", is_active=True, max_patients=9, max_doctors=9)
    )
    doctor = _add(db, User(role="doctor", is_active=True, full_name="Dr"))
    _add(db, Doctor(user_id=doctor.id, is_verified=True))
    pat_user = _add(db, User(role="patient", is_active=True, full_name="Pat"))
    patient = _add(
        db, Patient(clinic_id=clinic_b.id, user_id=pat_user.id, enrollment_status="active")
    )
    _add(
        db,
        DoctorPatient(
            clinic_id=clinic_b.id,
            doctor_id=doctor.id,
            patient_id=patient.id,
            role="primary",
            status="active",
        ),
    )

    with pytest.raises(HTTPException) as exc:
        messages.send_file_to_patient(
            background_tasks=BackgroundTasks(),
            patient_id=patient.id,
            file=UploadFile(file=io.BytesIO(PDF), filename="plan.pdf"),
            caption=None,
            current_user=doctor,
            db=db,
            clinic_id=clinic_a.id,
        )
    assert exc.value.status_code == 404


def test_doctor_gets_404_for_a_patient_not_assigned_to_them(db):
    """Same clinic, real patient, but no DoctorPatient row links this doctor
    to this patient -- a different doctor holds the assignment. If
    `doctor_id=doctor_id` were ever dropped from the filter, patient_id +
    clinic_id alone would find the other doctor's row and this test would
    fail."""
    clinic, assigned_doctor, pat_user, patient, rel = _pair(db)
    other_doctor = _add(db, User(role="doctor", is_active=True, full_name="Dr2"))
    _add(db, Doctor(user_id=other_doctor.id, is_verified=True))

    with pytest.raises(HTTPException) as exc:
        messages.send_file_to_patient(
            background_tasks=BackgroundTasks(),
            patient_id=patient.id,
            file=UploadFile(file=io.BytesIO(PDF), filename="plan.pdf"),
            caption=None,
            current_user=other_doctor,
            db=db,
            clinic_id=clinic.id,
        )
    assert exc.value.status_code == 404


# =============================================================================
# Task 4: download by message id.
# =============================================================================


def _sent_image(db, clinic, pat_user):
    return messages.send_file_to_doctor(
        background_tasks=BackgroundTasks(),
        file=UploadFile(file=io.BytesIO(PNG), filename="knee.png"),
        caption=None,
        doctor_id=None,
        current_user=pat_user,
        db=db,
        clinic_id=clinic.id,
    )


def test_both_participants_can_download(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)

    for user in (pat_user, doctor):
        response = messages.get_message_file(
            message_id=sent.id, current_user=user, db=db, clinic_id=clinic.id
        )
        assert Path(response.path).read_bytes() == PNG
        assert response.media_type == "image/png"


def test_download_is_never_cacheable(db):
    # PHI leaving this route must not be storable by a shared/browser cache --
    # FileResponse hands out Last-Modified/ETag with no Cache-Control of its
    # own, and this path (it carries {message_id}) isn't one the security
    # headers middleware's exact-path _NO_STORE_PATHS can match.
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)

    response = messages.get_message_file(
        message_id=sent.id, current_user=pat_user, db=db, clinic_id=clinic.id
    )
    assert response.headers["cache-control"] == "private, no-store, max-age=0, must-revalidate"


def test_an_outsider_gets_404(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    stranger = _add(db, User(role="patient", is_active=True))

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=stranger, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_an_ended_assignment_closes_the_file(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    rel.status = "completed"
    rel.episode_ended_at = datetime.now(timezone.utc)
    db.commit()

    with pytest.raises(HTTPException):
        messages.get_message_file(
            message_id=sent.id, current_user=doctor, db=db, clinic_id=clinic.id
        )


def test_a_doctor_not_assigned_gets_404(db):
    """The doctor arm of the authorization check, mirroring the upload-side
    R3 test at test_doctor_gets_404_for_a_patient_not_assigned_to_them: a
    genuine, VERIFIED doctor who simply isn't `rel.doctor_id` for this
    assignment must not download the file. Without `rel.doctor_id ==
    current_user.id` actually gating `allowed`, any verified doctor in the
    clinic could read any other doctor's patient conversation."""
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    other_doctor = _add(db, User(role="doctor", is_active=True, full_name="Dr2"))
    _add(db, Doctor(user_id=other_doctor.id, is_verified=True))

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=other_doctor, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_an_unverified_doctor_gets_404_not_403(db):
    """ensure_verified_doctor raises 403 internally, but this route must
    never let that escape: every other refusal here is 404 (a non-
    participant, an ended assignment, a deleted message, a missing file), so
    a 403 specifically for an unverified DOCTOR who IS the assigned doctor
    would still distinguish a real, live message id from a guess. The
    verification failure must fold into the same `allowed = False` -> 404,
    not bypass the check."""
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    doctor_row = db.query(Doctor).filter(Doctor.user_id == doctor.id).one()
    doctor_row.is_verified = False
    db.commit()

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=doctor, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_downloads_are_off_until_enabled(db, monkeypatch):
    """R4's mirror for the download side: the `db` fixture pins
    CHAT_ATTACHMENTS_ENABLED True and no other download test toggles it, so
    this is the one attachment operation whose flag was unpinned. Send while
    the flag is on (sending is itself flag-gated), then flip it off before
    downloading."""
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    monkeypatch.setattr(settings, "CHAT_ATTACHMENTS_ENABLED", False)

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=pat_user, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_a_deleted_message_gets_404(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    msg = db.query(Message).filter(Message.id == sent.id).one()
    msg.is_deleted = True
    db.commit()

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=pat_user, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_a_missing_file_gets_404_not_500(db):
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    msg = db.query(Message).filter(Message.id == sent.id).one()
    stored_path = upload_root() / "chat" / str(rel.id) / msg.attachment_path
    stored_path.unlink()

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=pat_user, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404


def test_a_path_escaping_the_upload_root_gets_404(db, tmp_path_factory):
    """R5: attachment_path is untrusted DB data -- `save_attachment` is its
    only writer today and always generates a bare `uuid4().hex + ext`, but
    the column itself enforces nothing. A value that escapes the upload root
    (an absolute path elsewhere on disk) must not turn this route into
    arbitrary-file-read for an authenticated participant."""
    clinic, doctor, pat_user, patient, rel = _pair(db)
    sent = _sent_image(db, clinic, pat_user)
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_bytes(b"top secret")
    msg = db.query(Message).filter(Message.id == sent.id).one()
    msg.attachment_path = str(outside)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        messages.get_message_file(
            message_id=sent.id, current_user=pat_user, db=db, clinic_id=clinic.id
        )
    assert exc.value.status_code == 404
