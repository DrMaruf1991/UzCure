"""Teach-back service — v7 section 27.

    instruction -> explanation -> ONE comprehension check -> correction if needed

Three rules from the specification are enforced here rather than left to
callers:

1. "Do not turn every interaction into an exam."
   Two mechanisms. The schema allows one check per instruction
   (uq_teach_back_patient_reference), and `pending_for_patient` serves at most
   MAX_CONCURRENT_CHECKS at a time. A patient who has just had three medications
   changed is asked about one of them now, not all three at once.

2. "Correction if needed" — not a score.
   A wrong answer returns the explanation and lets the patient try once more.
   Nothing is marked failed on a first miss; misunderstanding a red-flag
   instruction is common and is not the patient's fault.

3. "Repeated misunderstanding becomes an actionable care-team signal."
   After MAX_ATTEMPTS the check is marked `misunderstood` and the care team is
   notified — once, recorded in `care_team_signalled_at`. The signal is about
   the instruction not having landed, which is a clinical fact worth acting on.

Ordering is deliberate: red flags first, then medication changes, then the rest.
If a patient will answer only one question today, it should be the one that
keeps them safe.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.patient_teach_back import (
    STATUS_MISUNDERSTOOD,
    STATUS_PENDING,
    STATUS_UNDERSTOOD,
    TEACH_BACK_TOPICS,
    PatientTeachBack,
)

logger = logging.getLogger(__name__)

# How many open checks a patient may face at once.
MAX_CONCURRENT_CHECKS = 2
# Attempts before the care team is told. One miss is a misunderstanding to
# correct; two is a signal.
MAX_ATTEMPTS = 2

# Safety first when a patient will only answer one thing.
_TOPIC_PRIORITY = {
    "red_flag": 0,
    "medication_change": 1,
    "measurement_technique": 2,
    "restriction": 3,
    "discharge_instruction": 4,
    "preparation": 5,
}


class TeachBackError(ValueError):
    """Raised for a malformed check definition — never for a wrong answer."""


def create_check(
    db: Session,
    *,
    patient_id: int,
    clinic_id: int,
    topic: str,
    reference_type: str,
    reference_id: int | None,
    question_key: str,
    options: list[dict],
    correct_option: str,
    explanation_key: str,
    question_params: dict | None = None,
) -> PatientTeachBack | None:
    """Attach one comprehension check to a high-impact instruction.

    Returns the existing row if this instruction already carries a check, so a
    scheduler that re-runs is a no-op rather than a second question.
    """
    if topic not in TEACH_BACK_TOPICS:
        raise TeachBackError(
            f"topic {topic!r} is not high-impact; teach-back is only for {TEACH_BACK_TOPICS}"
        )
    option_values = [o.get("value") for o in options if isinstance(o, dict)]
    if len(option_values) < 2:
        raise TeachBackError("a comprehension check needs at least two options")
    if correct_option not in option_values:
        raise TeachBackError(
            f"correct_option {correct_option!r} is not among the options {option_values}"
        )

    existing = (
        db.query(PatientTeachBack)
        .filter(
            PatientTeachBack.patient_id == patient_id,
            PatientTeachBack.reference_type == reference_type,
            PatientTeachBack.reference_id == reference_id,
        )
        .first()
    )
    if existing is not None:
        return existing

    row = PatientTeachBack(
        patient_id=patient_id,
        clinic_id=clinic_id,
        topic=topic,
        reference_type=reference_type,
        reference_id=reference_id,
        question_key=question_key,
        question_params=question_params or {},
        options=options,
        correct_option=correct_option,
        explanation_key=explanation_key,
        status=STATUS_PENDING,
        attempts=0,
    )
    db.add(row)
    db.flush()
    return row


def pending_for_patient(db: Session, patient_id: int) -> list[PatientTeachBack]:
    """The checks to ask right now — safety-critical first, and never many."""
    rows = (
        db.query(PatientTeachBack)
        .filter(
            PatientTeachBack.patient_id == patient_id,
            PatientTeachBack.status == STATUS_PENDING,
        )
        .all()
    )
    rows.sort(key=lambda r: (_TOPIC_PRIORITY.get(r.topic, 99), r.id))
    return rows[:MAX_CONCURRENT_CHECKS]


def record_answer(db: Session, *, check: PatientTeachBack, option: str) -> dict:
    """Record one answer and return what the patient should now be shown.

    A wrong answer is not a failure: it returns the explanation and invites one
    more attempt. Only repeated misunderstanding becomes a care-team signal.
    """
    valid = [o.get("value") for o in (check.options or []) if isinstance(o, dict)]
    if option not in valid:
        raise TeachBackError(f"option {option!r} is not one of {valid}")

    correct = option == check.correct_option
    check.attempts = (check.attempts or 0) + 1
    check.last_option = option
    check.answered_at = datetime.now(timezone.utc)

    if correct:
        check.status = STATUS_UNDERSTOOD
        db.flush()
        return {
            "correct": True,
            "status": check.status,
            "explanation_key": check.explanation_key,
            "attempts": check.attempts,
            "may_retry": False,
        }

    if check.attempts >= MAX_ATTEMPTS:
        check.status = STATUS_MISUNDERSTOOD
        _signal_care_team(db, check)
        db.flush()
        return {
            "correct": False,
            "status": check.status,
            "explanation_key": check.explanation_key,
            "attempts": check.attempts,
            "may_retry": False,
        }

    # First miss: correct it, and let them try again. Status stays pending.
    db.flush()
    return {
        "correct": False,
        "status": check.status,
        "explanation_key": check.explanation_key,
        "attempts": check.attempts,
        "may_retry": True,
    }


def _signal_care_team(db: Session, check: PatientTeachBack) -> None:
    """Tell the care team, once, that an instruction has not landed.

    Deliberately not silent: a dispatch failure is logged rather than swallowed,
    because the whole point of this record is that a human was told. The
    patient's answer is still saved either way — losing their attempt because a
    notification failed would be the worse outcome.
    """
    if check.care_team_signalled_at is not None:
        return
    try:
        from app.services.notification_router import notify

        result = notify(
            db,
            "patient_teach_back_misunderstood",
            patient_id=check.patient_id,
            template_key="teach_back_misunderstood",
            template_params={
                "patient_id": check.patient_id,
                "topic": check.topic,
                "reference_type": check.reference_type,
                "reference_id": check.reference_id,
                "attempts": check.attempts,
            },
            severity="high",
            reference_type=check.reference_type,
            reference_id=check.reference_id,
        )
        # Stamped only when a row for a doctor was staged: with nobody
        # treating the patient the router writes nothing, and the stamp would
        # record a signal no human received (DPB-11).
        if not (result or {}).get("errors") and "db_notification" in (
            (result or {}).get("channels_succeeded") or ()
        ):
            check.care_team_signalled_at = datetime.now(timezone.utc)
        else:
            logger.error(
                "teach_back_signal_not_delivered patient_id=%s topic=%s",
                check.patient_id,
                check.topic,
            )
    except Exception:
        logger.exception(
            "teach_back_signal_failed patient_id=%s topic=%s reference=%s:%s",
            check.patient_id,
            check.topic,
            check.reference_type,
            check.reference_id,
        )


def to_dict(check: PatientTeachBack) -> dict:
    """Client-facing shape. Keys only — the client renders the patient's language."""
    return {
        "id": check.id,
        "topic": check.topic,
        "reference_type": check.reference_type,
        "reference_id": check.reference_id,
        "question_key": check.question_key,
        "question_params": check.question_params or {},
        "options": check.options or [],
        "explanation_key": check.explanation_key,
        "status": check.status,
        "attempts": check.attempts or 0,
        "may_retry": (check.status == STATUS_PENDING and (check.attempts or 0) < MAX_ATTEMPTS),
    }
