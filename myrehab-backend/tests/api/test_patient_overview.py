"""Patient 360 in one call: identity, chart, vitals and risk, access checked once.

It replaces five parallel reads, one of them (doctor-workload) never mounted
on mobile and another (vitals/latest) a 404 for any patient with no readings.
"""

import pytest
from sqlalchemy import text

from app.api.endpoints.doctor import patients as overview_module
from app.models.patient import Patient
from app.models.user import User
from app.schemas.responses import PatientChart
from tests.doctor_api_harness import alert, client, db_session, seed_doctor, vital  # noqa: F401


@pytest.fixture
def stub_chart(monkeypatch):
    # The chart has its own tests and reads a dozen tables; this checks the composition.
    monkeypatch.setattr(
        overview_module,
        "build_patient_chart",
        lambda db, patient, clinic_id, **kw: PatientChart(patient_id=patient.id),
    )


def _overview(test_client, patient_ref):
    return test_client.get(f"/api/doctor/patients/{patient_ref}/overview")


def test_overview_answers_the_whole_screen(client, db_session, stub_chart):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    patient = ctx.patients[0]
    vital(db_session, patient, hours_ago=2, systolic_bp=150)
    vital(db_session, patient, hours_ago=1, systolic_bp=140)
    alert(db_session, ctx, patient)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    res = _overview(test_client, patient.id)
    body = res.json()

    assert res.status_code == 200, res.text
    assert body["identity"]["patient_id"] == patient.id
    assert body["identity"]["name"] == "Patient 00"
    assert body["chart"]["patient_id"] == patient.id
    assert [v["systolic_bp"] for v in body["vitals"]] == [140, 150]  # newest first
    assert body["risk"]["risk_level"] == "critical"
    assert body["errors"] == []


def test_a_patient_with_nothing_recorded_gets_empty_sections_not_404(client, db_session, stub_chart):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = _overview(test_client, ctx.patients[0].id).json()

    assert body["vitals"] == []
    assert body["risk"]["adherence_rate_7d"] is None
    assert body["risk"]["avg_pain_7d"] is None
    assert body["risk"]["data_state"] == "no_data_yet"


def test_the_patients_user_id_resolves_to_the_enrollment(client, db_session, stub_chart):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    patient = ctx.patients[0]
    vital(db_session, patient, hours_ago=1, heart_rate=72)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = _overview(test_client, patient.user_id).json()

    assert body["identity"]["patient_id"] == patient.id
    assert [v["heart_rate"] for v in body["vitals"]] == [72]


def test_one_failing_section_is_named_and_the_rest_still_arrive(client, db_session, monkeypatch):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    def broken_chart(db, patient, clinic_id, **kw):
        # A failed statement: on Postgres this aborts the transaction unless
        # the section runs in its own SAVEPOINT.
        db.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(overview_module, "build_patient_chart", broken_chart)

    res = _overview(test_client, ctx.patients[0].id)
    body = res.json()

    assert res.status_code == 200, res.text
    assert body["chart"] is None
    assert body["errors"] == ["chart"]
    assert body["vitals"] == []
    assert body["risk"] is not None


def test_access_is_patient_details_own_rule(client, db_session, stub_chart):
    """Same codes as /doctor-patient/patient/{id}: unknown 404, not assigned 403."""
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=0)
    stranger_user = User(role="patient", is_active=True)
    db_session.add(stranger_user)
    db_session.flush()
    stranger = Patient(clinic_id=ctx.clinic.id, user_id=stranger_user.id, enrollment_status="active")
    db_session.add(stranger)
    db_session.commit()
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    for ref, code in ((stranger.id, 403), (999_999, 404)):
        assert _overview(test_client, ref).status_code == code
        assert test_client.get(f"/api/doctor-patient/patient/{ref}").status_code == code
