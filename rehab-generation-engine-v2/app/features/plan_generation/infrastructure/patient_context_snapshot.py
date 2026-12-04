"""Authoritative Patient360 sources captured at the enqueue boundary.

No semantic model is used and the submitted case is never rewritten. A snapshot
contains separately cited chart sources with recorded time/status. Current
flags, historical baselines and unreconciled medication proposals remain
distinguishable; the server does not infer today's clinical truth from them.

WHAT EACH SOURCE CARRIES, AND WHY IT IS PROSE. Every source is rendered as
labelled English lines holding only the clinically material columns of its
table. The earlier renderer dumped every non-identity column of every row as
indented JSON, so layer 1 received (and quoted, and the doctor's review then
displayed under "What the case states") app permissions and preferences:
staging job 3461c1af (2026-09-29, backend bdc0f7c7) filed `"primary_language":
"uz"` as the patient's diagnosis because `diagnosis_as_recorded` was null, and
listed the caregiver link's `can_log_exercises`/`accepted` flags under home
and social context. A language setting is not a chart fact and a login
permission is not caregiver availability. The allow-lists below name what a
rehabilitation plan and its safety checks can use; nothing else leaves the
chart. Rendering is deterministic (fixed field order, sorted nested keys) so
the content fingerprint stays stable, and every line is quotable verbatim by
the deterministic fact gate.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.core.db_thread import db_in_thread
from app.features.plan_generation.domain.errors import (
    ClinicalDocumentUnavailable,
    PatientNotFound,
    TenancyViolation,
)
from app.features.plan_generation.infrastructure.patient_repo import (
    SqlPatientRepo,
    _compute_age,
    _patient_of_clinic,
)


SNAPSHOT_SCHEMA = "patient360-generation-sources/1"
_IDENTITY_FIELDS = frozenset(
    {
        "id",
        "patient_id",
        "clinic_id",
        "doctor_id",
        "user_id",
        "caregiver_id",
        "nurse_id",
        "created_by",
        "created_by_id",
        "updated_by",
        "entered_by",
        "reported_by",
        "recorded_by",
        "performed_by",
        "full_name",
        "patient_name",
        "first_name",
        "last_name",
        "phone",
        "email",
        "address",
    }
)

# Per-kind allow-lists: (column, English label) in clinical reading order.
# A column absent here is not sent. Columns deliberately excluded per kind are
# named in the comment above each list so the omission is a decision, not an
# oversight.

# patients: `primary_language` (plan language is resolved by
# routes._resolve_output_language, not by layer 1), enrollment/discharge,
# pilot/cohort/study, region/connectivity/literacy (delivery settings), and
# date_of_birth (age is derived) are not chart facts.
_PROFILE_FIELDS: tuple[tuple[str, str], ...] = (
    ("diagnosis_as_recorded", "Diagnosis (as recorded)"),
    ("gender_as_recorded", "Sex/gender (as recorded)"),
    ("age_years_at_snapshot", "Age at snapshot (years)"),
    ("has_caregiver", "Caregiver available at home (as recorded)"),
    ("caregiver_relationship", "Caregiver relationship (as recorded)"),
)

# baseline_assessments: `is_complete`, `completed_at`, `created_at` and
# `updated_at` are form bookkeeping; the recording time is the source's
# recorded_at line.
_BASELINE_FIELDS: tuple[tuple[str, str], ...] = (
    ("primary_diagnosis", "Primary diagnosis"),
    ("diagnosis_icd10", "ICD-10"),
    ("diagnosis_date", "Diagnosis date"),
    ("diagnosis_details", "Diagnosis details"),
    ("secondary_diagnoses", "Secondary diagnoses"),
    ("comorbidities", "Comorbidities"),
    ("comorbidities_details", "Comorbidity details"),
    ("medications", "Medications at baseline"),
    ("functional_level", "Functional level"),
    ("mobility_status", "Mobility status"),
    ("baseline_pain", "Baseline pain (0-10)"),
    ("baseline_function", "Baseline function score"),
    ("modified_rankin_scale", "Modified Rankin scale"),
    ("modified_ashworth_scale", "Modified Ashworth scale"),
    ("barthel_index", "Barthel index"),
    ("borg_dyspnea_baseline", "Borg dyspnoea at baseline"),
    ("sitting_balance_seconds", "Sitting balance (seconds)"),
    ("standing_balance_seconds", "Standing balance (seconds)"),
    ("transfer_level", "Transfer level"),
    ("walking_distance_meters", "Walking distance (metres)"),
    ("walking_aid", "Walking aid"),
    ("bladder_status", "Bladder status"),
    ("stroke_specific", "Stroke-specific findings"),
    ("cardiac_specific", "Cardiac-specific findings"),
    ("red_flags", "Red flags"),
    ("red_flags_notes", "Red flag notes"),
    ("absolute_contraindications", "Absolute contraindications"),
    ("relative_contraindications", "Relative contraindications"),
    ("safety_thresholds", "Safety thresholds"),
    ("patient_goals", "Patient goals"),
    ("clinical_goals", "Clinical goals"),
    ("expected_duration_weeks", "Expected duration (weeks)"),
    ("expected_duration_months", "Expected duration (months)"),
)

# patient_allergies has no reaction column; `reported_by` is an identity and
# `reported_at` is the source's recorded_at line.
_ALLERGY_FIELDS: tuple[tuple[str, str], ...] = (
    ("allergy_type", "Allergy type"),
    ("allergen", "Allergen"),
    ("severity", "Severity"),
)

# patient_medications: `medication_name` mirrors drug_name (legacy NOT NULL
# copy); `schedule_source_json`, `indication_status`, `supporting_guidelines`
# and `evidence_strength` are this system's own annotation workflow, not
# facts about the patient; `entered_by`/timestamps are audit.
_MEDICATION_FIELDS: tuple[tuple[str, str], ...] = (
    ("drug_name", "Medication"),
    ("drug_generic_name", "Generic name"),
    ("drug_class", "Drug class"),
    ("dose", "Dose"),
    ("frequency", "Frequency"),
    ("route", "Route"),
    ("dose_times", "Dose times"),
    ("intended_indication", "Indication"),
    ("start_date", "Start date"),
    ("end_date", "End date"),
    ("status", "Status"),
    ("source", "Recorded by (role)"),
    ("reconciliation", "Reconciliation"),
    ("notes", "Notes"),
)

# patient_lab_results: `superseded_by` is a row id, the review/release columns
# are patient-visibility workflow, `reported_by` is an identity, `is_current`
# is already the source's temporal status.
_LAB_FIELDS: tuple[tuple[str, str], ...] = (
    ("test_name", "Test"),
    ("test_category", "Category"),
    ("loinc_code", "LOINC"),
    ("result", "Result"),
    ("reference_range", "Reference range"),
    ("abnormal", "Abnormal"),
    ("collected_at", "Collected at"),
    ("notes", "Notes"),
)

# Context lists built by patient_repo._build_clinical_context. Each maps a
# context key to (entry label, allow-list). Excluded there: caregiver_support's
# `can_*` app permissions and `accepted` (invite state), nurse_visits'
# `scheduled_time` (clock slot).
_CONTEXT_LISTS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "recent_daily_logs": (
        "Daily log",
        (
            ("log_date", "Date"),
            ("pain_score", "Pain score (0-10)"),
            ("pain_location", "Pain location"),
            ("pain_notes", "Pain notes"),
            ("fatigue_level", "Fatigue"),
            ("has_swelling", "Swelling"),
            ("swelling_location", "Swelling location"),
            ("felt_safe", "Felt safe"),
            ("something_wrong", "Something wrong"),
            ("something_wrong_description", "What was wrong"),
            ("flare_type", "Flare"),
            ("flare_reason", "Flare reason"),
            ("mood_score", "Mood score"),
            ("tasks_assigned", "Tasks assigned"),
            ("tasks_completed", "Tasks completed"),
            ("notes", "Notes"),
        ),
    ),
    "recent_outcomes": (
        "Outcome assessment",
        (
            ("assessed_at", "Assessed at"),
            ("assessment_type", "Type"),
            ("assessment_tool", "Tool"),
            ("score_value", "Score"),
            ("score_max", "Score maximum"),
            ("score_unit", "Unit"),
            ("body_region", "Body region"),
            ("side", "Side"),
            ("notes", "Notes"),
        ),
    ),
    "prior_plan_versions": (
        "Prior plan version",
        (
            ("version_number", "Version"),
            ("status", "Status"),
            ("is_current_version", "Current version"),
            ("is_approved", "Approved"),
            ("approved_at", "Approved at"),
            ("diagnosis", "Diagnosis"),
            ("diagnosis_stage", "Diagnosis stage"),
            ("current_phase_number", "Current phase"),
            ("baseline_mobility", "Baseline mobility"),
            ("baseline_pain_score", "Baseline pain score"),
            ("baseline_adl_score", "Baseline ADL score"),
            ("baseline_endurance", "Baseline endurance"),
            ("fall_risk", "Fall risk"),
            ("osteoporosis_risk", "Osteoporosis risk"),
            ("frailty_risk", "Frailty risk"),
            ("bleeding_risk", "Bleeding risk"),
            ("weight_bearing_status", "Weight-bearing status"),
            ("rom_restrictions", "Range-of-motion restrictions"),
            ("activity_precautions", "Activity precautions"),
            ("red_flags", "Red flags"),
            ("stop_criteria", "Stop criteria"),
            ("emergency_protocol", "Emergency protocol"),
        ),
    ),
    "caregiver_support": (
        "Caregiver",
        (("relation_type", "Relationship"),),
    ),
    "recent_vitals": (
        "Vital signs",
        (
            ("recorded_at", "Recorded at"),
            ("systolic_bp", "Systolic BP"),
            ("diastolic_bp", "Diastolic BP"),
            ("heart_rate", "Heart rate"),
            ("respiratory_rate", "Respiratory rate"),
            ("temperature", "Temperature"),
            ("spo2", "SpO2"),
            ("blood_glucose", "Blood glucose"),
            ("weight_kg", "Weight (kg)"),
            ("height_cm", "Height (cm)"),
            ("bmi", "BMI"),
            ("map_mmhg", "Mean arterial pressure (mmHg)"),
            ("position", "Position"),
            ("is_resting", "At rest"),
            ("measurement_quality", "Measurement quality (device)"),
            ("notes", "Notes"),
        ),
    ),
    "caregiver_observations": (
        "Caregiver observation",
        (("observation_date", "Date"), ("observation_text", "Observation")),
    ),
    "nurse_visits": (
        "Nurse visit",
        (
            ("scheduled_date", "Scheduled date"),
            ("visit_type", "Visit type"),
            ("status", "Status"),
            ("priority", "Priority"),
            ("completed_at", "Completed at"),
            ("vitals", "Vitals"),
            ("outcome", "Outcome"),
            ("notes", "Notes"),
        ),
    ),
}

def _json_value(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): _json_value(item)
            for key, item in value.items()
            if str(key) not in (_IDENTITY_FIELDS - {"id"})
        }
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _render_value(value: Any) -> str | None:
    """One readable, deterministic string for a column value, or None if empty.

    Nested JSON columns (red flags, safety thresholds, baseline medications)
    are flattened with their keys sorted; the identity keys the JSON path
    already stripped stay stripped. Booleans read yes/no. Nothing is
    interpreted: a null stays absent rather than becoming a negative finding.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, Mapping):
        parts = []
        for key in sorted(value, key=str):
            if str(key) in (_IDENTITY_FIELDS - {"id"}):
                continue
            rendered = _render_value(value[key])
            if rendered is not None:
                parts.append(f"{key}: {rendered}")
        return "; ".join(parts) or None
    if isinstance(value, (list, tuple)):
        items = [rendered for rendered in map(_render_value, value) if rendered is not None]
        if not items:
            return None
        joiner = " | " if any(isinstance(item, Mapping) for item in value) else ", "
        return joiner.join(items)
    return str(value)


def _field_lines(data: Mapping[str, Any], fields: Sequence[tuple[str, str]]) -> list[str]:
    lines = []
    for key, label in fields:
        rendered = _render_value(data.get(key))
        if rendered is not None:
            lines.append(f"{label}: {rendered}")
    return lines


def _entry_lines(
    entries: Any, label: str, fields: Sequence[tuple[str, str]] | None
) -> list[str]:
    """One line per list entry, numbered in the order the repository gave them."""
    if not isinstance(entries, (list, tuple)):
        rendered = _render_value(entries)
        return [f"{label}: {rendered}"] if rendered is not None else []
    lines = []
    for index, entry in enumerate(entries, start=1):
        if isinstance(entry, Mapping):
            entry_fields = fields or tuple((key, str(key)) for key in sorted(entry, key=str))
            parts = _field_lines(entry, entry_fields)
        else:
            rendered = _render_value(entry)
            parts = [rendered] if rendered is not None else []
        if parts:
            lines.append(f"{label} {index}: " + " — ".join(parts))
    return lines


def _row_data(row: Any) -> dict[str, Any]:
    return {
        column.key: getattr(row, column.key)
        for column in row.__table__.columns
        if column.key not in _IDENTITY_FIELDS
    }


def _source(
    source_id: str,
    kind: str,
    lines: Sequence[str],
    *,
    temporal_status: str,
    recorded_at: Any = None,
) -> dict[str, Any] | None:
    """A cited source, or None when the record holds no material content.

    An empty source would give layer 1 a citable id with nothing to cite and
    cost tokens for a header alone; a chart profile with no diagnosis, sex or
    age recorded is exactly the case that produced the language-as-diagnosis
    fact, and it is now simply absent (unknown, not negative).
    """
    if not lines:
        return None
    recorded = _json_value(recorded_at)
    header = f"Record: {kind} — Temporal status: {temporal_status}"
    if recorded is not None:
        header += f" — Recorded at: {recorded}"
    return {
        "source_id": source_id,
        "kind": kind,
        "temporal_status": temporal_status,
        "recorded_at": recorded,
        "text": "\n".join([header, *lines]),
    }


def source_fingerprint(sources: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(sources, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _alert_tenancy(reason: str, *, clinic_id: int) -> None:
    """TENANCY_VIOLATION refuses the snapshot and STOPS THE JOB (ROOT W-5: a
    snapshot swapped across owners or altered is never generated from, and no
    plan is generated around it); the operator is alerted. Codes and the clinic
    id only."""
    from app.features.plan_generation.application.operator_alert import operator_alert

    operator_alert("TENANCY_VIOLATION", reason=reason, clinic_id=clinic_id)


def snapshot_sources(
    snapshot: dict[str, Any] | None, *, patient_id: int | None, clinic_id: int, doctor_id: int
) -> list[dict[str, Any]]:
    """Fail closed if a durable snapshot is swapped across owners or altered."""
    if snapshot is None:
        return []  # jobs created before this contract legitimately have none
    expected = {"patient_id": patient_id, "clinic_id": clinic_id, "doctor_id": doctor_id}
    if snapshot.get("schema_version") != SNAPSHOT_SCHEMA or snapshot.get("subject") != expected:
        _alert_tenancy("subject_mismatch", clinic_id=clinic_id)
        raise TenancyViolation("The patient-context snapshot does not belong to this request.")
    sources = snapshot.get("sources")
    if not isinstance(sources, list) or snapshot.get("content_sha256") != source_fingerprint(
        sources
    ):
        _alert_tenancy("fingerprint_mismatch", clinic_id=clinic_id)
        raise TenancyViolation("The patient-context snapshot could not be verified.")
    ids = [source.get("source_id") for source in sources if isinstance(source, dict)]
    if (
        len(ids) != len(sources)
        or any(not isinstance(item, str) for item in ids)
        or len(set(ids)) != len(ids)
        or any(
            not isinstance(source.get("text"), str)
            or not (
                str(source.get("source_id", "")).startswith("patient360:")
                or (
                    source.get("kind") == "clinical_document"
                    and re.fullmatch(r"document:[1-9][0-9]*", str(source.get("source_id", "")))
                )
            )
            for source in sources
        )
    ):
        _alert_tenancy("source_mapping_invalid", clinic_id=clinic_id)
        raise TenancyViolation("The patient-context source mapping is invalid.")
    return sources


def _medication_data(medication: Any) -> dict[str, Any]:
    data = _row_data(medication)
    data["drug_name"] = data.get("drug_name") or data.get("medication_name")
    data["status"] = "active" if medication.is_active else "inactive"
    data["reconciliation"] = (
        None
        if medication.reconciliation_status == "reconciled"
        else medication.reconciliation_status
    )
    return data


def _lab_data(lab: Any) -> dict[str, Any]:
    data = _row_data(lab)
    value = _render_value(lab.value)
    unit = _render_value(lab.unit)
    data["result"] = " ".join(part for part in (value, unit) if part is not None) or None
    low, high = _render_value(lab.reference_min), _render_value(lab.reference_max)
    if low is not None or high is not None:
        data["reference_range"] = f"{low if low is not None else '?'} to {high if high is not None else '?'}"
    if lab.is_abnormal:
        direction = _render_value(lab.abnormal_direction)
        data["abnormal"] = f"yes ({direction})" if direction else "yes"
    elif lab.is_abnormal is not None:
        data["abnormal"] = "no"
    return data


def context_source_lines(key: str, value: Any) -> list[str]:
    """Readable lines for one `clinical_context` entry from the repository.

    Known list kinds use their allow-list. A key this module does not know is
    rendered in full under its own name so that a column added to the
    repository is never silently dropped from generation; the unit test
    `test_every_context_key_has_an_allow_list` keeps that fallback unused.
    """
    if key in _CONTEXT_LISTS:
        label, fields = _CONTEXT_LISTS[key]
        return _entry_lines(value, label, fields)
    if isinstance(value, (list, tuple)):
        return _entry_lines(value, key, None)
    rendered = _render_value(value)
    return [f"{key}: {rendered}"] if rendered is not None else []


async def assemble_patient360_snapshot(
    db: Any,
    *,
    patient_id: int,
    clinic_id: int,
    doctor_id: int,
    document_id: int | None = None,
    document_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Read only, within the enqueue transaction; caller persists with the job.

    Rechecks the assignment here even if the route already checked it: the
    route's check ran before the enqueue transaction and its locks, and an
    unassignment can commit in between (HX F-G14; tests/features/plan_generation/
    infrastructure/test_the_chart_is_read_once_for_generation.py). All history rows
    exposed by SqlPatientRepo are included; its UI-sized history caps are
    disabled for authoritative generation snapshots.

    ONE READ OF THE CHART (ledger C5-7). The patient row, baseline, allergies,
    medications, labs and documents are read here, and the longitudinal history
    tables through `SqlPatientRepo.history_context`, all in one database thread,
    each table once. No `users` row is read: the patient's name is not loaded
    or decrypted for generation.
    """
    from app.features.plan_generation.domain.source_documents import attached_document_ids

    requested_documents = attached_document_ids(document_id, document_ids)
    repo = SqlPatientRepo(db, history_limit=None)
    if not await repo.doctor_has_patient(
        doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
    ):
        raise TenancyViolation(
            "The doctor is not actively assigned to this patient in this clinic."
        )
    def details():
        from app.models.baseline_assessment import BaselineAssessment
        from app.models.patient import Patient
        from app.models.patient_allergy import PatientAllergy
        from app.models.patient_medication import PatientMedication
        from app.models.patient_lab_result import PatientLabResult
        from app.models.clinical_document import ClinicalDocument

        in_clinic = _patient_of_clinic(patient_id, clinic_id)
        row = (
            db.query(Patient).filter(Patient.id == patient_id, Patient.clinic_id == clinic_id).first()
        )
        if row is None:
            raise PatientNotFound("The assigned patient record was not found.")
        baseline = (
            db.query(BaselineAssessment)
            .filter(BaselineAssessment.patient_id == patient_id, in_clinic)
            .first()
        )
        allergies = (
            db.query(PatientAllergy)
            .filter(PatientAllergy.patient_id == patient_id, in_clinic)
            .order_by(PatientAllergy.id)
            .all()
        )
        medications = (
            db.query(PatientMedication)
            .filter(
                PatientMedication.patient_id == patient_id,
                PatientMedication.clinic_id == clinic_id,
                in_clinic,
                # THIS SYSTEM'S OWN UNAPPROVED DRAFT IS NOT A RECORD OF THE
                # PATIENT. A generated plan writes its `medication_schedule`
                # into the chart as pending, inactive, `source='ai_plan'` rows
                # awaiting a doctor's reconciliation. Handing those rows to
                # layer 1 as Patient360 sources quotes the software's last
                # suggestion back at it as though a clinician had recorded it.
                #
                # MEASURED, the four-language benchmark on build cb234ea
                # (2026-09-07): English ran first and succeeded; Russian, Uzbek
                # and Uzbek Cyrillic then each held at layer 1 on FACT
                # CONTRADICTIONS against apixaban, atorvastatin, lisinopril,
                # amlodipine and gliclazide — none of which appear anywhere in
                # the submitted case, all of them written by the English run.
                # A doctor could not generate a second plan for the same
                # patient.
                #
                # THE TEST IS PROVENANCE, NOT ACTIVITY. A DOCTOR's own
                # unreconciled entry is real chart data and is still supplied;
                # filtering on `is_active` or on `reconciled` alone would drop
                # it. Nothing here reads what the medicine is.
                ~(
                    (PatientMedication.source == "ai_plan")
                    & (PatientMedication.reconciliation_status != "reconciled")
                ),
            )
            .order_by(PatientMedication.id)
            .all()
        )
        labs = (
            db.query(PatientLabResult)
            .filter(
                PatientLabResult.patient_id == patient_id,
                in_clinic,
            )
            .order_by(PatientLabResult.collected_at, PatientLabResult.id)
            .all()
        )
        # `has_caregiver` defaults to False on every chart, so only a recorded
        # True is a statement; False is indistinguishable from "not asked".
        has_caregiver = getattr(row, "has_caregiver", None)
        gender = getattr(row, "gender", None)
        profile = {
            "diagnosis_as_recorded": (getattr(row, "diagnosis", None) or "").strip() or None,
            "gender_as_recorded": gender or getattr(row, "gender_identity", None),
            "age_years_at_snapshot": _compute_age(getattr(row, "date_of_birth", None)),
            "has_caregiver": True if has_caregiver else None,
            "caregiver_relationship": getattr(row, "caregiver_relationship", None),
        }
        candidates: list[dict[str, Any] | None] = [
            _source(
                "patient360:profile",
                "patient_chart_profile",
                _field_lines(profile, _PROFILE_FIELDS),
                temporal_status="recorded_profile_not_a_current_clinical_attestation",
                recorded_at=row.updated_at,
            )
        ]
        if baseline is not None:
            candidates.append(
                _source(
                    f"patient360:baseline:{baseline.id}",
                    "baseline_assessment",
                    _field_lines(_row_data(baseline), _BASELINE_FIELDS),
                    temporal_status="historical_baseline_record",
                    recorded_at=getattr(baseline, "updated_at", None),
                )
            )
        for allergy in allergies:
            candidates.append(
                _source(
                    f"patient360:allergy:{allergy.id}",
                    "allergy_record",
                    _field_lines(_row_data(allergy), _ALLERGY_FIELDS),
                    temporal_status="recorded_allergy_not_negated_by_missing_new_reports",
                    recorded_at=allergy.reported_at,
                )
            )
        for medication in medications:
            status = (
                "unreconciled_proposal"
                if medication.reconciliation_status != "reconciled"
                else "current_flagged_record"
                if medication.is_active
                else "historical_or_inactive_record"
            )
            candidates.append(
                _source(
                    f"patient360:medication:{medication.id}",
                    "medication_record",
                    _field_lines(_medication_data(medication), _MEDICATION_FIELDS),
                    temporal_status=status,
                    recorded_at=medication.updated_at,
                )
            )
        for lab in labs:
            candidates.append(
                _source(
                    f"patient360:lab:{lab.id}",
                    "laboratory_result",
                    _field_lines(_lab_data(lab), _LAB_FIELDS),
                    temporal_status="current_flagged_result"
                    if lab.is_current
                    else "historical_or_superseded_result",
                    recorded_at=lab.collected_at,
                )
            )
        sources = [source for source in candidates if source is not None]
        for source_document_id in requested_documents:
            document = (
                db.query(ClinicalDocument)
                .filter(
                    ClinicalDocument.id == source_document_id,
                    ClinicalDocument.patient_id == patient_id,
                    ClinicalDocument.clinic_id == clinic_id,
                )
                .first()
            )
            if document is None or not str(document.extracted_text or "").strip():
                raise ClinicalDocumentUnavailable(
                    "The attached clinical document has no available extracted text for this patient and clinic."
                )
            # Snapshot the complete extracted text byte for byte. Filename and
            # uploader identity are not clinical input. A creation timestamp is
            # a recording time, never an inferred clinical assessment date.
            sources.append(
                {
                    "source_id": f"document:{document.id}",
                    "kind": "clinical_document",
                    "temporal_status": "recorded_document_use_dates_and_statuses_stated_in_text",
                    "recorded_at": _json_value(document.created_at),
                    "document_kind": document.document_kind,
                    "extraction_method": document.extraction_method,
                    "text": document.extracted_text,
                }
            )
        return sources, repo.history_context(patient_id=patient_id, clinic_id=clinic_id)

    sources, clinical_context = await db_in_thread(details)
    # The repository's longitudinal context is retained with its collection
    # dates, reporter-role data (not reporter identities), current flags and
    # prior plan statuses; nothing is promoted to 'current'. The baseline and
    # labs are the table sources above, never a second copy from the context.
    for key, value in sorted(clinical_context.items()):
        source = _source(
            f"patient360:context:{key}",
            key,
            context_source_lines(key, value),
            temporal_status="recorded_context_use_embedded_dates_and_statuses",
        )
        if source is not None:
            sources.append(source)
    return {
        "schema_version": SNAPSHOT_SCHEMA,
        "subject": {"patient_id": patient_id, "clinic_id": clinic_id, "doctor_id": doctor_id},
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "sources": sources,
        "content_sha256": source_fingerprint(sources),
        "meaning": "Authoritative chart records as captured; historical or proposed data is not an assertion of current clinical state. Missing entries are unknown, not negative findings.",
    }
