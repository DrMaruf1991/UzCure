"""The mobile request-reduction reads on real Postgres.

The SQLite tests prove the logic. These are the constructs whose behaviour
differs on Postgres: the UNION behind needs_attention, the JSONB cast in
explicit_alerts' GROUP BY, the window function behind the vitals series, and
above all the overview's SAVEPOINTs — on Postgres one failed statement aborts
the transaction, so without them every later section would fail too.

Requires Postgres.
"""

import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.core.clinic_time import clinic_today
from app.db.database import SessionLocal

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database"),
]


@pytest.fixture
def world(now_utc):
    from app.models.clinic import Clinic
    from app.models.daily_log import DailyLog
    from app.models.doctor_patient import DoctorPatient
    from app.models.notification import Notification
    from app.models.patient import Patient
    from app.models.patient_vital_sign import PatientVitalSign
    from app.models.rehab_plan import RehabPlan
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Mobile Reads PG", slug=f"mobile-reads-{uuid.uuid4().hex[:8]}")
        db.add(clinic)
        db.flush()
        doctor = User(role="doctor")
        db.add(doctor)
        db.flush()
        patients = []
        for _ in range(2):
            patient_user = User(role="patient")
            db.add(patient_user)
            db.flush()
            patient = Patient(
                clinic_id=clinic.id,
                user_id=patient_user.id,
                enrollment_status="active",
                enrolled_at=now_utc,
            )
            db.add(patient)
            db.flush()
            db.add(
                DoctorPatient(
                    doctor_id=doctor.id, patient_id=patient.id, clinic_id=clinic.id, status="active"
                )
            )
            patients.append(patient)
        db.flush()
        alerted, drafted = patients
        db.add(
            Notification(
                user_id=doctor.id,
                patient_id=alerted.id,
                title="Patient alert",
                body="BP 190/110",
                notification_type="patient_alert",
                category="critical",
                priority="critical",
                template_params={"patient_id": alerted.id},
            )
        )
        db.add(
            RehabPlan(
                patient_id=drafted.id,
                clinic_id=clinic.id,
                diagnosis="low back pain",
                diagnosis_hash="mobile-reads-pg",
                status="draft",
                is_current_version=True,
                is_approved=False,
            )
        )
        db.add(PatientVitalSign(patient_id=alerted.id, recorded_at=now_utc - timedelta(hours=2), systolic_bp=150))
        db.add(PatientVitalSign(patient_id=alerted.id, recorded_at=now_utc - timedelta(hours=1), systolic_bp=140))
        db.add(DailyLog(patient_id=drafted.id, log_date=clinic_today(), pain_score=5))
        db.commit()
        yield SimpleNamespace(
            db=db, clinic_id=clinic.id, doctor=doctor, alerted=alerted, drafted=drafted
        )
    finally:
        db.close()


def test_the_attention_union_and_the_counts_run_and_agree(world):
    from app.services.doctor_today import doctor_today_counts, needs_attention_patient_ids

    scope = dict(
        doctor_user_id=world.doctor.id,
        clinic_id=world.clinic_id,
        patient_ids=[world.alerted.id, world.drafted.id],
    )

    attention = needs_attention_patient_ids(world.db, **scope)
    counts = doctor_today_counts(world.db, **scope)

    assert attention == {world.alerted.id, world.drafted.id}
    assert (counts["needs_action"], counts["plan_reviews"], counts["needs_attention_patients"]) == (
        1,
        1,
        2,
    )


def test_one_failed_statement_does_not_take_the_other_sections_down(world, monkeypatch):
    from app.api.endpoints.doctor import patients as overview_module

    def broken_chart(db, patient, clinic_id, **kw):
        db.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(overview_module, "build_patient_chart", broken_chart)

    body = overview_module.get_doctor_patient_overview(
        patient_id=world.alerted.id,
        lang=None,
        vitals_limit=20,
        current_user=world.doctor,
        db=world.db,
        clinic_id=world.clinic_id,
    )

    assert body["errors"] == ["chart"]
    assert [v["systolic_bp"] for v in body["vitals"]] == [140, 150]
    assert body["risk"].risk_level == "critical"


def test_monitoring_runs_every_metric(world):
    from app.api.endpoints.doctor.monitoring import get_doctor_monitoring

    def rows(metric):
        body = get_doctor_monitoring(
            metric=metric,
            page=1,
            page_size=50,
            current_user=world.doctor,
            db=world.db,
            clinic_id=world.clinic_id,
        )
        return {row["patient_id"]: row for row in body["patients"]}

    for metric in ("adherence", "pain", "vitals"):
        assert rows(metric)[world.alerted.id]["severity"] == "critical", metric

    vitals = rows("vitals")[world.alerted.id]
    assert (vitals["value_label"], vitals["series"]) == ("bp_systolic", [150.0, 140.0])
    assert rows("pain")[world.drafted.id]["value"] == 5.0
