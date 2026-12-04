"""`/doctor/patients` says which patients need attention, so the list never calls /doctor/today."""

from tests.doctor_api_harness import alert, client, db_session, seed_doctor  # noqa: F401
from tests.doctor_api_harness import pending_plan


def test_the_list_flags_every_patient_today_would_put_first(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=22)
    urgent = ctx.patients[:21]
    for patient in urgent:
        alert(db_session, ctx, patient)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = test_client.get("/api/doctor/patients", params={"page_size": 100}).json()
    flagged = {row["patient_id"] for row in body["patients"] if row["needs_attention"]}
    today = test_client.get("/api/doctor/today").json()

    assert flagged == {p.id for p in urgent}
    assert body["metrics"]["needs_attention_count"] == 21
    assert {i["patient_id"] for i in today["blocks"]["needs_action"]} <= flagged


def test_the_count_covers_the_whole_list_not_the_page(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=3)
    active, pending, _ = ctx.patients
    alert(db_session, ctx, active)
    alert(db_session, ctx, pending)
    pending_plan(db_session, ctx, active, status="active")
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    one_row = test_client.get("/api/doctor/patients", params={"page_size": 1}).json()
    only_active = test_client.get("/api/doctor/patients", params={"plan_status": "active"}).json()

    assert len(one_row["patients"]) == 1
    assert one_row["metrics"]["needs_attention_count"] == 2
    assert only_active["metrics"]["needs_attention_count"] == 1


def test_a_doctor_with_no_patients_gets_a_zero_count(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=0)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = test_client.get("/api/doctor/patients").json()

    assert body["metrics"]["needs_attention_count"] == 0
    assert body["patients"] == []
