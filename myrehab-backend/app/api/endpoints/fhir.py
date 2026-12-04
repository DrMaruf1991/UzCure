"""
FHIR R4 Interoperability Endpoints
====================================
Enables hospital EHR integration with standard FHIR resources:
  - Patient (demographics)
  - Condition (diagnosis)
  - CarePlan (rehabilitation plan)
  - Observation (progress metrics)

Guarded by feature flag: fhir_endpoints
"""

import logging
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.api.deps.patient_access import system_admin_clinical_denied
from app.api.deps.tenant import get_optional_current_user
from app.core.config import get_settings
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.services.feature_flags import is_enabled
from app.services.patient_plan_access import patient_readable_plans

logger = logging.getLogger(__name__)
from app.schemas.responses import FhirResourceResponse, FhirBundleResponse


router = APIRouter()


def _fhir_resources() -> list[dict]:
    """The resources this gateway serves when `fhir_endpoints` is on.

    One list, next to the gate. Kept beside `_check_fhir_enabled` so that adding
    a resource route and advertising it stay a single edit — the drift this
    replaces came from those two facts living in different places.
    """
    return [
        {"type": "Patient", "interaction": [{"code": "read"}]},
        {"type": "Condition", "interaction": [{"code": "search-type"}]},
        {
            "type": "CarePlan",
            "interaction": [{"code": "read"}, {"code": "search-type"}],
        },
        {"type": "Observation", "interaction": [{"code": "search-type"}]},
    ]


def _check_fhir_enabled(db: Session, user_id: int):
    if not is_enabled("fhir_endpoints", user_id=user_id, db=db):
        raise HTTPException(503, "FHIR endpoints not enabled. Contact admin.")


def _verify_patient_access(db: Session, current_user, patient_id: int, clinic_id: int):
    """Verify current user has access to this patient's data."""
    if current_user.role == "admin":
        raise system_admin_clinical_denied()
    if current_user.role == "patient":
        # Patients can only access their own data
        patient = (
            db.query(Patient)
            .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient or patient.user_id != current_user.id:
            raise HTTPException(403, "Access denied: not your patient record")
        return
    if current_user.role in ("doctor", "nurse"):
        # Doctors/nurses must have a DoctorPatient relationship
        rel = (
            db.query(DoctorPatient)
            .filter(
                active_assignment_filter(
                    doctor_id=current_user.id, patient_id=patient_id, clinic_id=clinic_id
                ),
            )
            .first()
        )
        if not rel:
            raise HTTPException(403, "Access denied: no relationship with this patient")
        return
    raise HTTPException(403, "Access denied")


def _plans_for(db: Session, current_user, patient_id: int, clinic_id: int):
    """The plans this caller may see for this patient, as a query.

    A patient sees only what the doctor has confirmed AND sent: the shared patient-readable
    projection (app/services/patient_plan_access.patient_readable_plans: patient-visible status,
    approved), the same one every other patient plan read uses. Until 2026-10-09 this gateway
    applied ownership alone, so a generated plan awaiting the doctor (`validated`, written by
    doctor_patient.py with the generation it was handed) or an approved plan the doctor had not
    yet delivered reached the patient through CarePlan and Condition. The care team, already
    authorized by `_verify_patient_access`, sees every plan of the patient.
    """
    if current_user.role == "patient":
        return patient_readable_plans(db, patient_id=patient_id, clinic_id=clinic_id)
    return db.query(RehabPlan).filter(RehabPlan.clinic_id == clinic_id, RehabPlan.patient_id == patient_id)


# -- FHIR Patient --------------------------------------------



# ── Terminology ────────────────────────────────────────────────────────────
#
# Observation components used to be coded `{"text": "<field name>"}` -- a Python
# attribute name, with no system and no code -- and their valueQuantity carried a
# bare unit string with no UCUM. A receiving system could display those numbers
# and could not compute with them, which is the whole difference between a FHIR
# payload and a JSON one.
UCUM_SYSTEM = "http://unitsofmeasure.org"
LOINC_SYSTEM = "http://loinc.org"

# Each component names the RehabProgress column it reads; every one of them must be a
# column that the application actually writes (tests/api/test_an_observation_carries_a_measurement.py).
#
# Until 2026-10-09 this table read `pain_score` and `compliance_rate`, neither of which
# RehabProgress has, so every Observation carried no measurement at all. The adherence
# figure RehabProgress really stores is `overall_adherence_percent` (plan days completed
# out of days completed or missed, written by POST /api/progress/complete-day and
# /miss-day). RehabProgress holds no pain reading: its `avg_pain_last_7_days` column has
# no writer anywhere in the application, so a pain component here would observe nothing
# again; patient-reported pain lives on the check-in and outcome-assessment records,
# which this progress Observation does not represent. It is therefore not emitted.
_OBSERVATION_COMPONENTS = (
    (
        "overall_adherence_percent",
        {
            # DELIBERATELY UNCODED. A CodeableConcept carrying only `text` is valid
            # FHIR; a wrong code is not. There is no LOINC or SNOMED concept this
            # product has chosen for treatment adherence as a percentage, and
            # inventing one here would publish a claim about clinical meaning that
            # nobody made.
            "code": {"text": "Rehabilitation plan days completed, percent of days completed or missed"},
            "unit": "%",
            "ucum": "%",  # "%" IS a UCUM code, so the quantity is computable
        },
    ),
)


@router.get("/Patient/{patient_id}", response_model=FhirResourceResponse)
def get_fhir_patient(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """FHIR R4 Patient resource."""
    _check_fhir_enabled(db, current_user.id)
    _verify_patient_access(db, current_user, patient_id, clinic_id)

    patient = (
        db.query(Patient)
        .options(joinedload(Patient.user))
        .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(404, "Patient not found")

    full_name = patient.user.full_name if patient.user else None
    phone = patient.user.phone if patient.user else None

    return {
        "resourceType": "Patient",
        "id": str(patient.id),
        "meta": {
            "versionId": "1",
            "lastUpdated": (
                patient.updated_at or patient.created_at or datetime.now(timezone.utc)
            ).isoformat(),
            "profile": ["http://hl7.org/fhir/StructureDefinition/Patient"],
        },
        "identifier": [{"system": "https://uzcure.com/fhir/patient", "value": str(patient.id)}],
        "active": True,
        **({"name": [{"use": "official", "text": full_name}]} if full_name else {}),
        **({"telecom": [{"system": "phone", "value": phone}]} if phone else {}),
        "communication": [{"language": {"coding": [{"code": patient.primary_language or "en"}]}}],
    }


# -- FHIR Condition ------------------------------------------


@router.get("/Condition", response_model=FhirBundleResponse)
def search_fhir_conditions(
    patient: Optional[int] = Query(None, alias="patient"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """FHIR R4 Condition search by patient."""
    _check_fhir_enabled(db, current_user.id)

    if patient:
        _verify_patient_access(db, current_user, patient, clinic_id)
    else:
        # Every caller names a patient they hold. There is no unscoped,
        # clinic-wide search any more (the system admin used to get one).
        raise HTTPException(403, "Patient parameter required")

    q = _plans_for(db, current_user, patient, clinic_id)
    plans = q.order_by(RehabPlan.created_at.desc()).limit(20).all()

    entries = []
    for plan in plans:
        entries.append(
            {
                "resource": {
                    "resourceType": "Condition",
                    "id": f"condition-plan-{plan.id}",
                    "subject": {"reference": f"Patient/{plan.patient_id}"},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10",
                                "code": plan.diagnosis_icd_code or "",
                                "display": plan.diagnosis or "",
                            }
                        ],
                        "text": plan.diagnosis or "",
                    },
                    "clinicalStatus": {
                        "coding": [{"code": "active" if plan.status == "active" else "inactive"}]
                    },
                    "recordedDate": plan.created_at.isoformat() if plan.created_at else None,
                }
            }
        )

    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(entries),
        "entry": entries,
    }


# -- FHIR CarePlan -------------------------------------------


@router.get("/CarePlan/{plan_id}", response_model=FhirResourceResponse)
def get_fhir_careplan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """FHIR R4 CarePlan from RehabPlan."""
    _check_fhir_enabled(db, current_user.id)

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(404, "Plan not found")

    _verify_patient_access(db, current_user, plan.patient_id, clinic_id)
    if not _plans_for(db, current_user, plan.patient_id, clinic_id).filter(RehabPlan.id == plan.id).first():
        # Not confirmed and sent by the doctor: for the patient it does not exist.
        raise HTTPException(404, "Plan not found")

    # FHIR R4 CarePlan.status enum: draft | active | on-hold | revoked | completed | entered-in-error | unknown
    status_map = {
        "draft": "draft",
        "validated": "draft",
        "approved": "active",
        "delivered": "active",
        "active": "active",
        "paused": "on-hold",
        "completed": "completed",
        "expired": "completed",
        "rejected": "revoked",
        "blocked": "revoked",
    }

    return {
        "resourceType": "CarePlan",
        "id": str(plan.id),
        "meta": {
            "lastUpdated": (plan.updated_at or plan.created_at).isoformat()
            if plan.updated_at or plan.created_at
            else None
        },
        "status": status_map.get(plan.status, "unknown"),
        "intent": "plan",
        "title": f"Rehabilitation Plan - {plan.diagnosis or ''}",
        "subject": {"reference": f"Patient/{plan.patient_id}"},
        "period": {
            "start": plan.created_at.isoformat() if plan.created_at else None,
        },
        "author": {"reference": f"Practitioner/{plan.doctor_id}"},
        "category": [
            {
                "coding": [
                    {
                        "system": "http://hl7.org/fhir/us/core/CodeSystem/careplan-category",
                        "code": "assess-plan",
                        "display": "Assessment and Plan of Treatment",
                    }
                ]
            }
        ],
        "description": plan.plan_text[:1000] if plan.plan_text else None,
        "extension": [
            {
                "url": f"{get_settings().APP_BASE_URL}/fhir/engine-version",
                "valueString": plan.engine_version,
            },
            {
                "url": f"{get_settings().APP_BASE_URL}/fhir/safety-verdict",
                "valueString": plan.safety_verdict,
            },
            {
                "url": f"{get_settings().APP_BASE_URL}/fhir/total-phases",
                "valueInteger": plan.total_phases,
            },
        ],
    }


@router.get("/CarePlan", response_model=FhirBundleResponse)
def search_fhir_careplans(
    patient: Optional[int] = Query(None, alias="patient"),
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """FHIR R4 CarePlan search."""
    _check_fhir_enabled(db, current_user.id)

    if patient:
        _verify_patient_access(db, current_user, patient, clinic_id)
    else:
        raise HTTPException(403, "Patient parameter required")

    q = _plans_for(db, current_user, patient, clinic_id)
    if status:
        q = q.filter(RehabPlan.status == status)
    plans = q.order_by(RehabPlan.created_at.desc()).limit(50).all()

    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(plans),
        "entry": [
            {
                "resource": {
                    "resourceType": "CarePlan",
                    "id": str(p.id),
                    "status": p.status or "draft",
                    "intent": "plan",
                    "subject": {"reference": f"Patient/{p.patient_id}"},
                    "title": p.diagnosis or "",
                }
            }
            for p in plans
        ],
    }


# -- FHIR Observation (Progress) -----------------------------


@router.get("/Observation", response_model=FhirBundleResponse)
def search_fhir_observations(
    patient: Optional[int] = Query(None, alias="patient"),
    code: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """FHIR R4 Observation search - maps progress metrics."""
    _check_fhir_enabled(db, current_user.id)

    if patient:
        _verify_patient_access(db, current_user, patient, clinic_id)
    else:
        raise HTTPException(403, "Patient parameter required")

    q = db.query(RehabProgress).filter(RehabProgress.clinic_id == clinic_id)
    if patient:
        q = q.filter(RehabProgress.patient_id == patient)
    records = q.order_by(RehabProgress.created_at.desc()).limit(100).all()

    entries = []
    for r in records:
        components = []
        for field, spec in _OBSERVATION_COMPONENTS:
            value = getattr(r, field)
            if value is not None:
                # Numeric columns load as Decimal; FHIR valueQuantity.value is a JSON number.
                quantity = {"value": float(value), "unit": spec["unit"]}
                if spec.get("ucum"):
                    # A bare `unit` string is display text. A receiving system can
                    # only compute with the quantity if it carries the UCUM system
                    # and code, which is what makes it interoperable rather than
                    # merely readable.
                    quantity["system"] = UCUM_SYSTEM
                    quantity["code"] = spec["ucum"]
                components.append({"code": spec["code"], "valueQuantity": quantity})
        resource = {
            "resourceType": "Observation",
            "id": str(r.id),
            "status": "final",
            "subject": {"reference": f"Patient/{r.patient_id}"},
            "effectiveDateTime": r.created_at.isoformat() if r.created_at else None,
            "code": {
                "coding": [
                    {
                        "system": "http://loinc.org",
                        "code": "89555-7",
                        "display": "Rehabilitation progress",
                    }
                ]
            },
        }
        # FHIR forbids empty arrays, so an Observation with no measured
        # component carries no `component` key at all.
        if components:
            resource["component"] = components
        entries.append({"resource": resource})

    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(entries),
        "entry": entries,
    }


# -- FHIR Capability Statement -------------------------------


@router.get("/metadata", response_model=FhirResourceResponse)
def fhir_capability_statement(
    db: Session = Depends(get_db),
    current_user=Depends(get_optional_current_user),
) -> dict:
    """FHIR R4 CapabilityStatement (server metadata).

    Deliberately reachable without authentication: a FHIR client reads /metadata
    to discover what a server supports BEFORE it can authenticate, so gating it
    would make the gateway undiscoverable.

    The resource list is derived from `fhir_endpoints` — the same flag
    `_check_fhir_enabled` consults on every resource route. It used to be a
    hardcoded literal, and the two disagreed in production: the statement
    advertised Patient, Condition, CarePlan and Observation with their
    interactions while all four answered 503 "FHIR endpoints not enabled".

    That is not a cosmetic mismatch. A CapabilityStatement is a machine-readable
    contract; integrators generate clients from it and conformance tooling
    asserts against it. Advertising four resources this server refuses to serve
    sends an EHR team to build against an interface that does not exist, and
    they discover it only at runtime.

    The flag is evaluated per user, so the statement is computed for the caller
    when one is identifiable and for the anonymous context otherwise — an
    authenticated integrator therefore sees exactly the surface they will get.
    """
    enabled = is_enabled(
        "fhir_endpoints",
        user_id=current_user.id if current_user else None,
        db=db,
    )

    rest: dict = {"mode": "server", "resource": _fhir_resources() if enabled else []}
    if not enabled:
        # An empty resource list already says "this server serves no resources".
        # The note says WHY, so an integrator reads a reason instead of guessing
        # that the gateway is broken.
        rest["documentation"] = (
            "The FHIR gateway is not enabled for this requester. No resources "
            "are served. Contact the UzCure administrator to request access; "
            "this statement will then list the resources actually available."
        )

    return {
        "resourceType": "CapabilityStatement",
        "status": "active",
        "date": datetime.now(timezone.utc).isoformat(),
        "kind": "instance",
        "fhirVersion": "4.0.1",
        "format": ["json"],
        "rest": [rest],
        "implementation": {
            "description": "UzCure FHIR R4 Gateway",
            "url": "https://api.uzcure.com/api/fhir",
        },
    }
