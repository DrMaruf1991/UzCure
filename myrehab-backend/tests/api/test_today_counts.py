"""The More screen's badges from one cheap call instead of /doctor/today + /doctor/patients.

The one documented difference from /doctor/today: no 20-row cap per block.
"""

from tests.doctor_api_harness import alert, client, db_session, pending_plan, seed_doctor  # noqa: F401


def test_counts_equal_todays_while_under_the_cap(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=3)
    urgent, reviewed, waiting = ctx.patients
    alert(db_session, ctx, urgent)
    alert(db_session, ctx, reviewed, priority="high", category="review")
    pending_plan(db_session, ctx, waiting)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    today = test_client.get("/api/doctor/today").json()
    counts = test_client.get("/api/doctor/today/counts").json()

    for block, value in today["counts"].items():
        assert counts[block] == value, block
    assert counts["plan_reviews"] == 1
    assert counts["unacknowledged_critical"] == today["unacknowledged_critical"] == 1
    assert counts["needs_attention_patients"] == 2  # the alert and the waiting plan


def test_counts_do_not_stop_at_the_twenty_row_cap(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=25)
    for patient in ctx.patients:
        alert(db_session, ctx, patient)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    today = test_client.get("/api/doctor/today").json()
    counts = test_client.get("/api/doctor/today/counts").json()
    registry = test_client.get("/api/doctor/patients", params={"page_size": 100}).json()

    assert today["counts"]["needs_action"] == 20
    assert counts["needs_action"] == 25
    assert counts["unacknowledged_critical"] == 25
    assert counts["needs_attention_patients"] == registry["metrics"]["needs_attention_count"] == 25


def test_a_doctor_with_no_patients_counts_zero(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=0)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    counts = test_client.get("/api/doctor/today/counts").json()

    assert counts and set(counts.values()) == {0}
