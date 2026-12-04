"""The patients list's "needs attention" group must never be narrower than Today.

The mobile Patients screen grouped patients by reading
`/doctor/today` → blocks.needs_action[*].patient_id. That block is capped at
20 rows, so the 21st patient with an unresolved urgent alert was filed under
"Stable". The attention set reads Today's own filters without the cap.
"""

from app.models.notification import Notification
from app.services.doctor_today import build_doctor_today, needs_attention_patient_ids
from tests.doctor_api_harness import alert, db_session, pending_plan, seed_doctor  # noqa: F401


def _attention(db, ctx):
    return needs_attention_patient_ids(
        db,
        doctor_user_id=ctx.doctor_user.id,
        clinic_id=ctx.clinic.id,
        patient_ids=[p.id for p in ctx.patients],
    )


def test_every_needs_action_patient_needs_attention_past_the_block_cap(db_session):
    ctx = seed_doctor(db_session, patients=21)
    for patient in ctx.patients:
        alert(db_session, ctx, patient)

    today = build_doctor_today(
        db_session,
        doctor_user_id=ctx.doctor_user.id,
        clinic_id=ctx.clinic.id,
        patient_ids=[p.id for p in ctx.patients],
    )
    shown = {item["patient_id"] for item in today["blocks"]["needs_action"]}

    assert len(shown) == 20  # Today's cap, unchanged
    assert _attention(db_session, ctx) == {p.id for p in ctx.patients}
    assert shown <= _attention(db_session, ctx)


def test_a_plan_waiting_for_its_signature_needs_attention(db_session):
    ctx = seed_doctor(db_session, patients=2)
    waiting, _ = ctx.patients
    pending_plan(db_session, ctx, waiting)

    assert _attention(db_session, ctx) == {waiting.id}


def test_resolved_alerts_messages_and_clinic_wide_rows_flag_nobody(db_session):
    ctx = seed_doctor(db_session, patients=2)
    resolved, messaged = ctx.patients
    alert(db_session, ctx, resolved, is_resolved=True)
    alert(db_session, ctx, messaged, category="messages", priority="normal")
    # A Needs-Action row that names no patient is clinic-wide content.
    db_session.add(
        Notification(
            user_id=ctx.doctor_user.id,
            patient_id=None,
            title="Clinic notice",
            body="Fire drill at 10:00",
            notification_type="patient_alert",
            category="critical",
            priority="critical",
        )
    )
    db_session.commit()

    assert _attention(db_session, ctx) == set()


def test_no_patients_means_an_empty_set_not_an_error(db_session):
    ctx = seed_doctor(db_session, patients=0)

    assert _attention(db_session, ctx) == set()
