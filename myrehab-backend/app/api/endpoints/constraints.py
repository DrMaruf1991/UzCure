"""
Clinical Constraints API
========================
Endpoints for medication and comorbidity constraint analysis.
Created: v0.5.2
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from app.api.deps import require_verified_doctor
from app.models.user import User
from app.services.medication_constraints import (
    analyze_patient_constraints,
    get_exercise_contraindications,
    get_medication_constraints,
    get_comorbidity_constraints,
)

router = APIRouter()


# ============================================================================
# ASSESSMENT STATE (RC-025)
# ============================================================================
# The constraint service holds no drug, interaction or comorbidity knowledge by
# design: medication and comorbidity precautions come from the patient's own
# evidence-grounded plan and their clinician. An empty answer from it therefore
# means NOT ASSESSED, never "no constraints" and never "safe". A verdict is given
# only for a result that explicitly states `assessment_status: "ASSESSED"`.
ASSESSED = "ASSESSED"
UNASSESSED = "UNASSESSED"
ASSESSMENT_REQUIRED = "PATIENT_SPECIFIC_ASSESSMENT_REQUIRED"


def assessment_state(result: Any) -> Dict[str, Any]:
    """The explicit assessment state a constraint result carries."""
    if isinstance(result, dict) and result.get("assessment_status") == ASSESSED:
        return {"assessment_status": ASSESSED, "code": None, "clinician_review_required": False}
    return {
        "assessment_status": UNASSESSED,
        "code": ASSESSMENT_REQUIRED,
        "clinician_review_required": True,
    }


class _AssessmentState(BaseModel):
    assessment_status: str
    code: Optional[str] = None
    clinician_review_required: bool


class PatientContextResponse(_AssessmentState):
    medication_classes: List[str] = []
    constraints: List[Dict[str, Any]] = []
    exercise_flags: Dict[str, str] = {}
    # Null while unassessed: zero would read as "no critical findings".
    critical_count: Optional[int] = None
    warning_count: Optional[int] = None


class ExerciseContraindicationResponse(_AssessmentState):
    exercise: str
    contraindications: List[Dict[str, str]] = []
    # Null while unassessed. There is deliberately no default of True.
    safe: Optional[bool] = None


class MedicationInfoResponse(_AssessmentState):
    medication_class: str = "unknown"
    constraints: List[Dict[str, str]] = []
    exercise_flags: Dict[str, str] = {}


class ComorbidityInfoResponse(_AssessmentState):
    constraints: List[Dict[str, str]] = []
    exercise_modifications: Dict[str, str] = {}


class PatientContextRequest(BaseModel):
    medications: List[str] = []
    comorbidities: List[str] = []


class ExerciseCheckRequest(BaseModel):
    exercise_name: str
    patient_medications: List[str] = []
    patient_comorbidities: List[str] = []


@router.post("/analyze-context", response_model=PatientContextResponse)
def analyze_patient_context(
    request: PatientContextRequest, current_user: User = Depends(require_verified_doctor())
):
    """
    Analyze patient medications and comorbidities.
    Returns all relevant rehab constraints and exercise flags.
    """
    result = analyze_patient_constraints(
        medications=request.medications, comorbidities=request.comorbidities
    )
    state = assessment_state(result)
    if state["assessment_status"] != ASSESSED:
        return {**state, "medication_classes": [], "constraints": [], "exercise_flags": {}}
    return {**result, **state}


@router.post("/check-exercise", response_model=ExerciseContraindicationResponse)
def check_exercise_contraindications(
    request: ExerciseCheckRequest, current_user: User = Depends(require_verified_doctor())
):
    """
    Check if a specific exercise has contraindications for a patient.
    """
    # First analyze patient context
    context = analyze_patient_constraints(
        medications=request.patient_medications, comorbidities=request.patient_comorbidities
    )

    # Then check exercise against flags. get_exercise_contraindications requires
    # `medications` as its first argument (v6 signature); pass the patient's meds.
    contraindications = get_exercise_contraindications(
        medications=request.patient_medications,
        exercise_name=request.exercise_name,
        exercise_flags=context["exercise_flags"],
    )

    state = assessment_state(context)
    if state["assessment_status"] != ASSESSED:
        # An empty list from an unassessed service is not an all-clear.
        return {**state, "exercise": request.exercise_name, "contraindications": [], "safe": None}
    return {
        **state,
        "exercise": request.exercise_name,
        "contraindications": contraindications,
        "safe": len([c for c in contraindications if c.get("severity") == "critical"]) == 0,
    }


@router.get("/medication/{med_name}", response_model=MedicationInfoResponse)
def get_medication_info(med_name: str, current_user: User = Depends(require_verified_doctor())):
    """Get constraint information for a specific medication."""
    data = get_medication_constraints(med_name)
    state = assessment_state(data)
    if state["assessment_status"] != ASSESSED:
        return {**state, "medication_class": "unknown", "constraints": [], "exercise_flags": {}}
    return {
        **state,
        "medication_class": data.get("class", "unknown"),
        "constraints": data.get("constraints", []),
        "exercise_flags": data.get("exercise_flags", {}),
    }


@router.get("/comorbidity/{condition}", response_model=ComorbidityInfoResponse)
def get_comorbidity_info(condition: str, current_user: User = Depends(require_verified_doctor())):
    """Get constraint information for a specific comorbidity."""
    data = get_comorbidity_constraints(condition)
    state = assessment_state(data)
    if state["assessment_status"] != ASSESSED:
        return {**state, "constraints": [], "exercise_modifications": {}}
    return {**data, **state}


# POST /auto-link-videos is RETIRED (RC-031 / D5, owner decision 2026-10-08).
# It linked plan exercises to the registry by NAME when an id was missing, and a
# duplicated name resolved to whichever row the table scan met first (48 names
# are carried by more than one row; six with different safety levels inside one
# specialty). No-caller proof, 2026-10-09: no reference in the web source
# (myrehab-frontend d1879755) or in any repository of the owner on GitHub (code
# search: only this definition); the mobile API (app/bootstrap/mobile_routes.py)
# never mounted /api/constraints; zero requests in the preview and staging API
# container logs retained since their 2026-10-08 restarts (production logs were
# not read). Plan media is bound by exercise_id in the generation pipeline.
