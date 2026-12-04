"""W6-3: a notice is stored without the patient's name and shows it to whoever reads it.

80 templates interpolate {patient_name}; host emitters pass the decrypted name and the
writers stored it in plaintext (notifications.template_params/title/body, the coalesce and
digest queues). Now every writer stores the patient by id only, the durable English text
carries the generic label, and a reader's render resolves the name from patient_id in all
four languages. The host readers' half is host-integration/w6-3-notice-readers.patch,
proven in the assembled tree by tests/integration/test_w6_3_assembled_notice_readers.py.
"""
from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal
from app.models.clinic import Clinic
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_identity import PatientNames, structural
from app.services.notification_router import NotificationEvent
from app.services.notification_service import NotificationService
from app.services.notification_templates import render

NAME = "Kamola Rashidova"
_CID, _DID, _PUID, _PID = 93031, 93031, 93032, 93031


@pytest.fixture
def db():
    s = SessionLocal()
    s.add(Clinic(id=_CID, name="W6-3", slug="w6-3"))
    s.add(User(id=_DID, role="doctor", is_active=True, phone_verified=True))
    patient_user = User(id=_PUID, role="patient", is_active=True, phone_verified=True)
    patient_user.full_name = NAME
    s.add(patient_user)
    s.flush()
    s.add(Patient(id=_PID, clinic_id=_CID, user_id=_PUID))
    s.commit()
    try:
        yield s
    finally:
        s.rollback()
        s.query(Notification).filter(Notification.user_id == _DID).delete()
        s.query(Patient).filter(Patient.id == _PID).delete()
        s.query(User).filter(User.id.in_([_DID, _PUID])).delete()
        s.query(Clinic).filter(Clinic.id == _CID).delete()
        s.commit()
        s.close()


def _send(db, params, patient_id=None):
    asyncio.run(NotificationService(db).send_notification(
        user_id=_DID, notification_type="alert", priority="high",
        template_key="patient_alert_doctor", template_params=params,
        push=False, skip_reason="test", patient_id=patient_id,
    ))
    db.expire_all()
    return db.query(Notification).filter(Notification.user_id == _DID).order_by(Notification.id.desc()).first()


def test_the_stored_notice_holds_no_name_and_every_language_shows_it(db):
    row = _send(db, {"patient_name": NAME, "alert_type": "pain_spike", "patient_id": _PID})
    assert "patient_name" not in row.template_params
    assert NAME not in (row.title or "") and NAME not in (row.body or "")
    assert row.title == "Patient alert: Patient"
    assert row.patient_id == _PID  # taken from the params when the caller gave none

    names = PatientNames(db)
    expected = {
        "en": f"Patient alert: {NAME}",
        "ru": f"Тревога пациента: {NAME}",
        "uz": f"Bemor ogohlantirishi: {NAME}",
        "uz-cyrl": f"Бемор огоҳлантириши: {NAME}",
    }
    for lang, title in expected.items():
        shown, _ = render(row.template_key, lang, names.params(row.template_params, row.patient_id, lang))
        assert shown == title, (lang, shown)


def test_a_patient_the_reader_cannot_name_shows_the_label_never_a_token(db):
    row = _send(db, {"patient_name": NAME, "alert_type": "pain_spike"})
    assert row.patient_id is None and "patient_name" not in row.template_params
    names = PatientNames(db)
    for lang, label in {"en": "Patient", "ru": "Пациент", "uz": "Bemor", "uz-cyrl": "Бемор"}.items():
        shown, _ = render(row.template_key, lang, names.params(row.template_params, row.patient_id, lang))
        assert shown.endswith(": " + label) and "{" not in shown, (lang, shown)


def test_a_legacy_row_with_a_stored_name_is_shown_with_the_current_name(db):
    names = PatientNames(db)
    params = names.params({"patient_name": "Old Name", "patient_id": _PID}, None, "en")
    assert params["patient_name"] == NAME


def test_router_events_never_carry_the_name():
    event = NotificationEvent(
        event_type="patient_alert", patient_id=_PID,
        template_key="patient_alert_doctor", template_params={"patient_name": NAME, "alert_type": "x"},
    )
    assert "patient_name" not in event.template_params
    assert event.patient_id == _PID
    assert structural({"patient_name": NAME, "patient_id": "17"}) == ({"patient_id": "17"}, 17)
