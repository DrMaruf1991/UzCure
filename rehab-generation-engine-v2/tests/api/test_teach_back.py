"""Teach-back asks once, corrects kindly, and escalates only on repetition.

v7 section 27 states three rules that are easy to write and easy to violate.
Each has a test here, because each would fail silently in production:

  "Do not turn every interaction into an exam."
  "instruction -> explanation -> ONE comprehension check -> correction if needed"
  "Repeated misunderstanding becomes an actionable care-team signal."

The third matters most. A patient who cannot repeat back their red-flag
instruction is a clinical event — if that only produced a score in a table, the
feature would be worse than useless, because it would look like the instruction
had been delivered.
"""

from __future__ import annotations

import os
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_teach_back.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.models.clinic import Clinic
from app.models.patient import Patient
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_teach_back import PatientTeachBack
from app.models.user import User
from app.services import teach_back as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    PatientEnrollmentEvent.__table__,
    PatientTeachBack.__table__,
]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _seed():
    db = TestingSessionLocal()
    clinic = Clinic(name="A", slug="a", address="x", is_active=True)
    db.add(clinic)
    db.flush()
    user = User(role="patient", is_active=True, phone="+998900000321", full_name="P")
    db.add(user)
    db.flush()
    patient = Patient(clinic_id=clinic.id, user_id=user.id, enrollment_status="active")
    db.add(patient)
    db.commit()
    return db, clinic, patient


OPTIONS = [
    {"value": "stop", "key": "tbOptStopAndCall"},
    {"value": "continue", "key": "tbOptKeepGoing"},
    {"value": "wait", "key": "tbOptWaitADay"},
]


def _make(db, clinic, patient, *, topic="red_flag", reference_id=1, **kw):
    return service.create_check(
        db,
        patient_id=patient.id,
        clinic_id=clinic.id,
        topic=topic,
        reference_type=kw.pop("reference_type", "rehab_plan"),
        reference_id=reference_id,
        question_key="tbQRedFlagChestPain",
        options=OPTIONS,
        correct_option="stop",
        explanation_key="tbERedFlagChestPain",
        **kw,
    )


# ── rule 1: one check per instruction, and never a stack of them ──────────


def test_the_same_instruction_is_never_asked_twice():
    """A scheduler that re-runs must not accumulate questions against a patient."""
    db, clinic, patient = _seed()
    try:
        first = _make(db, clinic, patient, reference_id=7)
        again = _make(db, clinic, patient, reference_id=7)
        db.commit()
        assert first.id == again.id
        assert db.query(PatientTeachBack).count() == 1
    finally:
        db.close()


def test_a_patient_is_never_handed_a_stack_of_questions():
    db, clinic, patient = _seed()
    try:
        for i in range(6):
            _make(db, clinic, patient, topic="restriction", reference_id=100 + i)
        db.commit()
        pending = service.pending_for_patient(db, patient.id)
        assert len(pending) == service.MAX_CONCURRENT_CHECKS, (
            f"served {len(pending)} at once; v7 says do not turn every interaction into an exam"
        )
    finally:
        db.close()


def test_safety_critical_questions_come_first():
    """If a patient answers only one thing today, it must be the one that keeps them safe."""
    db, clinic, patient = _seed()
    try:
        _make(db, clinic, patient, topic="preparation", reference_id=1)
        _make(db, clinic, patient, topic="restriction", reference_id=2)
        _make(db, clinic, patient, topic="red_flag", reference_id=3)
        _make(db, clinic, patient, topic="medication_change", reference_id=4)
        db.commit()
        order = [c.topic for c in service.pending_for_patient(db, patient.id)]
        assert order[0] == "red_flag", f"first question was {order[0]!r}, not the red flag"
        assert order[1] == "medication_change"
    finally:
        db.close()


def test_only_high_impact_topics_are_allowed():
    """There is nowhere to put a check on something routine."""
    db, clinic, patient = _seed()
    try:
        with pytest.raises(service.TeachBackError):
            _make(db, clinic, patient, topic="general", reference_id=9)
    finally:
        db.close()


def test_a_check_cannot_be_created_without_a_reachable_correct_answer():
    db, clinic, patient = _seed()
    try:
        with pytest.raises(service.TeachBackError):
            service.create_check(
                db,
                patient_id=patient.id,
                clinic_id=clinic.id,
                topic="red_flag",
                reference_type="rehab_plan",
                reference_id=1,
                question_key="q",
                options=OPTIONS,
                correct_option="not_an_option",
                explanation_key="e",
            )
    finally:
        db.close()


# ── rule 2: correction, not a score ───────────────────────────────────────


def test_a_correct_answer_closes_the_check():
    db, clinic, patient = _seed()
    try:
        check = _make(db, clinic, patient)
        db.commit()
        result = service.record_answer(db, check=check, option="stop")
        db.commit()
        assert result["correct"] is True
        assert result["status"] == "understood"
        assert result["may_retry"] is False
    finally:
        db.close()


def test_a_first_wrong_answer_corrects_and_invites_one_retry():
    """One miss is a misunderstanding to fix, not a failure to record."""
    db, clinic, patient = _seed()
    try:
        check = _make(db, clinic, patient)
        db.commit()
        result = service.record_answer(db, check=check, option="continue")
        db.commit()
        assert result["correct"] is False
        assert result["status"] == "pending", "a single miss must not be marked as failure"
        assert result["may_retry"] is True
        assert result["explanation_key"] == "tbERedFlagChestPain", (
            "the correction must be returned with the miss"
        )
        assert check.care_team_signalled_at is None, "one miss must not page the care team"
    finally:
        db.close()


def test_a_retry_that_succeeds_is_understood():
    db, clinic, patient = _seed()
    try:
        check = _make(db, clinic, patient)
        db.commit()
        service.record_answer(db, check=check, option="wait")
        result = service.record_answer(db, check=check, option="stop")
        db.commit()
        assert result["correct"] is True
        assert check.status == "understood"
        assert check.care_team_signalled_at is None
    finally:
        db.close()


def test_an_invalid_option_is_rejected_without_consuming_an_attempt():
    db, clinic, patient = _seed()
    try:
        check = _make(db, clinic, patient)
        db.commit()
        with pytest.raises(service.TeachBackError):
            service.record_answer(db, check=check, option="nonsense")
        assert check.attempts == 0
    finally:
        db.close()


# ── rule 3: repeated misunderstanding is a care-team signal ───────────────


def test_repeated_misunderstanding_signals_the_care_team(monkeypatch):
    """The whole point: a patient who cannot repeat a red flag back is a clinical event."""
    db, clinic, patient = _seed()
    sent = []

    import app.services.notification_router as router

    def fake_notify(_db, event_type, **kwargs):
        sent.append((event_type, kwargs.get("severity"), kwargs.get("template_params")))
        # What the router answers when it staged a row for the treating doctor;
        # the stamp is set only then (DPB-11).
        return {"channels_succeeded": ["db_notification"], "errors": []}

    monkeypatch.setattr(router, "notify", fake_notify)
    try:
        check = _make(db, clinic, patient)
        db.commit()
        service.record_answer(db, check=check, option="continue")
        result = service.record_answer(db, check=check, option="wait")
        db.commit()

        assert result["status"] == "misunderstood"
        assert result["may_retry"] is False
        assert len(sent) == 1, f"care team notified {len(sent)} times; expected exactly once"
        event_type, severity, params = sent[0]
        assert event_type == "patient_teach_back_misunderstood"
        assert severity == "high"
        assert params["topic"] == "red_flag"
        assert check.care_team_signalled_at is not None, (
            "the record must show a human was actually told, not merely that the patient struggled"
        )
    finally:
        db.close()


def test_the_care_team_is_not_told_twice(monkeypatch):
    db, clinic, patient = _seed()
    sent = []
    import app.services.notification_router as router

    monkeypatch.setattr(
        router, "notify",
        lambda *a, **k: sent.append(1) or {"channels_succeeded": ["db_notification"], "errors": []},
    )
    try:
        check = _make(db, clinic, patient)
        db.commit()
        service.record_answer(db, check=check, option="continue")
        service.record_answer(db, check=check, option="wait")
        db.commit()
        service._signal_care_team(db, check)  # a second call must be inert
        assert len(sent) == 1
    finally:
        db.close()


def test_the_answer_survives_a_failed_notification(monkeypatch):
    """Losing the patient's answer because a notification failed is the worse outcome."""
    db, clinic, patient = _seed()
    import app.services.notification_router as router

    def boom(*_a, **_k):
        raise RuntimeError("notification service down")

    monkeypatch.setattr(router, "notify", boom)
    try:
        check = _make(db, clinic, patient)
        db.commit()
        service.record_answer(db, check=check, option="continue")
        result = service.record_answer(db, check=check, option="wait")
        db.commit()
        assert result["status"] == "misunderstood", "the answer must still be recorded"
        assert check.attempts == 2
        assert check.care_team_signalled_at is None, (
            "the signal did not go out, so it must not claim it did"
        )
    finally:
        db.close()
