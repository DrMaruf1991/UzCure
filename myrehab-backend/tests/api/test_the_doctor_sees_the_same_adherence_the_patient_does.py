"""One patient, one week, three surfaces that disagree about their adherence.

`/api/outcomes/my/summary` was repaired: `_compliance_summary()` returns
`rate: None` when nothing was scheduled, because no scheduled task is no
adherence measurement, and `_pain_trend()` plus the `avg_pain_*` fields use
`is not None` so an average of exactly 0.0 -- the best outcome the instrument
can record -- is not mistaken for a missing reading.

Two siblings in the same file were left behind, and they are the two that
matter most: the one a DOCTOR reads, and the one that is WRITTEN DOWN.

FIRST, THE DOCTOR'S VIEW DOES NOT SHOW ADHERENCE AT ALL. The handler for
`/api/outcomes/patient/{id}/summary` returns a key named `compliance_rate`, but
its `response_model=OutcomeSummaryResponse` declares only `patient_id`,
`assessments`, `summary`, `compliance` and `trends`, and -- unlike most models
in that module -- carries no `ConfigDict(extra="allow")`. FastAPI serialises the
return value through the model, so the key is dropped before it reaches the
client. The doctor's outcome summary does not report low adherence, or zero
adherence; it reports none, and the response is a well-formed 200 that says so
nowhere. `DailyLogStatsResponse`, eleven lines above it in the same file, was
already fixed for precisely this ("they were dropped when only the flat fields
were declared") -- the same bug, caught once, not swept.

SECOND, BOTH SIBLINGS STILL READ ZERO WHERE THE PATIENT'S VIEW READS UNKNOWN.
The doctor's summary and `create_progress_snapshot` both compute
`round(completed / total * 100, 1) if total > 0 else 0`. A patient with nothing
scheduled -- plan never delivered, task generation failed -- is reported as 0%
adherent rather than unmeasured, which is the mirror of the defect Y[1] records
on the other side (`get_patient_adherence` returning a literal 100.0 for the
same empty window). The patient's own screen now says "not measured" while the
doctor's says "0%", for the same patient in the same week.

THIRD, AND THE ONLY ONE THAT IS DURABLE: `create_progress_snapshot` persists
`avg_pain_score=round(avg_pain, 1) if avg_pain else None`. An average of
exactly 0.0 is falsy, so the week a patient's pain reached zero is written into
`progress_snapshots` as NULL -- indistinguishable, forever, from a week nobody
assessed them. The column is `nullable=True` and the distinction it exists to
carry is thrown away at the one point where the record stops being a screen and
becomes history.

The response-contract test below is pure. The rest need Postgres.
"""
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.db.database import SessionLocal
from app.schemas.responses import OutcomeSummaryResponse

# How long before the test's own instant (the `now_utc` fixture, read when the test runs) each row is
# stamped. Module-level datetime.now() is read at collection, minutes to hours before the run.
THIS_WEEK = timedelta(days=2)


# ── The response contract ───────────────────────────────────────────────────
#
# Pure: no database, no network. This is what FastAPI does to the handler's
# return value on the way out, and it is where the doctor's number disappears.


def test_the_doctor_summary_keeps_the_adherence_it_computed():
    """Serialise the handler's exact shape the way the framework does."""
    handler_returned = {
        "patient_id": 1,
        "assessments": {},
        "compliance_rate": 42.9,
    }
    served = OutcomeSummaryResponse(**handler_returned).model_dump()
    assert "compliance_rate" in served, (
        "the handler computed compliance_rate and the response model dropped it; "
        "the doctor's outcome summary reports adherence nowhere"
    )
    assert served["compliance_rate"] == 42.9


def test_an_unmeasured_week_survives_serialisation_as_null():
    """None must reach the client as null, not vanish into the same silence as
    a dropped field. A client cannot tell those apart, and they mean opposite
    things: "we have not measured this" versus "this endpoint has no such
    concept"."""
    served = OutcomeSummaryResponse(
        patient_id=1, assessments={}, compliance_rate=None
    ).model_dump()
    assert "compliance_rate" in served
    assert served["compliance_rate"] is None


# ── The boundaries, against the database ────────────────────────────────────

integration = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database"
    ),
]


@pytest.fixture
def doctor_and_patient(now_utc):
    """A doctor with a live assignment to a patient, which is what both
    endpoints check before they will answer."""
    from app.models.clinic import Clinic
    from app.models.doctor_patient import DoctorPatient
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Adherence Parity Clinic", slug="adherence-parity-clinic")
        db.add(clinic)
        db.flush()

        patient_user = User(role="patient")
        doctor_user = User(role="doctor")
        db.add_all([patient_user, doctor_user])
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
                clinic_id=clinic.id,
                patient_id=patient.id,
                doctor_id=doctor_user.id,
                role="specialist",
                status="active",
                episode_started_at=now_utc,
                episode_ended_at=None,
            )
        )
        db.commit()
        yield {
            "db": db,
            "clinic_id": clinic.id,
            "patient_id": patient.id,
            "doctor_id": doctor_user.id,
            "patient_user_id": patient_user.id,
            "now": now_utc,
        }
    finally:
        db.close()


def _pain(ctx, value, ago):
    from app.models.outcome_tracking import OutcomeAssessment

    ctx["db"].add(
        OutcomeAssessment(
            patient_id=ctx["patient_id"],
            assessed_by=ctx["patient_user_id"],
            assessment_type="pain",
            assessment_tool="NPRS",
            score_value=value,
            score_max=10,
            assessed_at=ctx["now"] - ago,
        )
    )
    ctx["db"].commit()


def _doctor_summary(ctx):
    from app.api.endpoints.outcomes import get_patient_outcome_summary

    return get_patient_outcome_summary(
        patient_id=ctx["patient_id"],
        db=ctx["db"],
        clinic_id=ctx["clinic_id"],
        current_user=SimpleNamespace(id=ctx["doctor_id"], role="doctor"),
    )


def _patient_summary(ctx):
    from app.api.endpoints.outcomes import get_my_outcome_summary

    return get_my_outcome_summary(
        db=ctx["db"],
        clinic_id=ctx["clinic_id"],
        current_user=SimpleNamespace(id=ctx["patient_user_id"], role="patient"),
    )


def _snapshot(ctx, week_number=1):
    from app.api.endpoints.outcomes import create_progress_snapshot
    from app.models.outcome_tracking import ProgressSnapshot

    created = create_progress_snapshot(
        patient_id=ctx["patient_id"],
        week_number=week_number,
        db=ctx["db"],
        clinic_id=ctx["clinic_id"],
        current_user=SimpleNamespace(id=ctx["doctor_id"], role="doctor"),
    )
    # Read the persisted row back, not the handler's return value. The whole
    # point of this surface is what ends up in the table.
    return ctx["db"].query(ProgressSnapshot).filter_by(id=created["id"]).one()


class TestNothingScheduledIsNotZeroAdherence:
    pytestmark = integration

    def test_the_doctor_and_the_patient_agree(self, doctor_and_patient):
        """The same patient, the same empty week, read from both sides."""
        doctor = _doctor_summary(doctor_and_patient)["compliance_rate"]
        patient = _patient_summary(doctor_and_patient)["compliance"]["rate"]
        assert doctor == patient, (
            f"the doctor is shown {doctor!r} and the patient {patient!r} for the "
            f"same week in which nothing was scheduled"
        )

    def test_the_doctor_is_told_it_is_unmeasured(self, doctor_and_patient):
        rate = _doctor_summary(doctor_and_patient)["compliance_rate"]
        assert rate is None, (
            f"no task was scheduled and the doctor's summary reports {rate!r} "
            f"adherence; an undelivered plan reads as a non-adherent patient"
        )

    def test_the_snapshot_records_it_as_unmeasured(self, doctor_and_patient):
        """Durable: this row is the clinical history, not a screen."""
        snap = _snapshot(doctor_and_patient)
        assert snap.exercises_prescribed == 0
        assert snap.compliance_rate is None, (
            f"persisted compliance_rate={snap.compliance_rate!r} for a week with "
            f"nothing scheduled; the record cannot later be distinguished from a "
            f"patient who completed none of the work they were given"
        )


class TestZeroPainIsTheBestOutcomeNotAMissingOne:
    pytestmark = integration

    def test_the_snapshot_records_a_pain_of_zero(self, doctor_and_patient):
        _pain(doctor_and_patient, 0.0, THIS_WEEK)
        snap = _snapshot(doctor_and_patient)
        assert snap.avg_pain_score == 0.0, (
            f"a week of assessments averaging exactly 0.0 was persisted as "
            f"{snap.avg_pain_score!r}; the week this patient's pain reached zero "
            f"is indistinguishable in the record from a week nobody assessed them"
        )

    def test_a_nonzero_pain_still_records(self, doctor_and_patient):
        """The control. A fix that wrote 0.0 for everything would pass the test
        above and be a worse bug than the one it replaced."""
        _pain(doctor_and_patient, 6.0, THIS_WEEK)
        assert _snapshot(doctor_and_patient).avg_pain_score == 6.0

    def test_no_assessment_at_all_is_still_null(self, doctor_and_patient):
        """And the genuine absence must stay absent."""
        assert _snapshot(doctor_and_patient).avg_pain_score is None
