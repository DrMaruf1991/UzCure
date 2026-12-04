"""W6-3 in the assembled backend: the host readers show the patient's name the store no longer holds.

The v2 half (tests/unit/test_notices_store_no_patient_name.py) stores notices without the
name. The host readers (doctor bell, unified inbox, patient chart, patient notifications)
are host code; host-integration/w6-3-notice-readers.patch makes them resolve the name from
the row's patient_id. This file runs only where the host readers exist: the tree
host-integration/assemble.sh builds. In the v2 tree it is skipped (the readers are absent).

Proven (2026-10-05) by assembling host 6a24076 + this branch into a scratch directory and
running this file there: every reader renders the name in en, ru, uz and uz-cyrl, and
the database row holds it nowhere.
"""
from __future__ import annotations

import asyncio
import json

import pytest

inbox = pytest.importorskip("app.api.endpoints.inbox", reason="host readers absent: run in the assembled tree")
doctor_notifications = pytest.importorskip("app.api.endpoints.doctor_notifications")
patient_notifications = pytest.importorskip("app.api.endpoints.patient_notifications")
patient_chart_service = pytest.importorskip("app.services.patient_chart_service")

from app.db.database import SessionLocal  # noqa: E402
from app.models.clinic import Clinic  # noqa: E402
from app.models.notification import Notification  # noqa: E402
from app.models.patient import Patient  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.notification_identity import PatientNames  # noqa: E402
from app.services.notification_service import NotificationService  # noqa: E402

NAME = "Kamola Rashidova"
_CID, _DID, _PUID, _PID = 94031, 94031, 94032, 94031
TITLES = {
    "en": f"Patient alert: {NAME}",
    "ru": f"Тревога пациента: {NAME}",
    "uz": f"Bemor ogohlantirishi: {NAME}",
    "uz-cyrl": f"Бемор огоҳлантириши: {NAME}",
}


@pytest.fixture
def db():
    s = SessionLocal()
    s.add(Clinic(id=_CID, name="W6-3", slug="w6-3-assembled"))
    doctor = User(id=_DID, role="doctor", is_active=True, phone_verified=True)
    s.add(doctor)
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
        s.query(Notification).filter(Notification.user_id.in_([_DID, _PUID])).delete(synchronize_session=False)
        s.query(Patient).filter(Patient.id == _PID).delete()
        s.query(User).filter(User.id.in_([_DID, _PUID])).delete(synchronize_session=False)
        s.query(Clinic).filter(Clinic.id == _CID).delete()
        s.commit()
        s.close()


def _notice(db, user_id: int) -> Notification:
    # What a host emitter does: it passes the decrypted name.
    asyncio.run(NotificationService(db).send_notification(
        user_id=user_id, notification_type="patient_alert", priority="high",
        template_key="patient_alert_doctor",
        template_params={"patient_name": NAME, "alert_type": "pain_spike", "patient_id": _PID},
        push=False, skip_reason="test",
    ))
    db.expire_all()
    return db.query(Notification).filter(Notification.user_id == user_id).order_by(Notification.id.desc()).first()


def _stored_nowhere(row: Notification) -> None:
    stored = json.dumps(row.template_params) + (row.title or "") + (row.body or "")
    assert NAME not in stored, stored


def test_the_doctor_readers_name_the_patient_in_every_language(db):
    row = _notice(db, _DID)
    _stored_nowhere(row)
    for lang, title in TITLES.items():
        assert inbox._notif_to_item(row, lang, PatientNames(db)).title == title
        assert doctor_notifications._render_item_strings(row, lang, PatientNames(db))[0] == title
        chart = patient_chart_service._build_alerts(db, _PID, lang)
        assert [a.title for a in chart if a.id == row.id] == [title]


def test_the_doctor_bell_endpoint_names_the_patient(db):
    row = _notice(db, _DID)
    doctor = db.get(User, _DID)
    for lang in ("en", "ru", "uz"):
        response = doctor_notifications.get_doctor_notifications(
            filter_type=None, priority=None, notification_type=None, surface=None,
            exclude_legacy=True, limit=20, offset=0, lang=lang, group_by=None,
            current_user=doctor, db=db, _clinic_id=_CID,
        )
        response = asyncio.run(response) if asyncio.iscoroutine(response) else response
        [item] = [i for i in response.notifications if i.id == row.id]
        assert item.title == TITLES[lang]


def test_the_patient_endpoint_renders_through_the_resolver(db):
    row = _notice(db, _PUID)
    _stored_nowhere(row)
    for lang in ("en", "ru", "uz"):
        response = patient_notifications.get_patient_notifications(
            filter_type=None, limit=20, offset=0, lang=lang,
            token_data=db.get(User, _PUID), db=db, clinic_id=_CID,
        )
        [item] = [n for n in response.notifications if n.id == row.id]
        assert item.title == TITLES[lang]
