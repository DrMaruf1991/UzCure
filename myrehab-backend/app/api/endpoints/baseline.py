"""Baseline Assessment API Endpoints"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.api.deps.patient_access import assert_patient_access
from app.models.user import User
from app.models.baseline_assessment import BaselineAssessment
from app.schemas.baseline import BaselineCreate, BaselineResponse
from app.core.messages import get_message, MessageKey

from app.schemas.responses import BaselineChecklistResponse, BaselineCheckResponse

router = APIRouter()


@router.get("/checklists", response_model=BaselineChecklistResponse)
def get_checklists() -> dict:
    """Return no application-authored clinical checklist.

    Baseline findings are patient-specific clinician input. Evidence retrieval
    may propose applicable items during generation, but this endpoint must not
    act as a hidden red-flag or comorbidity dictionary.
    """
    return {"red_flags": [], "comorbidities": []}


@router.post("/", response_model=BaselineResponse)
def create_baseline(
    data: BaselineCreate,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Create baseline assessment."""
    # Canonical guard: doctor needs an ACTIVE assignment in THIS clinic (admins
    # pass unconditionally). Replaces a hand-rolled DoctorPatient check that
    # omitted clinic_id and status — a paused or cross-clinic doctor could write.
    assert_patient_access(db, current_user, data.patient_id, clinic_id)
    existing = (
        db.query(BaselineAssessment)
        .filter(BaselineAssessment.patient_id == data.patient_id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.BASELINE_EXISTS))
    # BaselineAssessment is patient-scoped and has no doctor_id column; the
    # acting doctor is already authorized via the DoctorPatient check above.
    baseline = BaselineAssessment(
        patient_id=data.patient_id,
        **data.model_dump(exclude={"patient_id"}),
    )
    is_ready, _ = baseline.is_ready_for_plan()
    if is_ready:
        baseline.mark_complete()
    db.add(baseline)
    db.commit()
    db.refresh(baseline)
    return BaselineResponse(
        id=baseline.id,
        patient_id=baseline.patient_id,
        primary_diagnosis=baseline.primary_diagnosis,
        functional_level=baseline.functional_level,
        has_red_flags=baseline.has_red_flags(),
        is_complete=baseline.is_complete,
        created_at=baseline.created_at,
    )


@router.get("/patient/{patient_id}", response_model=BaselineResponse)
def get_baseline(
    patient_id: int,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Get patient baseline."""
    assert_patient_access(db, current_user, patient_id, clinic_id)
    baseline = (
        db.query(BaselineAssessment).filter(BaselineAssessment.patient_id == patient_id).first()
    )
    if not baseline:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.BASELINE_NOT_FOUND))
    return BaselineResponse(
        id=baseline.id,
        patient_id=baseline.patient_id,
        primary_diagnosis=baseline.primary_diagnosis,
        functional_level=baseline.functional_level,
        has_red_flags=baseline.has_red_flags(),
        is_complete=baseline.is_complete,
        created_at=baseline.created_at,
    )


@router.get("/check/{patient_id}", response_model=BaselineCheckResponse)
def check_readiness(
    patient_id: int,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Check if ready for plan generation."""
    assert_patient_access(db, current_user, patient_id, clinic_id)
    baseline = (
        db.query(BaselineAssessment).filter(BaselineAssessment.patient_id == patient_id).first()
    )
    if not baseline:
        return {"is_ready": False, "missing_fields": ["baseline_assessment"]}
    is_ready, missing = baseline.is_ready_for_plan()
    return {"is_ready": is_ready, "missing_fields": missing}
