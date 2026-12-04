"""GET /api/mdt/sessions/{id}/patient-record: the whole record, for participants only."""

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the chart's tables and the audit chain are PostgreSQL-only here",
    ),
]

from app.api.endpoints import mdt_coordination
from app.db.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.clinical_document import ClinicalDocument
from app.models.mdt_coordination import MdtCaseAccessRequest, MdtCaseInvitation
from app.models.notification import Notification
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.patient_vital_sign import PatientVitalSign
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from tests.api.mdt_record_world import build_world, make_client


@pytest.fixture
def world():
    db = SessionLocal()
    try:
        w = build_world(db)
        now = datetime.now(timezone.utc)
        plan = RehabPlan(patient_id=w.patient, clinic_id=w.clinic, doctor_id=w.owner, diagnosis="Post-stroke",
                         diagnosis_hash="h" * 64, status="active", duration_weeks=6)
        db.add(plan)
        db.flush()
        db.add_all([
            PlanExercise(plan_id=plan.id, clinic_id=w.clinic, exercise_id="neuro_gait_001",
                         exercise_name="Supervised walking", sets=1, reps=1, duration_minutes=10,
                         frequency="daily", days_per_week=7, is_active=True),
            PatientLabResult(patient_id=w.patient, test_name="creatinine", value=Decimal("83"), unit="umol/L",
                             is_current=True, collected_at=now),
            PatientLabResult(patient_id=w.other_patient, test_name="potassium", value=Decimal("4.1"),
                             unit="mmol/L", is_current=True, collected_at=now),
            PatientVitalSign(patient_id=w.patient, recorded_by=w.owner, heart_rate=72),
            ClinicalDocument(patient_id=w.patient, clinic_id=w.clinic, uploaded_by_user_id=w.owner,
                             document_kind="lab", original_filename="blood.txt", content_type="text/plain",
                             file_size_bytes=15, sha256="a" * 64, extraction_method="text",
                             extracted_text="Haemoglobin 136"),
            PatientMedication(patient_id=w.patient, clinic_id=w.clinic, drug_name="Baclofen",
                              medication_name="Baclofen", dose="10 mg", frequency="twice daily", is_active=True),
        ])
        db.commit()
        return w
    finally:
        db.close()


@pytest.fixture
def client():
    return make_client()


def _record(client, world):
    return client.get(f"/api/mdt/sessions/{world.session}/patient-record")


def _phi_reads():
    db = SessionLocal()
    try:
        return [(r.actor_id, r.resource_id) for r in
                db.query(AuditLog).filter(AuditLog.event_type == "phi.read.mdt_patient_record")]
    finally:
        db.close()


def test_the_owner_reads_every_section_of_this_patients_record_only(client, world):
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    body = _record(client, world).json()

    assert body["available"] is True
    assert body["patient"]["name"] == "Aziz Karimov"
    assert [m["drug_name"] for m in body["chart"]["medications"]] == ["Baclofen"]
    assert [e["name"] for e in body["plan"]["exercises"]] == ["Supervised walking"]
    assert [lab["test_name"] for lab in body["labs"]] == ["creatinine"]
    assert [v["heart_rate"] for v in body["vitals"]] == [72]
    assert [(d["kind"], d["filename"], d["text"]) for d in body["documents"]] == [("lab", "blood.txt", "Haemoglobin 136")]


def test_an_outside_doctor_reads_it_through_the_patients_clinic(client, world, monkeypatch):
    pinned = []
    real = mdt_coordination.origin_clinic_read

    def spy(clinic_id, **kwargs):
        pinned.append(clinic_id)
        return real(clinic_id, **kwargs)

    monkeypatch.setattr(mdt_coordination, "origin_clinic_read", spy)
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")
    body = _record(client, world).json()

    assert body["available"] is True and body["patient"]["name"] == "Aziz Karimov"
    assert pinned == [world.clinic]


def test_a_withheld_record_says_why_and_logs_no_read(client, world):
    db = SessionLocal()
    db.get(MdtCaseAccessRequest, world.approval).approved_scope = "limited_clinical_packet"
    db.commit()
    db.close()
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")

    assert _record(client, world).json() == {"available": False, "reason": "outside_access_limited"}
    assert _phi_reads() == []


def test_a_full_read_logs_one_phi_read_naming_the_doctor_and_patient(client, world):
    client.as_doctor(world.colleague, world.clinic, "Dr Colleague")
    _record(client, world)
    assert _phi_reads() == [(world.colleague, str(world.patient))]


def test_a_doctor_outside_the_case_is_refused(client, world):
    client.as_doctor(world.stranger, world.clinic, "Dr Stranger")
    assert _record(client, world).status_code == 403


def test_an_invitation_not_yet_accepted_opens_nothing(client, world):
    db = SessionLocal()
    db.add(MdtCaseInvitation(session_id=world.session, invited_user_id=world.stranger, invited_by=world.owner,
                             status="delivered", channel="in_app"))
    db.commit()
    db.close()
    client.as_doctor(world.stranger, world.clinic, "Dr Stranger")
    assert _record(client, world).status_code == 403


def test_a_revoked_invitation_loses_the_record(client, world):
    db = SessionLocal()
    invitation = db.query(MdtCaseInvitation).filter_by(session_id=world.session, invited_user_id=world.outside).one()
    invitation.revoked_at = datetime.now(timezone.utc)
    db.commit()
    db.close()
    client.as_doctor(world.outside, world.outside_clinic, "Dr Outside")
    assert _record(client, world).status_code == 403


def test_an_unknown_case_is_404(client, world):
    client.as_doctor(world.owner, world.clinic, "Dr Owner")
    assert client.get("/api/mdt/sessions/999999/patient-record").status_code == 404


def test_alerts_are_read_outside_recipient_scoping(client, world, monkeypatch):
    """Under RLS a notification is visible only to its recipient, so a colleague reading the
    record through the recipient-scoped session saw "no alerts" for a patient who had one.
    The record reads alerts through the trusted patient read (review, Important 1)."""
    used = []
    real = mdt_coordination.trusted_patient_read

    def spy(**kwargs):
        used.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(mdt_coordination, "trusted_patient_read", spy)
    db = SessionLocal()
    db.add(Notification(user_id=world.owner, patient_id=world.patient, title="Missed three sessions",
                        body="The patient missed three sessions.", notification_type="adherence_alert",
                        priority="high", template_params={"patient_id": world.patient}, is_resolved=False))
    db.commit()
    db.close()
    client.as_doctor(world.colleague, world.clinic, "Dr Colleague")
    body = _record(client, world).json()

    assert len(used) == 1
    assert [a["title"] for a in body["chart"]["alerts"]] == ["Missed three sessions"]


def test_the_trusted_patient_read_clears_tenant_and_recipient_scope():
    from sqlalchemy import text

    from app.db.cross_clinic_read import trusted_patient_read

    with trusted_patient_read(audit_context="test") as session:
        row = session.execute(text(
            "select current_setting('app.clinic_id', true), current_setting('app.user_id', true), "
            "current_setting('app.bypass_rls', true)"
        )).one()
    assert tuple(row) == ("", "", "on")


def test_an_accepted_invitation_lasts_for_the_case_not_for_its_send_date(client, world):
    """expires_at is the SEND time plus 14 days: it bounds how long an invitation waits for an
    answer. A case scheduled 20 days out lost every invitee before its meeting (review, Important 2)."""
    db = SessionLocal()
    invitation = db.query(MdtCaseInvitation).filter_by(session_id=world.session, invited_user_id=world.colleague).one()
    invitation.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db.commit()
    db.close()
    client.as_doctor(world.colleague, world.clinic, "Dr Colleague")
    assert _record(client, world).json()["available"] is True
