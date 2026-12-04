"""
Patient Documents API - Unified Document Access
================================================
Provides a unified view of all patient documents:
- Rehabilitation plan
- Lab results
- Medication list
- Uploaded documents

Endpoints:
  GET  /api/patient/documents           - Get all documents list
  GET  /api/patient/documents/summary   - Get document summary with counts
"""

from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.rehab_plan import RehabPlan
from app.services.patient_plan_access import (
    current_of,
    patient_readable_plans,
    version_truth,
)
from app.core.messages import get_message, MessageKey

router = APIRouter(prefix="/patient", tags=["Patient Documents"])


# ============================================================================
# SCHEMAS
# ============================================================================


class DocumentItem(BaseModel):
    """Single document item."""

    id: str  # Composite ID: type_id (e.g., "plan_123", "lab_456")
    doc_type: str  # plan, lab, medication, file
    title: str
    # FLOW-012. Every plan row in this list is delivered/active/paused/completed
    # including the versions that were replaced, so nothing in the item said
    # which one the patient is actually on. Only plan documents set these; for
    # a lab or a medication "current version" has no meaning, hence the
    # defaults rather than a per-type union.
    is_current_version: bool = True
    superseded_by_plan_id: Optional[int] = None
    subtitle: Optional[str] = None
    date: datetime
    status: Optional[str] = None  # For labs: normal, abnormal
    is_new: bool = False
    download_url: Optional[str] = None  # URL for downloading document

    # Machine keys for the two fields this endpoint used to send as English
    # prose only. `title` and `status` are humanised server-side ("Rehabilitation
    # Plan", "Approved"), which is readable but untranslatable: the client
    # receives finished English and has nothing to look up. Measured on
    # production, /dashboard/patient-documents rendered "Rehabilitation Plan",
    # "plan" and "Approved" to a patient reading Uzbek.
    #
    # These carry the underlying identifier so the client can render the
    # patient's language. Both are ADDITIVE and optional — `title` and `status`
    # keep their existing values and shape, so no existing consumer changes.
    title_key: Optional[str] = None
    status_key: Optional[str] = None  # raw lifecycle value, e.g. "approved"
    status_count: Optional[int] = None  # for counted statuses ("N active")


class DocumentListResponse(BaseModel):
    """List of all documents."""

    total: int
    documents: List[DocumentItem]


class DocumentSummary(BaseModel):
    """Document summary with counts."""

    total_documents: int
    plans: int
    lab_results: int
    medications: int
    uploaded_files: int
    unread_count: int


# ============================================================================
# HELPERS
# ============================================================================


def get_patient_from_user(db: Session, user: User, clinic_id: int) -> Patient:
    """Get patient record from user."""
    patient = (
        db.query(Patient).filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return patient


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("/documents", response_model=DocumentListResponse)
def get_documents(
    doc_type: Optional[str] = Query(None, description="Filter by type: plan, lab, medication"),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get unified list of all patient documents.
    Combines plans, labs, medications into a single sortable list.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)

    documents = []

    # Get rehabilitation plans (if not filtered or filter is "plan")
    if not doc_type or doc_type == "plan":
        # The shared patient-readable projection. This listed EVERY plan row
        # with no status filter at all, so a patient's documents included the
        # doctor's drafts and the rejected and blocked versions, each with a
        # download link, beside the plans they were actually given.
        plans = (
            patient_readable_plans(db, patient_id=patient.id, clinic_id=clinic_id)
            .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
            .limit(10)
            .all()
        )
        # Derived from the rows just fetched, not from a second statement: the
        # projection here IS the readable set, so the current plan is one of
        # these rows and both facts come from one snapshot.
        current_plan_id = current_of(plans)

        for plan in plans:
            status_label = {
                "draft": "Draft",
                "validated": "Pending approval",
                "approved": "Approved",
                "delivered": "Delivered",
                "active": "Active",
                "paused": "Paused",
                "completed": "Completed",
                "expired": "Expired",
                "rejected": "Rejected",
                "blocked": "Blocked",
            }.get(plan.status, plan.status)

            documents.append(
                DocumentItem(
                    id=f"plan_{plan.id}",
                    doc_type="plan",
                    title="Rehabilitation Plan",
                    title_key="docTitleRehabPlan",
                    status_key=plan.status,
                    **version_truth(plan, current_plan_id),
                    subtitle=f"Phase: {plan.current_phase}"
                    if hasattr(plan, "current_phase") and plan.current_phase
                    else None,
                    date=plan.created_at,
                    status=status_label,
                    is_new=False,
                    download_url=f"/api/patient/plan/{plan.id}/download",
                )
            )

    # Get lab results (if not filtered or filter is "lab")
    if not doc_type or doc_type == "lab":
        labs = (
            db.query(PatientLabResult)
            .filter(PatientLabResult.patient_id == patient.id)
            .order_by(PatientLabResult.collected_at.desc())
            .limit(20)
            .all()
        )

        for lab in labs:
            # The stored assessment is the one interpretation
            # (app.domain.lab_result_assessment). None = UNASSESSED: no
            # status is claimed, so the client shows its neutral label.
            status = {True: "abnormal", False: "normal"}.get(lab.is_abnormal)

            documents.append(
                DocumentItem(
                    id=f"lab_{lab.id}",
                    doc_type="lab",
                    # A lab test name is clinical content, not chrome — it is
                    # not translated, only its status is.
                    title=lab.test_name,
                    status_key=status,
                    subtitle=f"{lab.value} {lab.unit}"
                    if hasattr(lab, "value") and hasattr(lab, "unit")
                    else None,
                    date=lab.collected_at if hasattr(lab, "collected_at") else lab.created_at,
                    status=status,
                    is_new=False,
                    download_url=f"/api/patient-labs/download/{lab.id}"
                    if hasattr(lab, "id")
                    else None,
                )
            )

    # Get medications list (if not filtered or filter is "medication")
    if not doc_type or doc_type == "medication":
        medications = (
            db.query(PatientMedication)
            .filter(PatientMedication.patient_id == patient.id, PatientMedication.is_active == True)
            .order_by(PatientMedication.created_at.desc())
            .all()
        )

        # Group medications into a single document
        if medications:
            med_names = [m.drug_name for m in medications[:5]]
            subtitle = ", ".join(med_names)
            if len(medications) > 5:
                subtitle += f" (+{len(medications) - 5} more)"

            documents.append(
                DocumentItem(
                    id="medication_list",
                    doc_type="medication",
                    title="Current Medications",
                    title_key="docTitleCurrentMedications",
                    status_key="medications_active",
                    status_count=len(medications),
                    subtitle=subtitle,
                    date=medications[0].created_at if medications else datetime.now(timezone.utc),
                    status=f"{len(medications)} active",
                    is_new=False,
                    download_url=f"/api/patient-medications/{patient.id}/download",
                )
            )

    # Sort by date descending
    documents.sort(key=lambda x: x.date, reverse=True)

    # Apply limit
    documents = documents[:limit]

    return DocumentListResponse(total=len(documents), documents=documents)


@router.get("/documents/summary", response_model=DocumentSummary)
def get_documents_summary(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get document counts and summary.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)

    # Count plans
    # The same projection the list uses, so the badge cannot count documents
    # the list will not show — it counted drafts, rejected and blocked plans.
    plans_count = patient_readable_plans(db, patient_id=patient.id, clinic_id=clinic_id).count()

    # Count labs
    labs_count = (
        db.query(PatientLabResult).filter(PatientLabResult.patient_id == patient.id).count()
    )

    # Count active medications
    meds_count = (
        db.query(PatientMedication)
        .filter(PatientMedication.patient_id == patient.id, PatientMedication.is_active == True)
        .count()
    )

    # Uploaded files (placeholder - would need a uploads table)
    files_count = 0

    total = plans_count + labs_count + (1 if meds_count > 0 else 0) + files_count

    return DocumentSummary(
        total_documents=total,
        plans=plans_count,
        lab_results=labs_count,
        medications=1 if meds_count > 0 else 0,  # Meds grouped as one doc
        uploaded_files=files_count,
        unread_count=0,  # Would need read tracking
    )
