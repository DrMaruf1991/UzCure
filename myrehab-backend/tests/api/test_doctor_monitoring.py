"""Monitoring: the whole caseload in one call, ranked by the server.

The screen made three calls and then one per patient, saw only the first 20
patients, and decided critical/high/safe itself from "progress < 70".
"""

from sqlalchemy import event

from tests.doctor_api_harness import (  # noqa: F401
    add_patient,
    alert,
    client,
    db_session,
    engine,
    pain_log,
    seed_doctor,
    task,
    vital,
)


def _monitoring(test_client, **params):
    res = test_client.get("/api/doctor/monitoring", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def test_ranked_by_explicit_alerts_and_nobody_is_called_safe(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=3)
    critical, flagged, quiet = ctx.patients
    alert(db_session, ctx, critical)
    task(db_session, ctx, flagged, status="completed", days_ago=1, red_flag_triggered=True)
    # 0% adherence, which a "progress < 70" rule would have called high.
    task(db_session, ctx, quiet, status="pending", days_ago=1)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = _monitoring(test_client, metric="adherence")
    rows = body["patients"]

    assert [r["patient_id"] for r in rows] == [critical.id, flagged.id, quiet.id]
    assert [r["severity"] for r in rows] == ["critical", "high", "low"]
    assert [r["severity_reason_code"] for r in rows] == [
        "unresolved_alerts",
        "task_safety_flags",
        "none",
    ]
    assert body["counts"] == {"critical": 1, "high": 1, "moderate": 0, "low": 1, "no_data": 1}
    assert (rows[2]["value"], rows[2]["data_state"]) == (0.0, "observed")


def test_values_are_the_workload_queues_own(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=2)
    tracked, untracked = ctx.patients
    task(db_session, ctx, tracked, status="completed")
    task(db_session, ctx, tracked, status="pending", days_ago=1)
    pain_log(db_session, tracked, 6)
    pain_log(db_session, untracked, 3)
    pain_log(db_session, untracked, 5, days_ago=1)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    for metric, field in (("adherence", "adherence_rate_7d"), ("pain", "avg_pain_7d")):
        rows = {r["patient_id"]: r for r in _monitoring(test_client, metric=metric)["patients"]}
        for patient in ctx.patients:
            risk = test_client.get(f"/api/doctor-workload/patient/{patient.id}").json()
            assert rows[patient.id]["value"] == risk[field], (metric, patient.id)


def test_vitals_show_the_first_measure_the_latest_reading_carries(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=3)
    pressure, pulse_only, unmeasured = ctx.patients
    vital(db_session, pressure, hours_ago=3, systolic_bp=150, heart_rate=80)
    vital(db_session, pressure, hours_ago=1, systolic_bp=140, heart_rate=82)
    vital(db_session, pulse_only, hours_ago=1, heart_rate=95)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    rows = {r["patient_id"]: r for r in _monitoring(test_client, metric="vitals")["patients"]}

    p = rows[pressure.id]
    assert (p["value_label"], p["value_unit"], p["value"]) == ("bp_systolic", "mmHg", 140.0)
    assert (p["series"], p["trend_delta"]) == ([150.0, 140.0], -10.0)
    assert (rows[pulse_only.id]["value_label"], rows[pulse_only.id]["value"]) == ("heart_rate", 95.0)
    u = rows[unmeasured.id]
    assert (u["value"], u["series"], u["data_state"]) == (None, [], "no_data_yet")


def test_the_whole_caseload_page_by_page(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=25)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    first = _monitoring(test_client, page=1, page_size=20)
    second = _monitoring(test_client, page=2, page_size=20)

    assert first["pagination"]["total"] == 25
    assert (len(first["patients"]), len(second["patients"])) == (20, 5)
    assert sum(first["counts"][s] for s in ("critical", "high", "moderate", "low")) == 25


def test_the_query_count_does_not_grow_with_the_caseload(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=0)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    def grow(n):
        for _ in range(n):
            patient = add_patient(db_session, ctx, f"Grown {len(ctx.patients):02d}")
            alert(db_session, ctx, patient)
            task(db_session, ctx, patient, status="completed")
            pain_log(db_session, patient, 4)
            vital(db_session, patient, hours_ago=1, systolic_bp=130)

    def statements(metric):
        seen = []

        def count(*_args):
            seen.append(1)

        event.listen(engine, "before_cursor_execute", count)
        try:
            _monitoring(test_client, metric=metric)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(seen)

    grow(2)
    small = {m: statements(m) for m in ("adherence", "pain", "vitals")}
    grow(4)
    large = {m: statements(m) for m in ("adherence", "pain", "vitals")}

    assert large == small


def test_a_doctor_with_no_patients_gets_an_empty_screen(client, db_session):
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=0)
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    body = _monitoring(test_client, metric="vitals")

    assert body["patients"] == []
    assert body["pagination"]["total"] == 0
    assert set(body["counts"].values()) == {0}


def test_todays_unfinished_tasks_do_not_drag_the_adherence_trend_down(client, db_session):
    """At 09:00 today's tasks are still pending. Counting today in the series
    would show every patient's adherence falling, every morning."""
    test_client, auth_as = client
    ctx = seed_doctor(db_session, patients=1)
    patient = ctx.patients[0]
    task(db_session, ctx, patient, status="completed", days_ago=2)
    task(db_session, ctx, patient, status="completed", days_ago=1)
    task(db_session, ctx, patient, status="pending")  # today, not done yet
    auth_as(ctx.doctor_user, clinic_id=ctx.clinic.id)

    row = _monitoring(test_client, metric="adherence")["patients"][0]

    assert (row["series"], row["trend_delta"]) == ([100.0, 100.0], 0.0)
