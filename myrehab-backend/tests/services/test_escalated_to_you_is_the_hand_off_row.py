"""S3b: "Escalated to you" marks the row that was HANDED to this doctor.

Staging 2026-10-11 (live probe staging-probes/S3b): the demo doctor's Today
showed six `plan_requires_review` rows with `escalated: true`, which the web
renders as "Escalated to you" (today/queue-section.tsx, copy.escalated). Those
are the doctor's OWN notices; the escalation sweeper
(notification_jobs.critical_escalation_sweeper_job) sets
`escalation_level += 1` on the ORIGINAL row when it pages a second clinician,
i.e. "escalated onward, away from you". The row handed to the second clinician
is a separate `escalation_unacknowledged` notice addressed to them.
doctor_today read `escalation_level > 0` as "handed to you".

Invariant: `escalated` is true only on a hand-off row this doctor received;
the original recipient's row says `escalated_onward` instead.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.notification import Notification
from app.services.doctor_today import build_doctor_today
from app.services.escalation_policy import ESCALATION_EVENT
from tests.doctor_api_harness import alert, db_session, seed_doctor  # noqa: F401


def _today(db, ctx):
    return build_doctor_today(
        db,
        doctor_user_id=ctx.doctor_user.id,
        clinic_id=ctx.clinic.id,
        patient_ids=[p.id for p in ctx.patients],
    )


def test_the_original_row_escalated_onward_is_not_escalated_to_you(db_session):
    first = seed_doctor(db_session, patients=1)
    (patient,) = first.patients
    original = alert(db_session, first, patient)
    # What the sweeper writes when it pages a second clinician (user 999).
    original.escalated_at = datetime.now(timezone.utc)
    original.escalated_to_user_id = None
    original.escalation_level = 1
    db_session.commit()

    (row,) = _today(db_session, first)["blocks"]["needs_action"]
    assert row["escalated"] is False
    assert row["escalated_onward"] is True


def test_the_hand_off_row_is_escalated_to_you(db_session):
    second = seed_doctor(db_session, patients=1)
    (patient,) = second.patients
    db_session.add(
        Notification(
            user_id=second.doctor_user.id,
            patient_id=patient.id,
            title="Unacknowledged alert",
            body="",
            notification_type=ESCALATION_EVENT,
            category="critical",
            priority="critical",
            reference_type="notification",
            reference_id=12345,
            created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
    )
    db_session.commit()

    (row,) = _today(db_session, second)["blocks"]["needs_action"]
    assert row["escalated"] is True
    assert row["escalated_onward"] is False


def test_an_alert_never_escalated_is_neither(db_session):
    ctx = seed_doctor(db_session, patients=1)
    alert(db_session, ctx, ctx.patients[0])
    (row,) = _today(db_session, ctx)["blocks"]["needs_action"]
    assert (row["escalated"], row["escalated_onward"]) == (False, False)


def test_an_exhausted_escalation_is_not_onward(db_session):
    """-1: the sweeper found nobody to page, or the alert expired."""
    ctx = seed_doctor(db_session, patients=1)
    original = alert(db_session, ctx, ctx.patients[0])
    original.escalation_level = -1
    db_session.commit()
    (row,) = _today(db_session, ctx)["blocks"]["needs_action"]
    assert (row["escalated"], row["escalated_onward"]) == (False, False)
