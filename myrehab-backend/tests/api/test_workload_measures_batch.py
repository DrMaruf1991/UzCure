"""Asking about a whole caseload gives each patient the answer asking alone gives.

Monitoring ranks a doctor's whole caseload with these batched helpers;
the workload queue and the Patient 360 risk card ask about one patient
through `_compute_risk_score`. A grouping bug here would let a patient
borrow a neighbour's alert, so the batch is checked patient by patient
against the single-patient path.
"""

from app.api.endpoints import doctor_workload as dw
from app.core.clinic_time import clinic_today
from tests.doctor_api_harness import alert, db_session, pain_log, seed_doctor, task  # noqa: F401


def test_three_patients_at_once_each_get_their_own_answer(db_session):
    ctx = seed_doctor(db_session, patients=3)
    critical, flagged, quiet = ctx.patients
    alert(db_session, ctx, critical)
    alert(db_session, ctx, critical, priority="high")
    task(db_session, ctx, flagged, status="completed", red_flag_triggered=True)
    task(db_session, ctx, flagged, status="pending", days_ago=1)
    pain_log(db_session, quiet, 4)
    pain_log(db_session, quiet, 6, days_ago=1)
    ids = [p.id for p in ctx.patients]

    alerts = dw.explicit_alerts(db_session, ids)
    flags = dw.unreviewed_task_flags(db_session, ids)
    measures = dw.descriptive_measures(db_session, ids, clinic_today())

    assert alerts == {critical.id: (2, "critical")}
    assert flags == {flagged.id: 1}
    for patient in ctx.patients:
        alone = dw._compute_risk_score(db_session, patient.id, "x")
        count, highest = alerts.get(patient.id, (0, None))
        assert dw.queue_rank(count, highest, flags.get(patient.id, 0)) == (
            alone.risk_score,
            alone.risk_level,
        ), patient.id
        pain, adherence = measures[patient.id]
        assert (round(pain, 1) if pain is not None else None) == alone.avg_pain_7d
        assert (round(adherence, 1) if adherence is not None else None) == alone.adherence_rate_7d


def test_a_task_flag_alone_ranks_high(db_session):
    assert dw.queue_rank(0, None, 1) == (3.0, "high")
    assert dw.queue_rank(0, None, 0) == (1.0, "low")
    assert dw.queue_rank(1, "critical", 2) == (4.0, "critical")


def test_no_patients_is_empty_not_an_error(db_session):
    assert dw.explicit_alerts(db_session, []) == {}
    assert dw.unreviewed_task_flags(db_session, []) == {}
    assert dw.descriptive_measures(db_session, [], clinic_today()) == {}


def test_adherence_counts_only_the_seven_days_that_have_ended(db_session):
    """The scheduler writes a week of tasks ahead, and today's are pending
    until done. Counting either showed a patient who did everything at ~50%."""
    ctx = seed_doctor(db_session, patients=2)
    perfect, new = ctx.patients
    for days_ago in range(1, 8):
        task(db_session, ctx, perfect, status="completed", days_ago=days_ago)
    for days_ago in range(0, -8, -1):  # today and the week ahead
        task(db_session, ctx, perfect, status="pending", days_ago=days_ago)
    task(db_session, ctx, perfect, status="skipped", days_ago=8)  # before the window
    task(db_session, ctx, new, status="pending")
    task(db_session, ctx, new, status="pending", days_ago=-1)

    measures = dw.descriptive_measures(db_session, [perfect.id, new.id], clinic_today())

    assert measures[perfect.id][1] == 100.0
    assert measures[new.id][1] is None
    assert dw._compute_risk_score(db_session, perfect.id, "x").adherence_rate_7d == 100.0
    assert dw._compute_risk_score(db_session, new.id, "x").data_state == "no_data_yet"
