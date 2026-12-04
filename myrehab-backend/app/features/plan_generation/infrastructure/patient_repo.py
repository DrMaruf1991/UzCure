"""SQL implementation of PatientRepo.

Reads from `patients`, `doctor_patient`, plus the real structured-context
tables for allergies / comorbidities / known medications:
  - comorbidities ← baseline_assessments.comorbidities (List[str])
  - known_medications ← patient_medications.drug_name (active) UNION
    baseline_assessments.medications[].name
  - allergies ← patient_allergies.allergen
PHI is decrypted at this boundary and surfaced in
`PatientSnapshot.display_name` / `.diagnosis`.
"""

from __future__ import annotations

import re

import logging
from datetime import date

from sqlalchemy import and_, exists
from sqlalchemy.orm import Session, joinedload

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.ports import PatientRepo, PatientSnapshot
from app.features.plan_generation.domain import PlanLanguage
from app.models.baseline_assessment import BaselineAssessment
from app.models.caregiver import CaregiverLink
from app.models.caregiver_observation import CaregiverObservation
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.nurse_visit import NurseVisit
from app.models.outcome_tracking import OutcomeAssessment
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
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

    async def get_for_generation(
        self, *, patient_id: int, clinic_id: int
    ) -> PatientSnapshot | None:
        def _query() -> Patient | None:
            return (
                self._db.query(Patient)
                .options(joinedload(Patient.user))
                .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
                .first()
            )

        row = await db_in_thread(_query)
        if row is None:
            return None

        primary_lang = _resolve_primary_language(row)
        age = _compute_age(getattr(row, "date_of_birth", None))

        allergies, comorbidities, known_meds, icd10, clinical_context = await self._load_extras(
            patient_id, clinic_id
        )

        display_name = (row.user.full_name if row.user else None) or ""
        display_name = display_name.strip()
        diagnosis = (getattr(row, "diagnosis", None) or "").strip() or None
        gender = getattr(row, "gender", None)

        return PatientSnapshot(
            patient_id=row.id,
            display_name=display_name,
            primary_language=primary_lang,
            gender=gender,
            age_years=age,
            diagnosis=diagnosis,
            allergies=allergies,
            comorbidities=comorbidities,
            known_medications=known_meds,
            icd10_code=icd10,
            clinical_context=clinical_context,
        )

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

    async def _load_extras(
        self, patient_id: int, clinic_id: int
    ) -> tuple[list[str], list[str], list[str], str | None, dict[str, object]]:
        """Load safety data and longitudinal clinical context from real tables.

        Fail closed: a DB error is propagated after a
        PHI-free audit log. Empty lists mean the query succeeded and the record
        contains no entries; they must never mean that safety data could not be
        loaded.

        Tenancy: every one of the eleven reads carries a clinic predicate. Nine
        of these tables have no `clinic_id` column, so the predicate is an
        EXISTS against `patients` — see `_patient_of_clinic` for why the earlier
        "already resolved by (patient_id, clinic_id)" argument was not one.

        What this does NOT close: a patient whose `patients.clinic_id` has been
        changed. The nine history tables record no clinic of their own, so rows
        clinic A authored remain attached to the patient and clinic B reads them
        — while `patient_medications` and `rehab_plans`, which do carry a
        clinic, go blank at the same boundary. Closing that needs either a
        clinic column on nine tables and every writer in the application, or a
        clinical decision about which of a transferred patient's records follow
        them; neither is a change this repository can make on its own.
        """

        in_clinic = _patient_of_clinic(patient_id, clinic_id)

        def _query() -> tuple[list[str], list[str], list[str], str | None, dict[str, object]]:
            baseline = (
                self._db.query(BaselineAssessment)
                .filter(BaselineAssessment.patient_id == patient_id, in_clinic)
                .first()
            )
            comorbidities = _clean_terms(baseline.comorbidities if baseline else None)
            baseline_meds = _extract_med_names(baseline.medications) if baseline else []
            icd10 = _clean_icd10(baseline.diagnosis_icd10 if baseline else None)

            med_rows = (
                self._db.query(PatientMedication.drug_name)
                .filter(
                    PatientMedication.patient_id == patient_id,
                    PatientMedication.clinic_id == clinic_id,
                    PatientMedication.is_active.is_(True),
                    in_clinic,
                )
                .all()
            )
            patient_meds = _clean_terms([r.drug_name for r in med_rows])
            known_meds = _dedupe(patient_meds + baseline_meds)

            allergy_rows = (
                self._db.query(PatientAllergy.allergen)
                .filter(PatientAllergy.patient_id == patient_id, in_clinic)
                .all()
            )
            allergies = _clean_terms([r.allergen for r in allergy_rows])

            lab_rows = (
                self._db.query(PatientLabResult)
                .filter(
                    PatientLabResult.patient_id == patient_id,
                    PatientLabResult.is_current.is_(True),
                    in_clinic,
                )
                .order_by(PatientLabResult.collected_at.desc(), PatientLabResult.id.desc())
                .all()
            )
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
            clinical_context = _build_clinical_context(
                baseline,
                lab_rows,
                daily_logs=daily_logs,
                outcomes=outcomes,
                plans=plans,
                caregivers=caregivers,
                vitals=vitals,
                caregiver_observations=caregiver_observations,
                nurse_visits=nurse_visits,
            )

            return (allergies, comorbidities, known_meds, icd10, clinical_context)

        try:
            return await db_in_thread(_query)
        except Exception:
            # PHI: never log the loaded terms — only that the load failed.
            logger.exception("patient_extras_load_failed patient_id=%d", patient_id)
            raise


_ICD10_RE = re.compile(r"^[A-TV-Z][0-9][0-9AB](?:\.[0-9A-TV-Z]{1,4})?$", re.IGNORECASE)


def _build_clinical_context(
    baseline: BaselineAssessment | None,
    lab_rows: list[PatientLabResult],
    *,
    daily_logs: list[DailyLog] | None = None,
    outcomes: list[OutcomeAssessment] | None = None,
    plans: list[RehabPlan] | None = None,
    caregivers: list[CaregiverLink] | None = None,
    vitals: list[PatientVitalSign] | None = None,
    caregiver_observations: list[CaregiverObservation] | None = None,
    nurse_visits: list[NurseVisit] | None = None,
) -> dict[str, object]:
    """Serialize recorded facts without interpreting or completing them."""
    context: dict[str, object] = {}
    if baseline is not None:
        for field_name in (
            "primary_diagnosis",
            "diagnosis_date",
            "diagnosis_details",
            "secondary_diagnoses",
            "functional_level",
            "mobility_status",
            "baseline_pain",
            "baseline_function",
            "red_flags",
            "red_flags_notes",
            "absolute_contraindications",
            "relative_contraindications",
            "comorbidities_details",
            "safety_thresholds",
            "patient_goals",
            "clinical_goals",
            "modified_rankin_scale",
            "modified_ashworth_scale",
            "barthel_index",
            "borg_dyspnea_baseline",
            "sitting_balance_seconds",
            "standing_balance_seconds",
            "transfer_level",
            "walking_distance_meters",
            "walking_aid",
            "bladder_status",
            "stroke_specific",
            "cardiac_specific",
        ):
            value = getattr(baseline, field_name, None)
            if value is not None and value != "" and value != [] and value != {}:
                context[field_name] = value.isoformat() if hasattr(value, "isoformat") else value

    if lab_rows:
        context["current_labs"] = [
            {
                "test_name": row.test_name,
                "loinc_code": row.loinc_code,
                "value": str(row.value),
                "unit": row.unit,
                "reference_min": str(row.reference_min) if row.reference_min is not None else None,
                "reference_max": str(row.reference_max) if row.reference_max is not None else None,
                "is_abnormal": bool(row.is_abnormal),
                "abnormal_direction": row.abnormal_direction,
                "collected_at": row.collected_at.isoformat() if row.collected_at else None,
                "reported_by": row.reported_by,
            }
            for row in lab_rows
        ]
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
        context["recent_vitals"] = [
            {
                "systolic_bp": row.systolic_bp,
                "diastolic_bp": row.diastolic_bp,
                "heart_rate": row.heart_rate,
                "respiratory_rate": row.respiratory_rate,
                "temperature": str(row.temperature) if row.temperature is not None else None,
                "spo2": row.spo2,
                "blood_glucose": str(row.blood_glucose) if row.blood_glucose is not None else None,
                "weight_kg": str(row.weight_kg) if row.weight_kg is not None else None,
                "height_cm": str(row.height_cm) if row.height_cm is not None else None,
                "position": row.position,
                "is_resting": row.is_resting,
                "notes": row.notes,
                "recorded_at": row.recorded_at.isoformat() if row.recorded_at else None,
            }
            for row in vitals
        ]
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


def _clean_icd10(raw: object) -> str | None:
    """Accept a stored ICD-10 code, or None. Never derive one.

    Validation is STRUCTURAL (the ICD-10 code grammar), not clinical: it checks
    the shape of a code, it does not know what any code means. Free text that
    merely looks like a diagnosis is rejected rather than passed through — the
    downstream MeSH mapper keys on a real code, and feeding it prose would put
    the evidence search back on the free-text path it is meant to replace.

    Deriving a code from a diagnosis string would be clinical coding, not data
    plumbing: a wrong code silently redirects the entire literature search to
    another disease, and no downstream check would catch it. Codes come from the
    clinician (POST /api/baseline) or not at all.
    """
    if not isinstance(raw, str):
        return None
    val = raw.strip().upper()
    if not val or not _ICD10_RE.match(val):
        return None
    return val


def _resolve_primary_language(row: Patient) -> PlanLanguage | None:
    raw = getattr(row, "primary_language", None)
    if not raw:
        return None
    return PlanLanguage.from_str(str(raw))


def _compute_age(dob: date | None) -> int | None:
    if dob is None:
        return None
    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _clean_terms(value: object) -> list[str]:
    """Normalize a JSON/text field into a deduped, lowercased list[str].

    Accepts list[str], comma-separated str, or None. Empty / blank entries are
    dropped. Order is preserved (first occurrence wins) so the result is stable.
    """
    if isinstance(value, list):
        items = [str(v).strip() for v in value]
    elif isinstance(value, str) and value.strip():
        items = [s.strip() for s in value.split(",")]
    else:
        return []
    return _dedupe([s.lower() for s in items if s])


def _extract_med_names(medications: object) -> list[str]:
    """Pull drug names out of a baseline `medications` JSON value.

    Baseline stores medications as list[dict] with a `name` (or `drug_name`)
    key (see plan_approval). Tolerates plain strings
    and missing keys. Returns deduped, lowercased names.
    """
    if not isinstance(medications, list):
        return _clean_terms(medications)
    names: list[str] = []
    for entry in medications:
        if isinstance(entry, dict):
            name = entry.get("name") or entry.get("drug_name") or ""
        else:
            name = str(entry)
        name = name.strip()
        if name:
            names.append(name.lower())
    return _dedupe(names)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out
