"""Explicit router manifest for the doctor and patient mobile API."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute

from app.api.endpoints.about_safety import router as about_safety_router
from app.api.endpoints.audit import router as audit_router
from app.api.endpoints.auth import router as auth_router
from app.api.endpoints.caregiver_notifications import router as caregiver_notifications_router
from app.api.endpoints.caregiver_scope import router as caregiver_scope_router
from app.api.endpoints.caregivers import router as caregivers_router
from app.api.endpoints.certifications import router as certifications_router
from app.api.endpoints.checkin import router as checkin_router
from app.api.endpoints.doctor.activity import router as doctor_activity_router
from app.api.endpoints.doctor.approvals import router as doctor_approvals_router
from app.api.endpoints.doctor.audit import router as doctor_audit_router
from app.api.endpoints.doctor.dashboard import router as doctor_dashboard_router
from app.api.endpoints.doctor.monitoring import router as doctor_monitoring_router
from app.api.endpoints.doctor.patient_journey import router as doctor_patient_journey_router
from app.api.endpoints.doctor.patients import router as doctor_patients_router
from app.api.endpoints.doctor.rewards import router as doctor_rewards_router
from app.api.endpoints.doctor.safety import router as doctor_safety_router
from app.api.endpoints.doctor.today import router as doctor_today_router
from app.api.endpoints.doctor_education import router as doctor_education_router
from app.api.endpoints.doctor_notifications import router as doctor_notifications_router
from app.api.endpoints.doctor_patient import router as doctor_patient_router
from app.api.endpoints.doctor_profiles import router as doctor_profiles_router
from app.api.endpoints.inbox import router as inbox_router
from app.api.endpoints.mdt_coordination import router as mdt_coordination_router
from app.api.endpoints.messages import router as messages_router
from app.api.endpoints.mobile_daily_plan import router as mobile_daily_plan_router
from app.api.endpoints.mobile_devices import router as mobile_devices_router
from app.api.endpoints.notifications import router as notifications_router
from app.api.endpoints.nurse_visits import router as nurse_visits_router
from app.api.endpoints.patient_allergies import router as patient_allergies_router
from app.api.endpoints.patient_care_team import router as patient_care_team_router
from app.api.endpoints.patient_dashboard import router as patient_dashboard_router
from app.api.endpoints.patient_documents import router as patient_documents_router
from app.api.endpoints.patient_education import router as patient_education_router
from app.api.endpoints.patient_education_news import router as patient_education_news_router
from app.api.endpoints.patient_emergency import router as patient_emergency_router
from app.api.endpoints.patient_exercises import router as patient_exercises_router
from app.api.endpoints.patient_family import router as patient_family_router
from app.api.endpoints.patient_goals import router as patient_goals_router
from app.api.endpoints.patient_home import router as patient_home_router
from app.api.endpoints.patient_labs import router as patient_labs_router
from app.api.endpoints.patient_medications import router as patient_medications_router
from app.api.endpoints.patient_my_disease import router as patient_my_disease_router
from app.api.endpoints.patient_notifications import router as patient_notifications_router
from app.api.endpoints.patient_plan_detail import router as patient_plan_detail_router
from app.api.endpoints.patient_progress import router as patient_progress_router
from app.api.endpoints.patient_results import router as patient_results_router
from app.api.endpoints.patient_progress_tracking import router as patient_progress_tracking_router
from app.api.endpoints.patient_settings import router as patient_settings_router
from app.api.endpoints.patient_symptoms import router as patient_symptoms_router
from app.api.endpoints.patient_upcoming import router as patient_upcoming_router
from app.api.endpoints.patient_vitals import router as patient_vitals_router
from app.api.endpoints.plan_approval import router as plan_approval_router
from app.api.endpoints.public_client_config import router as public_client_config_router
from app.api.endpoints.sync import router as sync_router
from app.api.endpoints.teleconsult import router as teleconsult_router


@dataclass(frozen=True)
class MobileRouterRegistration:
    """One reviewed router mounted by the mobile composition root."""

    name: str
    application: str
    route_group: str
    router: APIRouter
    prefix: str
    tags: tuple[str, ...]


def _without_operations(
    source: APIRouter,
    excluded: frozenset[tuple[str, str]],
) -> APIRouter:
    """Return a router containing every source operation except reviewed exclusions."""
    filtered = APIRouter()
    for route in source.routes:
        if isinstance(route, APIRoute):
            operations = {(method.upper(), route.path) for method in route.methods or ()}
            if operations & excluded:
                continue
        filtered.routes.append(route)
    return filtered


def _only_operations(
    source: APIRouter,
    included: frozenset[tuple[str, str]],
) -> APIRouter:
    """Return a router containing ONLY the listed operations.

    The include-list twin of ``_without_operations``, and the correct default
    for the six web routers mounted below, where the mobile-eligible routes are
    the MINORITY: 2 of 15 in ``teleconsult``, 1 of 14 in ``caregivers``.

    An exclude-list fails OPEN. Writing "everything except these nine doctor
    routes" means the day someone adds a tenth doctor route to ``teleconsult``,
    it appears on the mobile service because nobody remembered to exclude it.
    An include-list fails closed: a new route is invisible until it is named.

    Non-``APIRoute`` routes are DROPPED rather than passed through, which is the
    difference that matters for ``messages``: its ``@router.websocket("/ws")``
    is an ``APIWebSocketRoute``, so it never appears in ``app.openapi()`` and
    the contract lock cannot see it. ``_without_operations`` keeps such routes
    (its filter only inspects ``APIRoute``), so an exclude-list here would have
    mounted an unreviewed websocket that no test in this repo would catch.
    """
    filtered = APIRouter()
    for route in source.routes:
        if not isinstance(route, APIRoute):
            continue
        operations = {(method.upper(), route.path) for method in route.methods or ()}
        if operations & included:
            filtered.routes.append(route)
    return filtered


_mobile_auth_router = _without_operations(
    auth_router,
    frozenset({("POST", "/workspace-access")}),
)
_mobile_doctor_activity_router = _without_operations(
    doctor_activity_router,
    frozenset({("GET", "/activity-feed/export.csv")}),
)
# Doctor Audit, the two reads only. The CSV exports stay web-only: audit
# exports are never mobile-exposed by default (mobile API separation spec).
_mobile_doctor_audit_router = _only_operations(
    doctor_audit_router,
    frozenset({("GET", "/audit/activity"), ("GET", "/audit/finance")}),
)

# Daily check-in. Drops "/pending" and "/patient/{patient_id}", which are the
# clinician's review queue and read the whole caseload.
_mobile_checkin_router = _only_operations(
    checkin_router,
    frozenset(
        {
            ("GET", "/today"),
            ("GET", "/history"),
            ("POST", "/daily"),
            ("POST", "/something-wrong"),
        }
    ),
)

# Patient↔doctor messaging, PATIENT side. The "/my" family answers "my
# messages" from the patient's own relation row.
#
# The doctor side is mounted separately below rather than excluded. It was
# excluded here on the stated grounds that those operations "read or write a
# conversation the caller does not own" — which is not what the code does:
# `/conversations`, `/patient/{patient_id}` and `/send` each resolve the row
# through `active_assignment_filter(doctor_id=current_user.id, ...)` and 404
# without an active assignment. What stays off is `/ws` (a websocket this
# service does not run) and the edit/delete pair.
_mobile_messages_router = _only_operations(
    messages_router,
    frozenset(
        {
            ("GET", "/my"),
            ("GET", "/my/doctors"),
            ("GET", "/my/unread-count"),
            ("POST", "/my/send"),
            ("POST", "/my/send-file"),
            ("GET", "/files/{message_id}"),
        }
    ),
)

# Unified inbox. Role-aware by construction (see the module docstring: a patient
# sees their own alerts and notifications, a nurse never sees alerts), so it is
# mounted as a shared surface. "/resolve" stays off: it is a doctor-only
# clinical action already reachable at /api/doctor/notifications/{id}/resolve,
# and one capability should not have two paths on a client's first release.
_mobile_inbox_router = _only_operations(
    inbox_router,
    frozenset(
        {
            ("GET", "/inbox/"),
            ("GET", "/inbox/unread-count"),
            ("POST", "/inbox/mark-all-read"),
            ("POST", "/inbox/{item_type}/{item_id}/read"),
        }
    ),
)

# Nurse home visits, READ ONLY. `_visit_access_filter` scopes every row to the
# caller and defaults to `sa.false()`, so a patient sees their own visits. The
# write half (create/start/complete/vitals/location) is the visiting nurse's
# workflow and has no place in the patient or doctor app.
_mobile_nurse_visits_router = _only_operations(
    nurse_visits_router,
    frozenset({("GET", "/"), ("GET", "/{visit_id}")}),
)

# Teleconsultation, patient side: request a consult, see it, join it.
#
# `/book` is mounted (v1114) because without it the patient app could join a
# call it had no way to ask for — every session had to originate on the web.
# That also left `POST /doctor/sessions/{id}/decision`, mounted on the doctor
# surface below, with no mobile-side input to decide on. The two halves of the
# booking handshake now both exist here.
#
# It is the PATIENT's request, not calendar-building: the handler resolves the
# caller's own patient row, refuses a doctor who is not actively assigned
# (`active_assignment_filter`), caps pending requests per doctor, and rejects a
# slot that overlaps one the doctor already has. It creates a `pending` row —
# the doctor still decides.
#
# Cancelling and the "/doctor/..." scheduling surface remain excluded.
_mobile_teleconsult_router = _only_operations(
    teleconsult_router,
    frozenset(
        {
            ("GET", "/my/sessions"),
            ("POST", "/book"),
            ("POST", "/patient/sessions/{session_id}/join"),
        }
    ),
)

# ════════════════════════════════════════════════════════════════════════
# DOCTOR SURFACES (v1113)
#
# The doctor app could read its whole caseload on a phone and change almost
# nothing: of roughly twenty write actions its screens offer, three had an
# endpoint here. Every router below already existed, tested, on the web
# service — absent from the phone only because this manifest never named it.
# ════════════════════════════════════════════════════════════════════════

# Plan approval — the doctor's signature. `/pending` is deliberately absent:
# it is the same queue as `GET /api/doctor/approvals`, and one capability
# should not have two paths on a client's first release.
_mobile_plan_approval_router = _only_operations(
    plan_approval_router,
    frozenset(
        {
            ("GET", "/validate/{plan_id}"),
            ("GET", "/versions/{patient_id}"),
            ("POST", "/{plan_id}/approve"),
            ("POST", "/{plan_id}/reject"),
            ("POST", "/create-version/{plan_id}"),
            ("POST", "/activate/{plan_id}"),
        }
    ),
)

# Messaging, DOCTOR side. Each of these scopes to an active assignment; see
# the note on `_mobile_messages_router`. `PUT`/`DELETE /{message_id}` stay off
# — editing a sent clinical message is a web-console action, not a phone one.
_mobile_messages_doctor_router = _only_operations(
    messages_router,
    frozenset(
        {
            ("GET", "/conversations"),
            ("GET", "/patient/{patient_id}"),
            ("POST", "/send"),
            ("POST", "/send-file"),
        }
    ),
)

# Notification preferences. Self-service and role-neutral (`get_current_user`,
# scoped to the caller's own row), so both apps get the same three operations
# — including the v1113 `on_call` switch. The notification LIST is excluded:
# each app already has its own (`/api/doctor/notifications`,
# `/api/notifications` patient side, `/api/inbox`).
_mobile_notification_prefs_router = _only_operations(
    notifications_router,
    frozenset(
        {
            ("GET", "/preferences"),
            ("PUT", "/preferences"),
            ("POST", "/preferences"),
        }
    ),
)

# Patient 360. `/my` is excluded as the duplicate of `GET /api/doctor/patients`;
# what the doctor app actually lacked was the single-patient read behind a row
# in that list. Both are assignment-scoped.
_mobile_doctor_patient_router = _only_operations(
    doctor_patient_router,
    frozenset(
        {
            ("GET", "/patient/{patient_id}"),
            ("GET", "/patient/{patient_id}/chart"),
        }
    ),
)

# The doctor's own profile and clinic switch. `/public` and `/public/{slug}`
# are the unauthenticated directory and have no place on a clinical client.
_mobile_doctor_profiles_router = _only_operations(
    doctor_profiles_router,
    frozenset(
        {
            ("GET", "/me/profile"),
            ("PUT", "/me/profile"),
            ("PATCH", "/me/profile/visibility"),
            ("POST", "/me/clinics/{clinic_id}/switch"),
        }
    ),
)

# Teleconsultation, DOCTOR side: run today's consult and answer a booking.
# Creating and rescheduling sessions stays on the web — a phone is where a
# consult is HELD, not where a calendar is built.
_mobile_teleconsult_doctor_router = _only_operations(
    teleconsult_router,
    frozenset(
        {
            ("GET", "/doctor/sessions"),
            ("GET", "/doctor/availability"),
            ("POST", "/doctor/availability"),
            ("POST", "/doctor/sessions/{session_id}/decision"),
            ("POST", "/doctor/sessions/{session_id}/start"),
            ("POST", "/doctor/sessions/{session_id}/complete"),
        }
    ),
)

# AI audit trail — "what did the model do for my patient, and did anyone check
# it". Doctor-scoped in the handlers (v1113 closed the gap where the detail
# read and the review write were scoped by audit_id alone). `/export`,
# `/export.csv` and `/stats` are admin reporting and stay off.
_mobile_audit_router = _only_operations(
    audit_router,
    frozenset(
        {
            ("GET", "/logs"),
            ("GET", "/logs/{audit_id}"),
            ("POST", "/logs/{audit_id}/review"),
        }
    ),
)

# Certifications, READ ONLY. The expiry surface the doctor inbox already
# nags about, now openable. Add/edit/delete are document-upload workflows and
# `/{cert_id}/verify` is an admin action.
#
# `/common` is excluded although it is a read: it carries NO auth dependency
# (`test_mobile_public_contract_exactly_matches_route_auth_dependencies`
# caught it), and it is the option list for the ADD form, which is not on this
# client. An unauthenticated route on a clinical service needs a reason
# better than "it was in the same module".
_mobile_certifications_router = _only_operations(
    certifications_router,
    frozenset(
        {
            ("GET", "/my"),
            ("GET", "/my/summary"),
            ("GET", "/expiring"),
        }
    ),
)

# MDT case conferences: read the case, join, answer an invitation, record a
# stance. Creating, closing and re-planning a session stay on the web.
#
# `mdt_coordination` is chosen over `mdt` for a specific reason: every one of
# `mdt`'s 34 handlers takes `get_current_user` and leans on a router-level
# `require_roles(...)` applied in `main.py`. This manifest mounts routers
# without that dependency, so mounting `mdt` here would have published a
# doctor-only collaboration surface to any authenticated caller — patients
# included, who must never learn an MDT existed. Every handler below carries
# its own `require_verified_doctor()`.
_mobile_mdt_router = _only_operations(
    mdt_coordination_router,
    frozenset(
        {
            ("GET", "/dashboard"),
            ("GET", "/sessions/{session_id}"),
            ("GET", "/sessions/{session_id}/case-packet"),
            ("GET", "/sessions/{session_id}/decisions"),
            ("GET", "/sessions/{session_id}/recommendations"),
            ("POST", "/sessions/{session_id}/join"),
            ("POST", "/sessions/{session_id}/decisions/{decision_id}/stance"),
            ("POST", "/invitations/{invitation_id}/respond"),
        }
    ),
)


# One route out of fourteen. `/api/patient/family-access` is the richer view of
# the same `caregiver_links` rows (it carries the permission labels the toggles
# bind to); this is mounted because the mobile clients already call this path.
_mobile_caregivers_router = _only_operations(
    caregivers_router,
    frozenset({("GET", "/my/caregivers")}),
)


MOBILE_ROUTER_REGISTRATIONS: tuple[MobileRouterRegistration, ...] = (
    MobileRouterRegistration(
        "auth", "shared", "shared_auth", _mobile_auth_router, "/api/auth", ("Auth",)
    ),
    MobileRouterRegistration(
        "public_client_config",
        "shared",
        "shared_auth",
        public_client_config_router,
        "/api/public",
        ("Public Client Config",),
    ),
    MobileRouterRegistration(
        "patient_progress",
        "patient",
        "patient_write",
        patient_progress_router,
        "/api/patients",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_goals",
        "patient",
        "patient_write",
        patient_goals_router,
        "/api/patients",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_vitals",
        "patient",
        "patient_write",
        patient_vitals_router,
        "/api/patient-vitals",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_medications",
        "patient",
        "patient_write",
        patient_medications_router,
        "/api/patient-medications",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_allergies",
        "patient",
        "patient_write",
        patient_allergies_router,
        "/api/patient-allergies",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_labs",
        "patient",
        "patient_write",
        patient_labs_router,
        "/api/patient-labs",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "mobile_daily_plan",
        "patient",
        "patient_read",
        mobile_daily_plan_router,
        "/api/dashboard",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_dashboard",
        "patient",
        "patient_read",
        patient_dashboard_router,
        "/api/dashboard",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_home", "patient", "patient_read", patient_home_router, "/api", ("Patient App",)
    ),
    MobileRouterRegistration(
        "patient_plan_detail",
        "patient",
        "patient_read",
        patient_plan_detail_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_exercises",
        "patient",
        "patient_write",
        patient_exercises_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_progress_tracking",
        "patient",
        "patient_read",
        patient_progress_tracking_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_notifications",
        "patient",
        "patient_write",
        patient_notifications_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_symptoms",
        "patient",
        "patient_write",
        patient_symptoms_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_settings",
        "patient",
        "patient_write",
        patient_settings_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_family",
        "patient",
        "patient_write",
        patient_family_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_care_team",
        "patient",
        "patient_read",
        patient_care_team_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "about_safety",
        "patient",
        "patient_write",
        about_safety_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_education",
        "patient",
        "patient_write",
        patient_education_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_education_news",
        "patient",
        "patient_write",
        patient_education_news_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_my_disease",
        "patient",
        "patient_read",
        patient_my_disease_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_results",
        "patient",
        "patient_read",
        patient_results_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_documents",
        "patient",
        "patient_read",
        patient_documents_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_emergency",
        "patient",
        "patient_write",
        patient_emergency_router,
        "/api/patient",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "patient_upcoming",
        "patient",
        "patient_read",
        patient_upcoming_router,
        "/api",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "checkin",
        "patient",
        "patient_write",
        _mobile_checkin_router,
        "/api/checkin",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "messages",
        "patient",
        "patient_write",
        _mobile_messages_router,
        "/api/messages",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "teleconsult",
        "patient",
        "patient_write",
        _mobile_teleconsult_router,
        "/api/teleconsult",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "caregivers",
        "patient",
        "patient_read",
        _mobile_caregivers_router,
        "/api/caregivers",
        ("Patient App",),
    ),
    MobileRouterRegistration(
        "doctor_dashboard",
        "doctor",
        "doctor_read",
        doctor_dashboard_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_patients",
        "doctor",
        "doctor_read",
        doctor_patients_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_safety",
        "doctor",
        "doctor_read",
        doctor_safety_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_approvals",
        "doctor",
        "doctor_read",
        doctor_approvals_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_patient_journey",
        "doctor",
        "doctor_read",
        doctor_patient_journey_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_monitoring",
        "doctor",
        "doctor_read",
        doctor_monitoring_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_rewards",
        "doctor",
        "doctor_read",
        doctor_rewards_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_audit",
        "doctor",
        "doctor_read",
        _mobile_doctor_audit_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_activity",
        "doctor",
        "doctor_read",
        _mobile_doctor_activity_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_today",
        "doctor",
        "doctor_read",
        doctor_today_router,
        "/api/doctor",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_notifications",
        "doctor",
        "doctor_write",
        doctor_notifications_router,
        "/api",
        ("Doctor App",),
    ),
    # ── v1113: the doctor's write surface ────────────────────────────
    MobileRouterRegistration(
        "plan_approval",
        "doctor",
        "doctor_write",
        _mobile_plan_approval_router,
        "/api/plan-approval",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "messages_doctor",
        "doctor",
        "doctor_write",
        _mobile_messages_doctor_router,
        "/api/messages",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_patient",
        "doctor",
        "doctor_read",
        _mobile_doctor_patient_router,
        "/api/doctor-patient",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_education",
        "doctor",
        "doctor_write",
        doctor_education_router,
        "/api",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "doctor_profiles",
        "doctor",
        "doctor_write",
        _mobile_doctor_profiles_router,
        "/api/doctors",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "teleconsult_doctor",
        "doctor",
        "doctor_write",
        _mobile_teleconsult_doctor_router,
        "/api/teleconsult",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "audit",
        "doctor",
        "doctor_write",
        _mobile_audit_router,
        "/api/audit",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "certifications",
        "doctor",
        "doctor_read",
        _mobile_certifications_router,
        "/api/certifications",
        ("Doctor App",),
    ),
    MobileRouterRegistration(
        "mdt",
        "doctor",
        "doctor_write",
        _mobile_mdt_router,
        "/api/mdt",
        ("Doctor App",),
    ),
    # The caregiver app is the third mobile client. Its users could already
    # authenticate against this service (auth is mounted, and `session_context`
    # resolves a caregiver's clinic through their link) and then find every
    # endpoint they needed missing.
    MobileRouterRegistration(
        "caregiver_scope",
        "caregiver",
        "caregiver_read",
        caregiver_scope_router,
        "/api",
        ("Caregiver App",),
    ),
    MobileRouterRegistration(
        "caregiver_notifications",
        "caregiver",
        "caregiver_write",
        caregiver_notifications_router,
        "/api",
        ("Caregiver App",),
    ),
    # Two role-aware surfaces that belong to no single app: the same operation
    # answers a patient and a doctor with different rows, so filing either under
    # "patient" or "doctor" would misdescribe who it serves.
    MobileRouterRegistration(
        "inbox",
        "shared",
        "shared_write",
        _mobile_inbox_router,
        "/api",
        ("Inbox",),
    ),
    MobileRouterRegistration(
        "nurse_visits",
        "shared",
        "shared_read",
        _mobile_nurse_visits_router,
        "/api/nurse-visits",
        ("Nurse Visits",),
    ),
    MobileRouterRegistration(
        "notification_preferences",
        "shared",
        "shared_write",
        _mobile_notification_prefs_router,
        "/api/notifications",
        ("Notifications",),
    ),
    MobileRouterRegistration(
        "sync", "shared", "device_sync", sync_router, "/api/sync", ("Offline Sync",)
    ),
    MobileRouterRegistration(
        "mobile_devices",
        "shared",
        "device_sync",
        mobile_devices_router,
        "/api",
        ("Patient App",),
    ),
)


def register_mobile_routes(app: FastAPI) -> None:
    """Mount the reviewed mobile routers in deterministic order."""
    for registration in MOBILE_ROUTER_REGISTRATIONS:
        app.include_router(
            registration.router,
            prefix=registration.prefix,
            tags=list(registration.tags),
        )
