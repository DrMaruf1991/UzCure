from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_verified_doctor
from app.core.messages import get_message, MessageKey
from app.api.deps.tenant import get_current_clinic_id
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User
from app.models.rehab_plan import RehabPlan
from app.features.plan_generation.infrastructure.plan_writer import next_plan_version
from app.schemas.responses import (
    DoctorPlanWorkspaceCreateDraftResponse,
    DoctorPlanWorkspaceResponse,
)

from .common import _ACTIVE_PLAN_STATUSES

router = APIRouter()

_DRAFT_STATUSES = {"draft", "draft_auto"}
_PENDING_APPROVAL_STATUSES = {"pending", "pending_approval", "awaiting_approval", "validated"}
_WORKFLOW = [
    {"step": 1, "title": "Bemorni tanlash", "description": "Reestrdan bemorni tanlang"},
    {"step": 2, "title": "SI reja yaratish", "description": "SI shaxsiy reja yaratadi"},
    {
        "step": 3,
        "title": "Xavfsizlik tekshiruvi",
        "description": "Reja klinik tekshiruvlardan o'tadi",
    },
    {
        "step": 4,
        "title": "Ko'rib chiqish va tasdiqlash",
        "description": "Shifokor ko'rib chiqadi va tasdiqlaydi",
    },
]


class DoctorPlanWorkspaceCreateDraftRequest(BaseModel):
    patient_id: int
    diagnosis: str = Field(min_length=2, max_length=500)
    rehabilitation_goals: str | None = Field(default=None, max_length=5000)
    medical_constraints: str | None = Field(default=None, max_length=5000)


def _status_group(status_value: str | None) -> str:
    status_lower = (status_value or "").lower()
    if status_lower in _DRAFT_STATUSES:
        return "draft"
    if status_lower in _PENDING_APPROVAL_STATUSES:
        return "pending_approval"
    if status_lower in _ACTIVE_PLAN_STATUSES:
        return "approved_active"
    return "other"


@router.get("/plan-workspace", response_model=DoctorPlanWorkspaceResponse)
def get_doctor_plan_workspace(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
    search: str | None = Query(default=None, max_length=120),
    status_group: str | None = Query(
        default=None, pattern="^(draft|pending_approval|approved_active|other)$"
    ),
    patient_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    doctor_user_id = get_user_id_as_int(current_user)

    assigned = (
        db.query(DoctorPatient.patient_id, User.encrypted_full_name.label("name"))
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.enrollment_status == "active",
        )
        .all()
    )
    patient_ids = [row.patient_id for row in assigned]
    patient_name_map: Dict[int, str] = {
        row.patient_id: row.name or f"Patient #{row.patient_id}" for row in assigned
    }

    # Narrow to a specific patient if the doctor passed `?patient_id=`.
    if patient_id is not None:
        if patient_id not in patient_ids:
            patient_ids = []
        else:
            patient_ids = [patient_id]

    if not patient_ids:
        return {
            "workflow": _WORKFLOW,
            "metrics": {
                "total_plans": 0,
                "drafts": 0,
                "pending_approval": 0,
                "approved_active": 0,
            },
            "plans": [],
            "pagination": {"page": page, "page_size": page_size, "total": 0},
        }

    plan_rows = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    metrics = {
        "total_plans": int(len(plan_rows)),
        "drafts": int(
            sum(1 for plan in plan_rows if (plan.status or "").lower() in _DRAFT_STATUSES)
        ),
        "pending_approval": int(
            sum(
                1 for plan in plan_rows if (plan.status or "").lower() in _PENDING_APPROVAL_STATUSES
            )
        ),
        "approved_active": int(
            sum(1 for plan in plan_rows if (plan.status or "").lower() in _ACTIVE_PLAN_STATUSES)
        ),
    }

    trimmed_search = (search or "").strip().lower()
    items: List[dict] = []
    for plan in plan_rows:
        patient_name = patient_name_map.get(plan.patient_id, f"Patient #{plan.patient_id}")
        group = _status_group(plan.status)
        if status_group and group != status_group:
            continue
        diagnosis = plan.diagnosis or ""
        if (
            trimmed_search
            and trimmed_search not in patient_name.lower()
            and trimmed_search not in diagnosis.lower()
        ):
            continue

        items.append(
            {
                "plan_id": plan.id,
                "patient_id": plan.patient_id,
                "patient_name": patient_name,
                "diagnosis": plan.diagnosis,
                "status": (plan.status or "draft").lower(),
                "status_group": group,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
                "updated_at": plan.updated_at.isoformat() if plan.updated_at else None,
            }
        )

    total_filtered = len(items)
    offset = (page - 1) * page_size
    paged_items = items[offset : offset + page_size]

    return {
        "workflow": _WORKFLOW,
        "metrics": metrics,
        "plans": paged_items,
        "pagination": {"page": page, "page_size": page_size, "total": total_filtered},
    }


@router.post(
    "/plan-workspace",
    response_model=DoctorPlanWorkspaceCreateDraftResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_doctor_plan_draft(
    payload: DoctorPlanWorkspaceCreateDraftRequest,
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    doctor_user_id = get_user_id_as_int(current_user)

    patient = (
        db.query(Patient)
        .join(DoctorPatient, DoctorPatient.patient_id == Patient.id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
            Patient.id == payload.patient_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if patient is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.NOT_ASSIGNED_TO_PATIENT),
        )

    diagnosis = payload.diagnosis.strip()
    goals = (payload.rehabilitation_goals or "").strip()
    constraints = (payload.medical_constraints or "").strip()
    sections = [value for value in [goals, constraints] if value]
    plan_text = "\n\n".join(sections) if sections else None

    from app.services.rehab_plan_lifecycle import demote_other_current_plans

    demote_other_current_plans(db, patient_id=patient.id, clinic_id=clinic_id)

    rehab_plan = RehabPlan(
        clinic_id=clinic_id,
        patient_id=patient.id,
        doctor_id=doctor_user_id,
        diagnosis=diagnosis,
        plan_text=plan_text,
        status="draft",
        # Not 1.0: a manual draft for a patient who already has plans is not
        # their first. Same helper the delivery path uses, so both agree.
        version_number=next_plan_version(db, patient.id, clinic_id),
        is_current_version=True,
        is_approved=False,
        short_term_goals=goals or None,
        activity_precautions=constraints or None,
        clinical_interpretation={
            "manual_draft": True,
            "rehabilitation_goals": goals or None,
            "medical_constraints": constraints or None,
        },
        ai_provider="manual_draft",
        ai_confidence_level="manual",
    )
    db.add(rehab_plan)
    db.commit()
    db.refresh(rehab_plan)

    return {
        "plan_id": rehab_plan.id,
        "patient_id": patient.id,
        "patient_name": patient.display_name or f"Patient #{patient.id}",
        "diagnosis": rehab_plan.diagnosis,
        "status": rehab_plan.status,
        "message": "Draft plan created",
    }
