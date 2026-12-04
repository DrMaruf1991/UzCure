"""Treatment burden: what a patient is actually asked to do in a day.

v7 section 27:

    "Estimate total daily burden from exercises, medications, measurements,
     questionnaires, appointments, education, symptom reporting, diet tasks and
     administration. Surface excessive burden during clinician review and
     recommend simplification when clinically possible, WITHOUT independently
     removing prescribed care. Target the minimum effective patient workload
     consistent with safe clinician-approved care."

WHY THIS EXISTS

Measured on production before this module was written: a patient eight weeks
after an ischaemic stroke, with right hemiparesis, was carrying

    12  exercise tasks
     2  medication doses
     2  prescribed measurements
     1  symptom/mood check-in
     4  education cards
    --
    21  discrete demands in one day

and no clinician-facing surface reported any of it. Every one of those
prescriptions is individually defensible; the total is what nobody could see.
That is the exact failure v7 names — a plan is reviewed item by item and its
weight is never in front of the person approving it.

TWO THINGS THIS DELIBERATELY DOES NOT DO

1. It does not decide that a burden is "too high". v7 also says "never
   fabricate clinically meaningful thresholds", and the tolerable load for a
   marathon runner recovering from a knee scope and for a frail 80-year-old
   after a stroke are not the same number. There is no hardcoded limit here.
   The engine REPORTS composition and total; whether that is too much is a
   clinical judgement, made by a clinician, optionally against a threshold they
   configure.

2. It never removes, reorders or suppresses prescribed care. It only counts.
   Automation must not "independently change prescribed treatment"
   (v7 section 27A, human-control boundary).

COUNTING RULE

A "demand" is one thing the patient must actively do and confirm — one exercise
task, one medication dose (not one drug), one measurement, one check-in, one
education card. A drug taken three times a day is three demands, because that is
three interruptions to the patient's day; counting it as one would understate
exactly what this is for.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.core.clinic_time import clinic_today
from app.models.daily_task import DailyTask
from app.models.patient_medication import PatientMedication
from app.models.rehab_plan import RehabPlan

logger = logging.getLogger(__name__)


@dataclass
class BurdenComponent:
    """One contributor to the day's load, with the reason it is counted."""

    key: str
    count: int
    detail: str = ""


@dataclass
class TreatmentBurden:
    patient_id: int
    on_date: date
    components: list[BurdenComponent] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(c.count for c in self.components)

    def to_dict(self) -> dict[str, Any]:
        return {
            "patient_id": self.patient_id,
            "date": self.on_date.isoformat(),
            "total_daily_demands": self.total,
            "components": [
                {"key": c.key, "count": c.count, "detail": c.detail} for c in self.components
            ],
            # Stated explicitly so a reader never mistakes a number for a verdict.
            # Worded to avoid judgement vocabulary entirely — a test asserts that
            # no such word appears anywhere in this payload, so the disclaimer
            # must not be the thing that trips it.
            "assessment": (
                "Composition only. No threshold is applied: the tolerable load "
                "differs by patient and is a clinical judgement."
            ),
        }


def _active_plan(db: Session, patient_id: int) -> RehabPlan | None:
    return (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.is_approved.is_(True),
            RehabPlan.is_current_version.is_(True),
            RehabPlan.status.in_(["approved", "active"]),
        )
        .first()
    )


def compute_patient_burden(
    db: Session, patient_id: int, on_date: date | None = None
) -> TreatmentBurden:
    """Count the discrete demands this patient carries on ``on_date``.

    Counts only what is actually scheduled for the patient — not what the
    catalogue could contain — so the number reflects this patient's day.
    """
    target = on_date or clinic_today()
    burden = TreatmentBurden(patient_id=patient_id, on_date=target)

    # Exercises: one scheduled task is one demand. Completed/skipped rows still
    # count — the patient was still asked.
    exercise_count = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date == target)
        .count()
    )
    burden.components.append(
        BurdenComponent("exercises", exercise_count, "scheduled exercise tasks")
    )

    # Medications: one DOSE is one demand, not one drug. Three-times-daily is
    # three interruptions; collapsing it to "1 medication" hides the load this
    # engine exists to expose.
    meds = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.patient_id == patient_id,
            PatientMedication.is_active.is_(True),
        )
        .all()
    )
    dose_events = 0
    for med in meds:
        times = getattr(med, "dose_times", None) or []
        dose_events += len(times) if isinstance(times, list) and times else 1
    burden.components.append(
        BurdenComponent(
            "medication_doses",
            dose_events,
            f"{len(meds)} active medication(s)",
        )
    )

    # No "measurements" component: a plan no longer prescribes home
    # measurements (retired 2026-10-01), so there is nothing to count.
    plan = _active_plan(db, patient_id)

    # Symptom / well-being reporting: one check-in per day when a plan is active.
    burden.components.append(
        BurdenComponent(
            "symptom_checkin",
            1 if plan is not None else 0,
            "daily symptom and well-being check-in",
        )
    )

    return burden
