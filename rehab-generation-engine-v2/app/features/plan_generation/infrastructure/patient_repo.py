"""SQL implementation of PatientRepo, and the patient-history read of the Patient360 snapshot.

Generation reads the chart through one function,
patient_context_snapshot.assemble_patient360_snapshot: the patient row, baseline,
allergies, medications, labs and documents there, and the longitudinal history
tables through `SqlPatientRepo.history_context` here, each table once (ledger
C5-7). A second, parallel patient read that joined and decrypted the user's
full name and loaded allergy, comorbidity and ICD-10 lists for a caller that
used none of them is gone. Patient names reach generation only as identifiers
to withhold (worker._patient_known_identifiers).
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, exists
from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.ports import PatientRepo
from app.models.caregiver import CaregiverLink
from app.models.caregiver_observation import CaregiverObservation
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.nurse_visit import NurseVisit
from app.models.outcome_tracking import OutcomeAssessment
from app.models.patient import Patient
from app.models.patient_vital_sign import PatientVitalSign
from app.models.rehab_plan import RehabPlan
from app.services.plan_limit_service import assert_patient_can_have_new_plan

logger = logging.getLogger(__name__)


def _patient_of_clinic(patient_id: int, clinic_id: int):
    """The clinic predicate every patient-history read must carry.

    Nine of the eleven reads in `_load_extras` filtered on `patient_id` alone
    and justified it by ordering: `get_for_generation` had already resolved the
    patient by (patient_id, clinic_id). Ordering is not a predicate. It makes
    each read depend on an earlier call having happened, having been given the
    same two arguments, and having been checked — and it leaves the query itself
    with nothing for a row-level policy to enforce, which is what the
    2026-09-03 adversarial audit found: inside the worker the query predicate
    was the only tenancy that existed, and nine of eleven queries had none.

    `patients` is the only table in this read set that knows the tenant (none of
    the nine history tables carries a `clinic_id` column), so it is where the
    condition has to live. Written as EXISTS rather than a JOIN because
    `patients.id` is unique — a join could not multiply rows, but it would
    change the FROM shape of eleven queries to obtain no columns.
    """
    return exists().where(and_(Patient.id == patient_id, Patient.clinic_id == clinic_id))


class SqlPatientRepo(PatientRepo):
    def __init__(self, db: Session, *, history_limit: int | None = 30):
        self._db = db
        self._history_limit = history_limit

    async def doctor_has_patient(self, *, doctor_id: int, patient_id: int, clinic_id: int) -> bool:
        def _query() -> bool:
            return (
                self._db.query(DoctorPatient.id)
                .filter(
                    active_assignment_filter(
                        doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
                    ),
                )
                .first()
                is not None
            )

        return await db_in_thread(_query)

    async def can_add_new_plan(self, *, patient_id: int) -> bool:
        def _check() -> bool:
            try:
                assert_patient_can_have_new_plan(self._db, patient_id)
                return True
            except Exception:
                return False

        return await db_in_thread(_check)

    def history_context(self, *, patient_id: int, clinic_id: int) -> dict[str, object]:
        """The patient's longitudinal history tables, as recorded, for the Patient360 snapshot.

        Synchronous: the snapshot calls it inside its own database thread, beside
        the patient, baseline, allergy, medication and lab reads it makes itself,
        so each table is read once per generation (ledger C5-7). It reads no
        `patients` or `users` row: no name is loaded or decrypted for generation.

        Fail closed: a DB error is propagated after a PHI-free log line; an empty
        table is an empty list, never "could not be loaded".

        Tenancy: every read carries a clinic predicate. None of these tables has
        a `clinic_id` column except `rehab_plans`, so the predicate is an EXISTS
        against `patients` -- see `_patient_of_clinic` for why an earlier
        "already resolved by (patient_id, clinic_id)" argument was not one.

        What this does NOT close: a patient whose `patients.clinic_id` has been
        changed. These history tables record no clinic of their own, so rows
        clinic A authored remain attached to the patient and clinic B reads them
        -- while `rehab_plans`, which does carry a clinic, goes blank at the same
        boundary. Closing that needs either a clinic column on these tables and
        every writer in the application, or a clinical decision about which of a
        transferred patient's records follow them; neither is a change this
        repository can make on its own.
        """
        in_clinic = _patient_of_clinic(patient_id, clinic_id)
        try:
            daily_logs = (
                self._db.query(DailyLog)
                .filter(DailyLog.patient_id == patient_id, in_clinic)
                .order_by(DailyLog.log_date.desc(), DailyLog.id.desc())
                .limit(self._history_limit)
                .all()
            )
            outcomes = (
                self._db.query(OutcomeAssessment)
                .filter(OutcomeAssessment.patient_id == patient_id, in_clinic)
                .order_by(OutcomeAssessment.assessed_at.desc(), OutcomeAssessment.id.desc())
                .limit(self._history_limit)
                .all()
            )
            plans = (
                self._db.query(RehabPlan)
                .filter(
                    RehabPlan.patient_id == patient_id,
                    RehabPlan.clinic_id == clinic_id,
                    in_clinic,
                )
                .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
                .limit(None if self._history_limit is None else 10)
                .all()
            )
            caregivers = (
                self._db.query(CaregiverLink)
                .filter(
                    CaregiverLink.patient_id == patient_id,
                    CaregiverLink.is_active.is_(True),
                    in_clinic,
                )
                .all()
            )
            vitals = (
                self._db.query(PatientVitalSign)
                .filter(PatientVitalSign.patient_id == patient_id, in_clinic)
                .order_by(PatientVitalSign.recorded_at.desc(), PatientVitalSign.id.desc())
                .limit(self._history_limit)
                .all()
            )
            caregiver_observations = (
                self._db.query(CaregiverObservation)
                .filter(
                    CaregiverObservation.patient_id == patient_id,
                    CaregiverObservation.visible_to_doctor.is_(True),
                    in_clinic,
                )
                .order_by(
                    CaregiverObservation.observation_date.desc(),
                    CaregiverObservation.id.desc(),
                )
                .limit(self._history_limit)
                .all()
            )
            nurse_visits = (
                self._db.query(NurseVisit)
                .filter(NurseVisit.patient_id == patient_id, in_clinic)
                .order_by(NurseVisit.scheduled_date.desc(), NurseVisit.id.desc())
                .limit(self._history_limit)
                .all()
            )
        except Exception:
            # PHI: never log the loaded rows -- only that the load failed.
            logger.exception("patient_history_load_failed patient_id=%d", patient_id)
            raise
        return _build_clinical_context(
            daily_logs=daily_logs,
            outcomes=outcomes,
            plans=plans,
            caregivers=caregivers,
            vitals=vitals,
            caregiver_observations=caregiver_observations,
            nurse_visits=nurse_visits,
        )


# Columns of patient_vital_signs that are not a fact about the reading: the
# row, patient, recorder and device identities and the audit insert time
# (`recorded_at` is when the reading was taken). Every other column is sent.
# A hand-written list of 13 columns dropped `bmi`, `map_mmhg` and the device's
# `measurement_quality` flag before Call 1 (OM-86 / E5-6).
_VITAL_RECORD_ONLY_COLUMNS = frozenset({"id", "patient_id", "recorded_by", "device_id", "created_at"})


def _vital_entry(row: PatientVitalSign) -> dict[str, object]:
    entry: dict[str, object] = {}
    for column in PatientVitalSign.__table__.columns:
        if column.key in _VITAL_RECORD_ONLY_COLUMNS:
            continue
        value = getattr(row, column.key, None)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif isinstance(value, Decimal):
            value = str(value)
        entry[column.key] = value
    return entry


def _build_clinical_context(
    *,
    daily_logs: list[DailyLog] | None = None,
    outcomes: list[OutcomeAssessment] | None = None,
    plans: list[RehabPlan] | None = None,
    caregivers: list[CaregiverLink] | None = None,
    vitals: list[PatientVitalSign] | None = None,
    caregiver_observations: list[CaregiverObservation] | None = None,
    nurse_visits: list[NurseVisit] | None = None,
) -> dict[str, object]:
    """Serialize recorded history without interpreting or completing it.

    The baseline and the labs are not here: the snapshot reads those tables
    itself and sends each row as its own cited source (ledger C5-7).
    """
    context: dict[str, object] = {}
    if daily_logs:
        context["recent_daily_logs"] = [
            {
                "log_date": row.log_date.isoformat(),
                "pain_score": row.pain_score,
                "pain_location": row.pain_location,
                "pain_notes": row.pain_notes,
                "fatigue_level": row.fatigue_level,
                "has_swelling": row.has_swelling,
                "swelling_location": row.swelling_location,
                "felt_safe": row.felt_safe,
                "something_wrong": row.something_wrong,
                "something_wrong_description": row.something_wrong_description,
                "tasks_assigned": row.tasks_assigned,
                "tasks_completed": row.tasks_completed,
                "mood_score": row.mood_score,
                "notes": row.notes,
                "flare_type": row.flare_type,
                "flare_reason": row.flare_reason,
            }
            for row in daily_logs
        ]
    if outcomes:
        context["recent_outcomes"] = [
            {
                "assessment_type": row.assessment_type,
                "assessment_tool": row.assessment_tool,
                "score_value": row.score_value,
                "score_max": row.score_max,
                "score_unit": row.score_unit,
                "body_region": row.body_region,
                "side": row.side,
                "notes": row.notes,
                "assessed_at": row.assessed_at.isoformat() if row.assessed_at else None,
            }
            for row in outcomes
        ]
    if plans:
        context["prior_plan_versions"] = [
            {
                "version_number": row.version_number,
                "status": row.status,
                "is_current_version": row.is_current_version,
                "is_approved": row.is_approved,
                "approved_at": row.approved_at.isoformat() if row.approved_at else None,
                "diagnosis": row.diagnosis,
                "diagnosis_stage": row.diagnosis_stage,
                "current_phase_number": row.current_phase_number,
                "baseline_mobility": row.baseline_mobility,
                "baseline_pain_score": row.baseline_pain_score,
                "baseline_adl_score": row.baseline_adl_score,
                "baseline_endurance": row.baseline_endurance,
                "fall_risk": row.fall_risk,
                "osteoporosis_risk": row.osteoporosis_risk,
                "frailty_risk": row.frailty_risk,
                "bleeding_risk": row.bleeding_risk,
                "weight_bearing_status": row.weight_bearing_status,
                "rom_restrictions": row.rom_restrictions,
                "activity_precautions": row.activity_precautions,
                "red_flags": row.red_flags,
                "stop_criteria": row.stop_criteria,
                "emergency_protocol": row.emergency_protocol,
            }
            for row in plans
        ]
    if caregivers:
        context["caregiver_support"] = [
            {
                "relation_type": row.relation_type,
                "can_view_exercises": row.can_view_exercises,
                "can_receive_alerts": row.can_receive_alerts,
                "can_log_exercises": row.can_log_exercises,
                "accepted": row.accepted_at is not None,
            }
            for row in caregivers
        ]
    if vitals:
        context["recent_vitals"] = [_vital_entry(row) for row in vitals]
    if caregiver_observations:
        context["caregiver_observations"] = [
            {
                "observation_date": row.observation_date.isoformat(),
                "observation_text": row.observation_text,
            }
            for row in caregiver_observations
        ]
    if nurse_visits:
        context["nurse_visits"] = [
            {
                "visit_type": row.visit_type,
                "scheduled_date": row.scheduled_date.isoformat(),
                "scheduled_time": row.scheduled_time,
                "status": row.status,
                "priority": row.priority,
                "notes": row.notes,
                "outcome": row.outcome,
                "vitals": row.vitals,
                "completed_at": row.completed_at.isoformat() if row.completed_at else None,
            }
            for row in nurse_visits
        ]
    return context


def _compute_age(dob: date | None) -> int | None:
    """Age on the CLINIC's calendar day (ledger E2-8).

    `date.today()` is the container's UTC date: between 00:00 and 05:00
    Tashkent on the patient's birthday Call 1 was told an age one year low.
    """
    if dob is None:
        return None
    from app.core.clinic_time import clinic_today

    today = clinic_today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
