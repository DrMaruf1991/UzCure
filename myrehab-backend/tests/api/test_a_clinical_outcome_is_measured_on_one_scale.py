"""Before a clinical outcome can be studied, the pain trend has to mean something.

`/api/outcomes/my/summary` is the product's clinical outcome instrument. It
averages `OutcomeAssessment.score_value` over the last seven days, averages the
seven before that, and calls the difference improving, worsening or stable.
That trend is what an outcome study would be built on, and it is wrong in three
independent ways. All three are properties of the arithmetic, not of bad data.

NO SCALE IS ENFORCED. `assessment_tool` is a nullable free-text String(100) and
`score_max` is nullable, and the average filters on `assessment_type == "pain"`
alone. Nothing stops two rows recording the same patient's pain as 7 on a
0-10 VAS and 70 on a 0-100 scale, and nothing separates them afterwards. The
average of 7 and 70 is 38.5, which is not a pain score on any instrument.

THE THRESHOLD IGNORES THE SCALE. improving/worsening is a fixed +/-1 on the
difference of those averages. On a 0-10 NPRS, 1 point is about the smallest
change a patient can report and near the accepted clinically important
difference. On a 0-100 scale it is noise. The same constant decides both.

ZERO PAIN IS NOT A RESULT -- FIXED, and this test now asserts plainly. The guard was
`if this_week_pain and last_week_pain`, and an average of exactly 0.0 is falsy in Python. A patient whose pain has gone
to nothing -- the best available outcome -- takes the else branch: trend
"stable", `avg_pain_this_week` None. The recovery is not reported as a small
improvement or a large one; it is not reported at all. This is the same shape as
the adherence instrument returning 100.0 for a patient with no tasks
(tests/api/test_adherence_measures_what_it_claims.py): a boundary value that
reads as absence.

The two scale defects are held as strict xfails, so closing either turns the suite red
and the Y[0] outcome row gets re-graded deliberately rather than because a study was
run against an instrument that could not measure. The third was closed that way: the
xfail XPASSed on fix/outcomes-summary-no-data-truth, whose repair of `_pain_trend()`
left the identical falsy test on `avg_pain_this_week` two lines below it, so the trend
read "improving" while the average it came from read None. Both lines now use
`is not None`.

Requires Postgres.
"""
import os
from datetime import timedelta

import pytest

from app.db.database import SessionLocal

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database"
    ),
]

# How long before the test's own instant (the `now_utc` fixture, read when the test runs) each row is
# stamped. Module-level datetime.now() is read at collection, minutes to hours before the run.
THIS_WEEK = timedelta(days=2)
LAST_WEEK = timedelta(days=10)
# For the two-instrument cases: which scale a patient is CURRENTLY recorded on
# has to be decidable, so those rows never share a timestamp.
EARLIER_THIS_WEEK = timedelta(days=3)


@pytest.fixture
def enrolled_patient(now_utc):
    """A patient enrolled in a clinic, reachable the way the endpoint reaches them."""
    from app.models.clinic import Clinic
    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        clinic = Clinic(name="Outcome Scale Clinic", slug="outcome-scale-clinic")
        db.add(clinic)
        db.flush()
        user = User(role="patient")
        db.add(user)
        db.flush()
        patient = Patient(
            clinic_id=clinic.id,
            user_id=user.id,
            enrollment_status="active",
            enrolled_at=now_utc,
        )
        db.add(patient)
        db.commit()
        yield {"db": db, "clinic_id": clinic.id, "user_id": user.id, "patient_id": patient.id, "now": now_utc}
    finally:
        db.close()


def _pain(ctx, value, ago, tool=None, score_max=None):
    from app.models.outcome_tracking import OutcomeAssessment

    ctx["db"].add(
        OutcomeAssessment(
            patient_id=ctx["patient_id"],
            assessed_by=ctx["user_id"],
            assessment_type="pain",
            assessment_tool=tool,
            score_value=value,
            score_max=score_max,
            assessed_at=ctx["now"] - ago,
        )
    )
    ctx["db"].commit()


def _summary(ctx):
    from types import SimpleNamespace

    from app.api.endpoints.outcomes import get_my_outcome_summary

    return get_my_outcome_summary(
        db=ctx["db"],
        clinic_id=ctx["clinic_id"],
        current_user=SimpleNamespace(id=ctx["user_id"], role="patient"),
    )


class TestTheInstrumentWorksWhenTheDataIsClean:
    def test_a_real_improvement_is_reported_as_improving(self, enrolled_patient):
        _pain(enrolled_patient, 8.0, LAST_WEEK, tool="NPRS", score_max=10)
        _pain(enrolled_patient, 4.0, THIS_WEEK, tool="NPRS", score_max=10)
        trends = _summary(enrolled_patient)["trends"]
        assert trends["pain"] == "improving"
        assert trends["avg_pain_this_week"] == 4.0
        assert trends["avg_pain_last_week"] == 8.0

    def test_a_real_worsening_is_reported_as_worsening(self, enrolled_patient):
        _pain(enrolled_patient, 3.0, LAST_WEEK, tool="NPRS", score_max=10)
        _pain(enrolled_patient, 7.0, THIS_WEEK, tool="NPRS", score_max=10)
        assert _summary(enrolled_patient)["trends"]["pain"] == "worsening"

    def test_the_latest_assessment_carries_its_tool_and_max(self, enrolled_patient):
        """The detail view does record scale -- which is what makes the average's
        failure to use it a choice rather than missing data."""
        _pain(enrolled_patient, 6.0, THIS_WEEK, tool="NPRS", score_max=10)
        latest = _summary(enrolled_patient)["assessments"]["pain"]
        assert latest["tool"] == "NPRS"
        assert latest["score_max"] == 10


class TestTheInstrumentMeasuresOnOneScale:
    def test_two_scales_are_not_averaged_together(self, enrolled_patient):
        # The same pain, recorded on two instruments: 7/10 and 70/100.
        _pain(enrolled_patient, 7.0, THIS_WEEK, tool="NPRS", score_max=10)
        _pain(enrolled_patient, 70.0, THIS_WEEK, tool="VAS-100", score_max=100)
        avg = _summary(enrolled_patient)["trends"]["avg_pain_this_week"]
        assert avg != 38.5, (
            f"averaged 7/10 with 70/100 to {avg}, which is not a pain score on "
            f"either instrument"
        )

    def test_the_threshold_respects_the_instruments_range(self, enrolled_patient):
        # 2 points on a 0-100 scale is noise; the fixed threshold calls it improvement.
        _pain(enrolled_patient, 60.0, LAST_WEEK, tool="VAS-100", score_max=100)
        _pain(enrolled_patient, 58.0, THIS_WEEK, tool="VAS-100", score_max=100)
        trend = _summary(enrolled_patient)["trends"]["pain"]
        assert trend == "stable", (
            f"a 2-point move on a 0-100 scale (2%) was reported as {trend!r}; "
            f"the same 2 points on a 0-10 scale would be a 20% change"
        )

    def test_one_tool_name_is_not_one_instrument(self, enrolled_patient):
        """`assessment_tool` is free text, so the NAME does not pin the range.

        Found by mutation: dropping the score_max clause and keeping the tool
        clause broke no test, which meant nothing here proved the range mattered.
        A clinic that writes "VAS" for both its 0-10 and its 0-100 form is the
        realistic version of this, and the tool name alone cannot separate them.
        """
        _pain(enrolled_patient, 80.0, EARLIER_THIS_WEEK, tool="VAS", score_max=100)
        _pain(enrolled_patient, 8.0, THIS_WEEK, tool="VAS", score_max=10)
        avg = _summary(enrolled_patient)["trends"]["avg_pain_this_week"]
        assert avg == 8.0, (
            f"averaged 80/100 with 8/10 to {avg}: both rows say tool='VAS', so "
            f"matching on the tool name alone still blends two scales"
        )

    def test_pain_reaching_zero_is_reported_as_improvement(self, enrolled_patient):
        _pain(enrolled_patient, 6.0, LAST_WEEK, tool="NPRS", score_max=10)
        _pain(enrolled_patient, 0.0, THIS_WEEK, tool="NPRS", score_max=10)
        trends = _summary(enrolled_patient)["trends"]
        assert trends["avg_pain_this_week"] == 0.0, (
            f"pain of 0 was reported as {trends['avg_pain_this_week']!r} -- the best "
            f"available outcome is indistinguishable from no data"
        )
        assert trends["pain"] == "improving", (
            f"pain fell from 6 to 0 and the trend reads {trends['pain']!r}"
        )


# ── the same average, written down where it cannot be recomputed ───────────
#
# `create_progress_snapshot` averages pain over the same seven days with the
# same missing filter, and then WRITES THE RESULT to progress_snapshots. The
# patient summary can be recomputed the moment the arithmetic is fixed; a
# snapshot cannot. It is the same shape as compliance_rate writing a durable 0%
# for a week nothing was scheduled -- a number that outlives the bug that made
# it, and is indistinguishable afterwards from a real measurement.


@pytest.fixture
def doctor_for(enrolled_patient):
    """A doctor who may snapshot this patient, and the snapshot call itself."""
    from types import SimpleNamespace

    from app.models.doctor_patient import DoctorPatient
    from app.models.user import User
    from app.api.endpoints.outcomes import create_progress_snapshot

    db = enrolled_patient["db"]
    doctor = User(role="doctor")
    db.add(doctor)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=enrolled_patient["clinic_id"],
            patient_id=enrolled_patient["patient_id"],
            doctor_id=doctor.id,
            role="specialist",
            status="active",
            episode_started_at=enrolled_patient["now"],
            episode_ended_at=None,
        )
    )
    db.commit()

    def snapshot(week_number=1):
        return create_progress_snapshot(
            patient_id=enrolled_patient["patient_id"],
            week_number=week_number,
            db=db,
            clinic_id=enrolled_patient["clinic_id"],
            current_user=SimpleNamespace(id=doctor.id, role="doctor"),
        )

    return snapshot


class TestTheSnapshotRecordsOneInstrumentToo:
    def test_the_stored_average_is_not_a_blend_of_two_scales(
        self, enrolled_patient, doctor_for
    ):
        _pain(enrolled_patient, 70.0, EARLIER_THIS_WEEK, tool="VAS-100", score_max=100)
        _pain(enrolled_patient, 7.0, THIS_WEEK, tool="NPRS", score_max=10)
        doctor_for()

        from app.models.outcome_tracking import ProgressSnapshot

        stored = (
            enrolled_patient["db"]
            .query(ProgressSnapshot)
            .filter(ProgressSnapshot.patient_id == enrolled_patient["patient_id"])
            .one()
        )
        assert stored.avg_pain_score == 7.0, (
            f"wrote {stored.avg_pain_score} to progress_snapshots; 7/10 is the "
            f"patient's current instrument and 38.5 is the blend of 7/10 with "
            f"70/100 -- a pain score on neither, and not recomputable once stored"
        )

    def test_the_stored_peak_is_not_the_largest_number_on_any_scale(
        self, enrolled_patient, doctor_for
    ):
        """max() across instruments is worse than the average: it does not blend,
        it simply picks whichever scale has the bigger numbers."""
        _pain(enrolled_patient, 20.0, EARLIER_THIS_WEEK, tool="VAS-100", score_max=100)
        _pain(enrolled_patient, 9.0, THIS_WEEK, tool="NPRS", score_max=10)
        doctor_for()

        from app.models.outcome_tracking import ProgressSnapshot

        stored = (
            enrolled_patient["db"]
            .query(ProgressSnapshot)
            .filter(ProgressSnapshot.patient_id == enrolled_patient["patient_id"])
            .one()
        )
        assert stored.max_pain_score == 9.0, (
            f"stored a peak of {stored.max_pain_score}: 9/10 is severe pain and "
            f"20/100 is mild, and max() across scales returns the MILD reading "
            f"purely because 20 > 9"
        )

    def test_a_clean_single_instrument_snapshot_is_unchanged(
        self, enrolled_patient, doctor_for
    ):
        """The fix is a filter, not a recalculation: one instrument, same numbers."""
        _pain(enrolled_patient, 4.0, THIS_WEEK, tool="NPRS", score_max=10)
        _pain(enrolled_patient, 8.0, THIS_WEEK, tool="NPRS", score_max=10)
        doctor_for()

        from app.models.outcome_tracking import ProgressSnapshot

        stored = (
            enrolled_patient["db"]
            .query(ProgressSnapshot)
            .filter(ProgressSnapshot.patient_id == enrolled_patient["patient_id"])
            .one()
        )
        assert stored.avg_pain_score == 6.0
        assert stored.max_pain_score == 8.0
