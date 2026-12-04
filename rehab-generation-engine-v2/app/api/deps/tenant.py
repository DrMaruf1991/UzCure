from typing import Any, Dict, Optional

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.database import get_db
from app.models.caregiver import CaregiverLink
from app.models.clinic import Clinic
from app.models.clinic_domain import ClinicDomain
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.nurse_visit import NurseVisit
from app.models.patient import Patient
from app.models.user import User


def _normalize_host(raw_host: Optional[str]) -> Optional[str]:
    if not raw_host:
        return None
    host = raw_host.split(":", 1)[0].strip().lower()
    return host or None


def resolve_clinic_from_headers(
    db: Session,
    x_clinic_slug: Optional[str] = None,
    host: Optional[str] = None,
) -> Clinic:
    """Resolve the active clinic from connection headers, WITHOUT trusting any
    client-supplied clinic_id.

    This is the WebSocket-safe equivalent of ``resolve_clinic`` (which depends on
    the HTTP ``Request``). WebSocket handlers cannot use the HTTP ``Depends``
    chain, so they pass ``websocket.headers`` values here and get the same
    server-authoritative resolution by the same priority:

    1) ``X-Clinic-Slug`` header (ops/support fallback)
    2) host/domain mapping from the ``clinic_domains`` table
    3) the ``default`` clinic

    Raises ``HTTPException(503)`` if no clinic can be resolved, matching
    ``resolve_clinic``.
    """
    if x_clinic_slug:
        clinic = (
            db.query(Clinic)
            .filter(Clinic.slug == x_clinic_slug, Clinic.is_active.is_(True))
            .first()
        )
        if clinic:
            return clinic

    normalized = _normalize_host(host)
    if normalized:
        domain_match = (
            db.query(ClinicDomain)
            .filter(ClinicDomain.domain == normalized, ClinicDomain.is_active.is_(True))
            .first()
        )
        if domain_match:
            clinic = (
                db.query(Clinic)
                .filter(Clinic.id == domain_match.clinic_id, Clinic.is_active.is_(True))
                .first()
            )
            if clinic:
                return clinic

    clinic = db.query(Clinic).filter(Clinic.slug == "default", Clinic.is_active.is_(True)).first()
    if clinic:
        return clinic

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Clinic context could not be resolved",
    )


def resolve_clinic(
    request: Request,
    db: Session = Depends(get_db),
    x_clinic_slug: Optional[str] = Header(default=None, alias="X-Clinic-Slug"),
) -> Clinic:
    """
    Resolve active clinic by priority:
    1) X-Clinic-Slug header (ops/support fallback)
    2) host/domain mapping from clinic_domains table
    3) default clinic slug="default"
    """
    if x_clinic_slug:
        clinic = (
            db.query(Clinic)
            .filter(Clinic.slug == x_clinic_slug, Clinic.is_active.is_(True))
            .first()
        )
        if clinic:
            return clinic

    host = _normalize_host(request.headers.get("host"))
    if host:
        domain_match = (
            db.query(ClinicDomain)
            .filter(ClinicDomain.domain == host, ClinicDomain.is_active.is_(True))
            .first()
        )
        if domain_match:
            clinic = (
                db.query(Clinic)
                .filter(Clinic.id == domain_match.clinic_id, Clinic.is_active.is_(True))
                .first()
            )
            if clinic:
                return clinic

    clinic = db.query(Clinic).filter(Clinic.slug == "default", Clinic.is_active.is_(True)).first()
    if clinic:
        return clinic

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Clinic context could not be resolved",
    )


# Feature flag (env: FEATURE_FLAG_ENFORCE_CLINIC_MEMBERSHIP) that turns on
# per-request tenant-membership enforcement in get_current_clinic_id. Default
# OFF -> behaviour is byte-identical to before. Roll out via env override on the
# staging slot, validate, then production (mirrors the RLS staging pattern).
ENFORCE_CLINIC_MEMBERSHIP_FLAG = "enforce_clinic_membership"


def get_optional_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> Optional[User]:
    """Resolve the authenticated user if a valid token is present, else None.

    Deliberately NEVER raises: it keeps get_current_clinic_id non-blocking for
    unauthenticated requests (auth-required routes still enforce auth via their
    own get_current_user). Token lookup mirrors get_token_from_request: the
    httpOnly cookie first, then the Authorization: Bearer header.
    """
    token = request.cookies.get(settings.COOKIE_NAME_ACCESS) or request.cookies.get("access_token")
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if not token:
        return None
    try:
        from app.core.security import decode_token, parse_positive_int_claim

        payload = decode_token(token)
        sub = parse_positive_int_claim(payload["sub"])
        sid = parse_positive_int_claim(payload["sid"])
        user = db.query(User).filter(User.id == sub).first()
        from app.core.session_guard import session_auth_failure

        if session_auth_failure(db, user=user, sid=sid) is not None:
            return None
        # A workspace session carries the clinic the server resolved for it at
        # sign-in. Keyed on being a workspace session, NOT on being read-only:
        # those were one claim, and separating them without updating this copy
        # left every `Depends(get_current_clinic_id)` endpoint scoped to the API
        # host's default clinic instead of the doctor's own. The visible symptom
        # was an empty patient roster — /doctor-patient/my returned list[0] for a
        # doctor with patients, so the plan composer rendered its "no patients"
        # state. Older tokens carry only the read-only claim, so both are read.
        workspace_session = (
            payload.get("workspace_session") is True or payload.get("workspace_read_only") is True
        )
        if workspace_session:
            token_clinic_id = payload.get("current_clinic_id")
            if token_clinic_id is None:
                token_clinic_id = payload.get("active_clinic_id")
            if token_clinic_id is None:
                token_clinic_id = payload.get("clinic_id")
            if token_clinic_id is not None:
                clinic_id = parse_positive_int_claim(token_clinic_id)
                token_clinic = (
                    db.query(Clinic)
                    .filter(Clinic.id == clinic_id, Clinic.is_active.is_(True))
                    .first()
                )
                if token_clinic is not None:
                    setattr(user, "current_clinic", token_clinic)
                    setattr(user, "current_workspace_session", True)
                    setattr(
                        user,
                        "current_workspace_read_only",
                        payload.get("workspace_read_only") is True,
                    )
        return user
    except Exception:
        return None


def get_current_clinic_id(
    clinic: Clinic = Depends(resolve_clinic),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
) -> int:
    if (
        current_user is not None
        and (
            getattr(current_user, "current_workspace_session", False) is True
            or getattr(current_user, "current_workspace_read_only", False) is True
        )
        and getattr(current_user, "current_clinic", None) is not None
    ):
        clinic = current_user.current_clinic

    # RLS Stage 2: record the resolved clinic for the per-transaction tenant
    # variable so the policies enforce — EXCEPT for platform admins (role
    # "admin"), who legitimately read across clinics (e.g. the platform-stats
    # dashboard aggregates patients/plans per clinic). Leaving their
    # app.clinic_id UNSET keeps them allow-all under RLS enforcement, matching
    # their existing app-layer cross-clinic access (build_user_clinic_access_context
    # grants role "admin" unconditional access). clinic_admins and every other
    # role stay clinic-scoped. No-op for behavior while the rls_tenant_isolation
    # flag is off.
    from app.db.rls_session import (
        apply_rls_context_to_transaction,
        set_bypass_rls,
        set_current_clinic,
        set_current_user,
    )

    if current_user is None or current_user.role != "admin":
        set_current_clinic(clinic.id)
        set_current_user(current_user.id if current_user is not None else None)
    else:
        # Platform admin: cross-clinic by design, so no single clinic to scope
        # to. Under the permissive policy leaving app.clinic_id unset already
        # meant allow-all and nothing had to be said. Under the strict policy
        # unset DENIES, so the intent is now stated explicitly instead of being
        # inferred from an absence — which also means an admin request that
        # loses its clinic for any other reason is no longer indistinguishable
        # from a deliberate cross-clinic read.
        set_bypass_rls(True)

    # resolve_clinic/get_optional_current_user already queried through this
    # Session, so its transaction began before the ContextVars above existed.
    # Apply them to the CURRENT transaction as well as future transactions.
    apply_rls_context_to_transaction(db)

    # Tenant-membership enforcement (flag-gated, default OFF). The active clinic
    # may be selected via the client-supplied X-Clinic-Slug header; without this
    # check an authenticated user could name a clinic they have no membership or
    # enrollment in and operate on its data. With the flag on we reject that 403.
    # Inert for unauthenticated requests; nurse/caregiver stay visit/link scoped
    # (and are additionally backstopped by require_patient_access).
    if current_user is not None:
        from app.services.feature_flags import is_enabled

        if is_enabled(
            ENFORCE_CLINIC_MEMBERSHIP_FLAG,
            user_id=current_user.id,
            clinic_id=clinic.id,
            db=db,
        ):
            build_user_clinic_access_context(db, current_user, clinic, require_access=True)
    return clinic.id


def get_active_patient_enrollment(db: Session, user_id: int, clinic_id: int) -> Optional[Patient]:
    return (
        db.query(Patient)
        .filter(
            Patient.user_id == user_id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .order_by(Patient.enrolled_at.desc(), Patient.id.desc())
        .first()
    )


def get_active_doctor_membership(
    db: Session, doctor_user_id: int, clinic_id: int
) -> Optional[DoctorClinicMembership]:
    return (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == doctor_user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
            DoctorClinicMembership.status == "active",
        )
        .order_by(
            DoctorClinicMembership.is_primary_membership.desc(),
            DoctorClinicMembership.joined_at.desc(),
            DoctorClinicMembership.id.desc(),
        )
        .first()
    )


def get_active_caregiver_link(
    db: Session, caregiver_user_id: int, clinic_id: int
) -> Optional[CaregiverLink]:
    """Return an active caregiver link inside the resolved clinic only."""
    return (
        db.query(CaregiverLink)
        .join(Patient, Patient.id == CaregiverLink.patient_id)
        .filter(
            CaregiverLink.caregiver_user_id == caregiver_user_id,
            CaregiverLink.is_active.is_(True),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .order_by(CaregiverLink.accepted_at.desc(), CaregiverLink.id.desc())
        .first()
    )


def build_user_clinic_access_context(
    db: Session, user: User, clinic: Clinic, require_access: bool = False
) -> Dict[str, Any]:
    patient_enrollment = None
    doctor_membership = None
    clinic_admin_membership = None
    has_access = user.role == "admin"

    if user.role == "patient":
        patient_enrollment = get_active_patient_enrollment(db, user.id, clinic.id)
        has_access = patient_enrollment is not None
    elif user.role == "doctor":
        doctor_membership = get_active_doctor_membership(db, user.id, clinic.id)
        has_access = doctor_membership is not None
    elif user.role == "clinic_admin":
        # Clinic admin has access to their assigned clinic
        clinic_admin_membership = get_active_doctor_membership(db, user.id, clinic.id)
        has_access = clinic_admin_membership is not None
    elif user.role == "nurse":
        # Nurse access is visit-scoped. Joining through Patient makes the
        # clinic boundary explicit because NurseVisit has no clinic_id column.
        has_access = (
            db.query(NurseVisit.id)
            .join(Patient, Patient.id == NurseVisit.patient_id)
            .filter(
                NurseVisit.assigned_nurse_user_id == user.id,
                NurseVisit.status.in_(("scheduled", "in_progress")),
                Patient.clinic_id == clinic.id,
                Patient.enrollment_status == "active",
            )
            .first()
            is not None
        )
    elif user.role == "caregiver":
        # Caregiver access derives from an active caregiver_link to a patient.
        caregiver_link = get_active_caregiver_link(db, user.id, clinic.id)
        has_access = caregiver_link is not None
    elif user.role == "gp":
        # GP (family doctor) access is territorial and per-PATIENT, not
        # clinic-membership: the model (app/api/deps/territorial_access.py) has no
        # gp<->clinic relationship at all — a GP reaches patients through an
        # active TerritorialAssignment, not through belonging to a clinic. Clinic
        # context is therefore permitted here, and the real boundary is
        # require_patient_access, which requires that territorial grant for every
        # patient the GP touches. Without this branch a GP falls through to
        # has_access=False and the tenant-membership flag would 403 every GP
        # request, which is why the flag could not be enabled.
        has_access = True
    elif user.role == "admin":
        has_access = True

    context = {
        "current_clinic_id": clinic.id,
        "clinic": clinic,
        "has_access": has_access,
        "patient_enrollment": patient_enrollment,
        "doctor_membership": doctor_membership,
        "clinic_admin_membership": clinic_admin_membership,
    }

    if require_access and not has_access:
        if user.role == "patient":
            detail = "Patient does not have an active enrollment in the requested clinic"
        elif user.role == "doctor":
            detail = "Doctor does not have an active membership in the requested clinic"
        elif user.role == "clinic_admin":
            detail = "Clinic admin does not have an active membership in the requested clinic"
        else:
            detail = "User does not have access to the requested clinic"

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )

    return context
