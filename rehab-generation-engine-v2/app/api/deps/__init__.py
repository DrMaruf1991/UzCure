from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Optional
from fastapi import Depends, HTTPException, status, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.core.security import decode_token, parse_positive_int_claim
from app.core.config import settings
from app.core.exception_handler import AppException
from app.db.database import get_db
from app.core.messages import extract_lang_from_header, get_message, MessageKey
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.user import User
from app.api.deps.tenant import (
    resolve_clinic,
    get_current_clinic_id,
    build_user_clinic_access_context,
)
from app.api.deps.patient_access import assert_patient_access

security = HTTPBearer(auto_error=False)  # auto_error=False to allow cookie fallback


def get_token_from_request(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> str:
    """
    Extract JWT access token from the request.

    Lookup order (first hit wins):
      1. ``mr_at`` cookie — the new httpOnly cookie set by login/refresh.
      2. ``access_token`` cookie — legacy name kept during rollout.
      3. ``Authorization: Bearer`` header — mobile / server-to-server.

    Cookies come first because web browsers attach them automatically,
    which means a page reload stays authenticated. The Bearer fallback
    keeps existing mobile apps + CI scripts working while the frontend
    migrates off localStorage tokens.
    """
    token_from_cookie = request.cookies.get(settings.COOKIE_NAME_ACCESS) or request.cookies.get(
        "access_token"
    )
    if token_from_cookie:
        return token_from_cookie

    if credentials:
        return credentials.credentials

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=get_message(MessageKey.INVALID_TOKEN),
        headers={"WWW-Authenticate": "Bearer"},
    )


def enforce_password_change(user: User, path: str) -> None:
    """An administrator-issued password opens /api/auth/ and nothing else."""
    if getattr(user, "must_change_password", False) and not path.startswith("/api/auth/"):
        raise AppException.forbidden(MessageKey.PASSWORD_CHANGE_REQUIRED)


# One stamp a minute is all any reader of last_seen_at needs: presence is a
# five-minute window (patient_care_team.ONLINE_WITHIN_MINUTES) and stale-session
# pruning counts days. Stamping every request wrote a user_sessions row and a
# COMMIT for every two-second poll.
_LAST_SEEN_STAMP_INTERVAL = timedelta(seconds=60)


def _authenticate_session(
    db: Session, payload: dict, user_id: int, sid_int: int, clinic: Clinic, path: str
) -> tuple[User, Clinic]:
    """Every read and write authentication makes before the RLS identity exists.

    Runs in the threadpool. Each statement is blocking psycopg2 I/O, and on the
    event loop one slow pool checkout froze every request, the dispatcher and
    every heartbeat of the process (durability review F1).
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message(MessageKey.USER_NOT_FOUND)
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.ACCOUNT_DEACTIVATED),
        )

    # Enforce session revocation, then bump last_seen_at. Logout / admin
    # force-revoke sets UserSession.revoked_at; without this check a stolen or
    # logged-out access token stays valid until natural expiry — unacceptable
    # for PHI. A token carrying a sid whose session is revoked/missing is denied.
    from app.models.user_session import UserSession as _UserSession

    session_row = (
        db.query(_UserSession)
        .filter(_UserSession.id == sid_int, _UserSession.user_id == user.id)
        .first()
    )
    now = datetime.now(timezone.utc)
    session_expiry = getattr(session_row, "expires_at", None) if session_row else None
    if session_expiry is not None and session_expiry.tzinfo is None:
        session_expiry = session_expiry.replace(tzinfo=timezone.utc)
    if (
        session_row is None
        or session_row.revoked_at is not None
        or session_row.is_active is not True
        or session_expiry is None
        or session_expiry <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=get_message(MessageKey.INVALID_TOKEN),
            headers={"WWW-Authenticate": "Bearer"},
        )
    last_seen = session_row.last_seen_at
    if last_seen is not None and last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)
    if last_seen is None or now - last_seen >= _LAST_SEEN_STAMP_INTERVAL:
        session_row.last_seen_at = now
        db.commit()

    enforce_password_change(user, path)

    token_clinic_id = payload.get("current_clinic_id")
    if token_clinic_id is None:
        token_clinic_id = payload.get("active_clinic_id")
    if token_clinic_id is None:
        token_clinic_id = payload.get("clinic_id")

    if token_clinic_id is not None:
        try:
            parsed_token_clinic_id = parse_positive_int_claim(token_clinic_id)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=get_message(MessageKey.INVALID_TOKEN),
            )
        if parsed_token_clinic_id != clinic.id:
            # A workspace session carries the clinic the server resolved and
            # access-checked for it at sign-in, signed into the token. The
            # request host resolves a different clinic (the API domain's
            # default), so without this the signed clinic loses to the host and
            # every clinic-scoped reviewer role answers 401.
            #
            # This used to test workspace_read_only alone, which conflated "may
            # not write" with "carries its own clinic". Making those sessions
            # writable therefore broke their clinic context. Both claims are
            # honoured now: read-only sessions keep working exactly as before.
            if (
                payload.get("workspace_read_only") is True
                or payload.get("workspace_session") is True
            ):
                token_clinic = (
                    db.query(Clinic)
                    .filter(Clinic.id == parsed_token_clinic_id, Clinic.is_active.is_(True))
                    .first()
                )
                if token_clinic:
                    clinic = token_clinic
                else:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail=get_message(MessageKey.INVALID_TOKEN),
                    )
            else:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Token clinic context does not match the current domain clinic",
                )
    return user, clinic


def _clinic_access(db: Session, user: User, clinic: Clinic) -> dict:
    # A throttled request has not committed, so the transaction resolve_clinic
    # opened is still current and began before the identity existed. Apply the
    # identity to it, as get_current_clinic_id does (tenant.py:242-245).
    from app.db.rls_session import apply_rls_context_to_transaction

    apply_rls_context_to_transaction(db)
    return build_user_clinic_access_context(db=db, user=user, clinic=clinic, require_access=False)


async def get_current_user(
    request: Request,
    token: str = Depends(get_token_from_request),
    db: Session = Depends(get_db),
    clinic: Clinic = Depends(resolve_clinic),
) -> User:
    return await authenticate_session_in_clinic(request, token, db, clinic)


async def authenticate_session_in_clinic(
    request: Request, token: str, db: Session, clinic: Clinic
) -> User:
    """The one session authentication, for a clinic the caller has already resolved.

    get_current_user resolves the clinic from the request (X-Clinic-Slug, host,
    default). A protected media playback handle names the clinic it was issued
    for instead (features/plan_generation/infrastructure/media_playback.py),
    because a browser media element cannot send X-Clinic-Slug. Both paths run
    exactly these checks: signed token, live session, active account, password
    change, token clinic agreement, RLS identity, current clinic access record
    and the doctor specialty hold.
    """
    payload = decode_token(token)
    try:
        user_id = parse_positive_int_claim(payload["sub"])
        sid_int = parse_positive_int_claim(payload["sid"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=get_message(MessageKey.INVALID_TOKEN)
        )
    user, clinic = await run_in_threadpool(
        _authenticate_session, db, payload, user_id, sid_int, clinic, request.url.path
    )

    # Set HERE, on the event loop, never inside a threadpool call: a ContextVar
    # set in the pool is discarded when the call returns, and the route and
    # every later transaction's after_begin listener read these. That is why
    # this dependency stays `async def` instead of becoming a plain `def`.
    from app.db.rls_session import set_bypass_rls, set_current_clinic, set_current_user

    set_current_user(user.id)
    if user.role == "admin":
        set_bypass_rls(True)
    else:
        set_current_clinic(clinic.id)

    clinic_access = await run_in_threadpool(_clinic_access, db, user, clinic)
    workspace_read_only = payload.get("workspace_read_only") is True
    # Session origin selects the signed clinic, never access authority. Recheck
    # current membership/enrollment even when it was valid at workspace login.
    # Older read-only tokens also carry their clinic without the newer claim.
    workspace_session = workspace_read_only or payload.get("workspace_session") is True
    setattr(user, "current_clinic", clinic)
    setattr(
        user,
        "current_has_clinic_access",
        bool(clinic_access.get("has_access", False)),
    )
    setattr(user, "current_workspace_read_only", workspace_read_only)
    setattr(user, "current_workspace_session", workspace_session)
    setattr(user, "current_patient_enrollment", clinic_access["patient_enrollment"])
    setattr(user, "current_doctor_membership", clinic_access["doctor_membership"])
    setattr(user, "current_session_id", sid_int)
    await _hold_a_doctor_without_a_specialty(request, db, user, workspace_read_only)
    return user


async def _hold_a_doctor_without_a_specialty(
    request: Request, db: Session, user: User, workspace_read_only: bool
) -> None:
    """Record whether a doctor still has to choose a specialty, and hold them if so (ADD-SPEC-005).

    `user.current_specialty_required` is the one source both this hold and
    /auth/session-context read. It is read from the database on every request, so a
    declaration releases the same session on its very next request. The hold is
    server-side, so no deep link, stale tab or direct call walks past the web client's
    selection step; only apps that opt in via `app.state.enforce_doctor_specialty` hold
    (the web API — the mobile API has no selection screen yet), and 428
    SPECIALTY_REQUIRED is raised only for paths the selection step does not need.
    """
    setattr(user, "current_specialty_required", False)
    if user.role != "doctor":
        return
    from app.services.doctor_specialty import specialty_gate_applies, specialty_required

    def stored_specialty():
        from app.services.doctor_specialty import confirm_pending_specialty_in_own_transaction

        doctor = db.query(Doctor).filter(Doctor.user_id == user.id).first()
        if getattr(doctor, "specialty_status", None) == "pending":
            # A pending choice is confirmed on the doctor's next request after the last
            # system-admin condition turns true, whichever path turned it (ADD-SPEC-010).
            # In its own transaction: never commit the request's session here (review F3).
            if confirm_pending_specialty_in_own_transaction(doctor.id):
                db.refresh(doctor)
        value = getattr(doctor, "specialty", None)
        return value if isinstance(value, str) else None

    required = specialty_required(
        role=user.role, specialty=await run_in_threadpool(stored_specialty)
    )
    setattr(user, "current_specialty_required", required)
    app_state = getattr(getattr(request, "app", None), "state", None)
    if (
        required
        and getattr(app_state, "enforce_doctor_specialty", False)
        and specialty_gate_applies(
            path=request.url.path, method=request.method, workspace_read_only=workspace_read_only
        )
    ):
        raise AppException(status_code=428, message_key=MessageKey.SPECIALTY_REQUIRED)


def require_patient():
    """Factory function for patient-only endpoints."""

    async def patient_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != "patient":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=get_message(MessageKey.PATIENT_ACCESS_REQUIRED),
            )
        return current_user

    return patient_checker


def require_doctor():
    """Factory function for doctor-only endpoints.

    Doctor ONLY. The platform admin used to be admitted here and by
    ``ensure_verified_doctor``, which made every doctor surface -- alert lists,
    lab review queues, pending plans, MDT dashboards, patient search -- readable
    by system administration. Administration is not a clinical role; the same
    rule is stated for per-patient access in app/api/deps/patient_access.py.
    """

    async def doctor_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != "doctor":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=get_message(MessageKey.DOCTOR_ACCESS_REQUIRED),
            )
        return current_user

    return doctor_checker


@lru_cache(maxsize=1)
def require_verified_doctor():
    """Factory for the verified-doctor dependency.

    Memoized (returns the SAME callable every call) so that the object bound
    into routes via ``Depends(require_verified_doctor())`` is identical to the
    one a test obtains by calling ``require_verified_doctor()`` again. FastAPI
    resolves ``app.dependency_overrides`` by callable identity, so without this
    a test override targeted a fresh closure that the route never used — the
    override silently missed and the real DB-backed gate ran (HTTP 403). The
    checker is stateless (reads ``current_user``/``db`` per request), so sharing
    one instance is safe and changes no production behavior.
    """

    async def verified_doctor_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        return await run_in_threadpool(ensure_verified_doctor, current_user, db)

    return verified_doctor_checker


def ensure_verified_doctor(current_user: User, db: Session) -> User:
    """Apply the canonical verified-doctor check outside a route dependency.

    Mixed-role endpoints (such as the unified inbox) cannot attach the doctor
    dependency to the whole route because non-doctors may still mutate their
    own ordinary notifications.  Alert branches call this function so they use
    exactly the same authority as doctor-only endpoints.
    """
    # Doctor only. The "admin" branch that once passed here is why an admin
    # session could list every clinic's alerts and lab queues (see require_doctor).
    if current_user.role != "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.DOCTOR_ACCESS_REQUIRED),
        )
    doctor = db.query(Doctor).filter(Doctor.user_id == current_user.id).first()
    if not doctor or not doctor.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.DOCTOR_VERIFICATION_REQUIRED),
        )
    return current_user


def require_role(role: str):
    """Factory function for specific role."""

    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=f"{role} access required"
            )
        return current_user

    return role_checker


def require_admin():
    """Factory function for admin-only endpoints."""

    async def admin_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=get_message(MessageKey.ADMIN_ACCESS_REQUIRED),
            )
        return current_user

    return admin_checker


def get_user_id_as_int(current_user: User) -> int:
    """Get user ID as integer from User model."""
    return current_user.id


def require_roles(allowed_roles: list):
    """Factory function for multiple allowed roles."""

    async def roles_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=f"Required roles: {allowed_roles}"
            )
        return current_user

    return roles_checker


def require_nurse():
    """Factory function for nurse-accessible endpoints (nurse, doctor, admin)."""

    async def nurse_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in ["nurse", "doctor", "admin"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Nurse, doctor, or admin access required",
            )
        return current_user

    return nurse_checker


def require_caregiver():
    """Factory function for caregiver-accessible endpoints (caregiver, nurse, doctor, admin)."""

    async def caregiver_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in ["caregiver", "nurse", "doctor", "admin"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Caregiver, nurse, doctor, or admin access required",
            )
        return current_user

    return caregiver_checker


def require_caregiver_only():
    """Factory function for strictly caregiver-only endpoints."""

    async def caregiver_only_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role != "caregiver":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Caregiver access required",
            )
        return current_user

    return caregiver_only_checker


def verify_caregiver_patient_access(
    caregiver_user_id: int,
    patient_id: int,
    db: Session,
    require_flag: Optional[str] = None,
):
    """
    Verify that a caregiver user has an active link to the given patient.

    Args:
        caregiver_user_id: ID of the user with role=caregiver.
        patient_id: Patient record ID (patients.id).
        db: Active SQLAlchemy session.
        require_flag: Patient-visible permission label (see
            ``CAREGIVER_PERMISSIONS``) the link must also carry, e.g. "labs".
            None checks only that the link exists and is active.

    Returns:
        The active CaregiverLink record.

    Raises:
        HTTPException 403 if no valid link exists or permission flag is unset.

    Was ``require_can_log: bool`` — one hard-coded flag out of eight, so every
    OTHER permission on the link had no gate at all and three of them
    (pain_reports, observations, message_doctor) were read nowhere in ``app/``.
    A privacy screen that offers eight switches needs one gate that takes the
    name of the switch, not eight call sites each re-deriving the check.
    """
    from app.models.caregiver import (
        PERMISSION_COLUMNS,
        CaregiverLink,
        granted_caregiver_link_filter,
    )

    link = (
        db.query(CaregiverLink)
        .filter(
            granted_caregiver_link_filter(
                caregiver_user_id=caregiver_user_id, patient_id=patient_id
            )
        )
        .first()
    )
    if not link:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active caregiver link found for this patient",
        )
    if require_flag is not None:
        column = PERMISSION_COLUMNS.get(require_flag)
        # An unknown label is a programming error, and the safe reading of
        # "I could not evaluate this permission" is "denied", never "allowed".
        if column is None or not getattr(link, column, False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"The patient has not shared {require_flag} with you",
            )
    return link


def require_clinic_admin():
    """Factory function for clinic admin endpoints (clinic_admin, admin).

    Beyond the role check, a clinic_admin MUST administer the clinic resolved
    from the request (X-Clinic-Slug / host). Without this gate a clinic_admin
    could target any clinic's patients by switching the slug header — the
    handlers below only filter `Patient.clinic_id == clinic_id` and never
    re-verify membership. Super-admin (role="admin") spans all clinics.
    """

    async def clinic_admin_checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        clinic: Clinic = Depends(resolve_clinic),
    ) -> User:
        if current_user.role not in ["clinic_admin", "admin"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Clinic admin access required",
            )
        # Same rule as get_current_user: a workspace session's signed clinic
        # wins over the one the request host resolved. Keyed on being a
        # workspace session rather than on being read-only, so a writable
        # reviewer clinic_admin is gated against the clinic they actually
        # administer instead of the API domain's default.
        if (
            getattr(current_user, "current_workspace_session", False) is True
            or getattr(current_user, "current_workspace_read_only", False) is True
        ) and getattr(current_user, "current_clinic", None) is not None:
            clinic = current_user.current_clinic

        # Membership gate — raises 403 if this clinic_admin does not run the
        # resolved clinic. No-op for super-admin (has_access always True).
        await run_in_threadpool(build_user_clinic_access_context, db, current_user, clinic, True)
        return current_user

    return clinic_admin_checker


def require_patient_access(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
) -> int:
    """Per-patient access guard for any endpoint with a client-supplied patient_id.

    Resolves the path/query ``patient_id`` and enforces the role-aware ownership
    rules in :func:`app.api.deps.patient_access.assert_patient_access` (doctor ->
    assignment, patient -> self, nurse -> visit, caregiver -> link, clinic_admin
    -> patient-in-clinic, admin -> refused). Raises 403 on violation. Returns the
    validated ``patient_id`` so handlers may also depend on the return value.

    Usage:
        @router.get("/patient/{patient_id}")
        def handler(patient_id: int, _: int = Depends(require_patient_access)):
            ...
    """
    assert_patient_access(db, current_user, patient_id, clinic_id)
    return patient_id


def get_lang(request: Request) -> str:
    """Extract language from Accept-Language header."""
    return extract_lang_from_header(request.headers.get("accept-language"))
