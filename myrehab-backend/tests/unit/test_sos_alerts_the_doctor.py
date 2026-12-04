"""S4: an SOS ("something wrong") raises a critical `patient_alert` notice to every
actively assigned doctor, and every press notifies.

Before the fix the endpoint only staged an ALERT chat message: no notice, no Today
item, no escalation clock, and `alert_sent` reported the message, not a notice.

Same harness as `test_checkin_notice_outcome_is_durable`: real router, real
templates, real ORM.
"""

from __future__ import annotations

from app.models.doctor_patient import DoctorPatient
from app.models.message import Message, MessageType
from app.models.notification import Notification, NotificationPreference
from app.models.user import User
from app.services.doctor_today import build_doctor_today
from app.services.notification_service import NotificationService, PushOutcome
from tests.unit.test_checkin_notice_outcome_is_durable import _schema, world  # noqa: F401


def sos(world, description="Knee is swollen and hot."):
    response = world.client.post("/api/checkin/something-wrong", json={"description": description})
    assert response.status_code == 200, response.text
    return response.json()


def test_sos_creates_a_critical_notice_for_the_assigned_doctor(world):
    world.assign()

    body = sos(world)

    assert body["alert_sent"] is True
    [notice] = world.notices("patient_alert")
    assert notice.priority == "critical"
    assert notice.user_id == world.doctor.id
    assert notice.patient_id == world.patient.id
    assert notice.escalation_deadline_at is not None
    assert notice.template_params["kind"] == "patient_concern"
    assert notice.body == "Patient-reported concern: Knee is swollen and hot. Review the chart."
    alerts = world.db.query(Message).filter(
        Message.sender_id == world.patient.user_id, Message.message_type == MessageType.ALERT
    ).all()
    assert len(alerts) == 1


def test_each_sos_press_notifies(world):
    world.assign()

    sos(world, "First")
    sos(world, "First")

    assert len(world.notices("patient_alert")) == 2


def test_sos_notifies_every_assigned_doctor(world):
    world.assign()
    second = User(role="doctor", is_active=True)
    world.db.add(second)
    world.db.commit()
    world.db.add(DoctorPatient(doctor_id=second.id, patient_id=world.patient.id,
                               clinic_id=world.clinic.id, status="active"))
    world.db.commit()

    assert sos(world)["alert_sent"] is True

    rows = world.db.query(Notification).filter(
        Notification.patient_id == world.patient.id, Notification.notification_type == "patient_alert"
    ).all()
    assert sorted(n.user_id for n in rows) == sorted([world.doctor.id, second.id])


def test_sos_appears_in_doctor_today_needs_action(world):
    world.assign()

    sos(world)

    today = build_doctor_today(world.db, doctor_user_id=world.doctor.id, clinic_id=world.clinic.id,
                               patient_ids=[world.patient.id])
    assert any(item["event_type"] == "patient_alert" for item in today["blocks"]["needs_action"])


def _second_doctor(world):
    second = User(role="doctor", is_active=True)
    world.db.add(second)
    world.db.commit()
    world.db.add(DoctorPatient(doctor_id=second.id, patient_id=world.patient.id,
                               clinic_id=world.clinic.id, status="active"))
    for doctor_id in (world.doctor.id, second.id):
        world.db.add(NotificationPreference(user_id=doctor_id, push_enabled=True,
                                            push_token=f"sos-token-{doctor_id}"))
    world.db.commit()
    return second


def test_sos_pushes_every_assigned_doctor_after_the_commit(world, monkeypatch):
    world.assign()
    second = _second_doctor(world)
    sent = []

    async def provider(self, token, title, body, data=None):
        sent.append(token)
        return PushOutcome(True, "fcm")

    monkeypatch.setattr(NotificationService, "_send_fcm", provider)

    assert sos(world)["alert_sent"] is True

    assert sorted(sent) == sorted([f"sos-token-{world.doctor.id}", f"sos-token-{second.id}"])
    world.db.expire_all()
    rows = world.db.query(Notification).filter(
        Notification.patient_id == world.patient.id, Notification.notification_type == "patient_alert"
    ).all()
    assert {n.delivery_state for n in rows} == {"sent"}


def test_a_failed_push_still_reports_the_persisted_notice(world, monkeypatch):
    world.assign()
    _second_doctor(world)

    async def provider(self, token, title, body, data=None):
        raise RuntimeError("provider down")

    monkeypatch.setattr(NotificationService, "_send_fcm", provider)

    assert sos(world)["alert_sent"] is True
    [notice] = world.notices("patient_alert")
    assert notice.escalation_deadline_at is not None


def test_sos_without_assignment_reports_not_sent(world):
    body = sos(world)

    assert body["alert_sent"] is False
    assert world.notices("patient_alert") == []
