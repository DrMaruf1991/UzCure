"""About & safety screen — one read endpoint, one write endpoint.

WHY THIS EXISTS
---------------
The mobile "About & safety" screen shipped against hard-coded strings, so every
claim it makes to the patient was unverified copy: it said a care team and the
caregivers *you* authorize can see your data, and offered a "report a problem"
button that went nowhere.

Those claims are backed by real tables or by structure, so this endpoint
answers them instead of asserting them:

  * care team      -> DoctorPatient (active assignments)
  * caregivers     -> CaregiverLink, including the per-permission booleans, so a
                      patient sees exactly WHICH parts of their record each
                      caregiver can read rather than a blanket "a caregiver".
  * computer help  -> structural: a generated plan reaches the patient only after
                      the doctor reviews and confirms it. There is no patient
                      consent-for-AI record (owner decision 2026-10-09: the feature
                      and its table are removed), so the screen reports none.

WHAT IS DELIBERATELY NOT ANSWERED FROM DATA
-------------------------------------------
The screen's "Access is recorded" line is copy, not a count. The generic
hash-chained `AuditLog` table has NO writers anywhere in `app/`, and
`AuditLogger.get_patient_audit_trail` reads JSONL files off local disk — which
on App Service is an ephemeral container filesystem, wiped on every restart and
not shared with the mobile service. A number sourced from either would be a
fabricated reassurance about the patient's own record, so no number is shown.
Surface one only once real access rows exist.

WHY THE COPY IS SERVED FROM HERE AND NOT SHIPPED IN THE APP
-----------------------------------------------------------
Same argument `public_client_config.py` already makes for the PWA kill switch: a
control you can only change by shipping a client is not a control. This is
safety and regulatory text on a product that keeps a SaMD audit trail — a wrong
emergency instruction has to be correctable today, not at the next store review.
The client should still ship a hard-coded fallback and use it whenever this call
fails; `copy_version` lets it tell one revision from another.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient
from app.core.config import settings
from app.core.encryption import safe_text
from app.core.rate_limit import limiter
from app.db.database import get_db
from app.models.adverse_event import AdverseEvent
from app.models.caregiver import CAREGIVER_PERMISSIONS, CaregiverLink
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.support import SupportConversation, SupportMessage
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient", tags=["Patient App"])

# Bumped whenever any string in _COPY changes, so a client can tell a revision
# from its own bundled fallback without diffing the text.
# 1.1 (2026-10-08, owner decision "Remove all"): `emergency_body` removed -- it
# carried a hardcoded symptom list and an emergency-call instruction, clinical
# safety content UzCure does not hardcode. `emergency_title` (a factual
# disclaimer) stays. The 103/112 numbers list is no longer served either.
COPY_VERSION = "1.1"

_SUPPORTED_LANGS = ("uz", "ru", "en")

# No emergency numbers are served (owner decision 2026-10-08, "Remove all"): the
# national 103/112 list was an emergency-call instruction as data. The field stays
# in the response, empty, so a client's schema does not change.

_COPY: Dict[str, Dict[str, str]] = {
    "who_can_see_my_data": {
        "en": (
            "You, your assigned care team and caregivers you explicitly "
            "authorize. Access is recorded."
        ),
        "ru": (
            "Вы, ваша лечащая команда и помощники, которым вы явно предоставили "
            "доступ. Каждый доступ фиксируется."
        ),
        "uz": (
            "Siz, sizga biriktirilgan shifokorlar jamoasi va siz ruxsat bergan "
            "g'amxo'rlar. Har bir kirish qayd etiladi."
        ),
    },
    "computer_assistance": {
        "en": (
            "It helps clinicians organize drafts and evidence. It cannot approve "
            "a plan or silently change your care."
        ),
        "ru": (
            "Он помогает врачам систематизировать черновики и доказательную базу. "
            "Он не может утвердить план или незаметно изменить ваше лечение."
        ),
        "uz": (
            "U shifokorlarga qoralama va dalillarni tartibga solishda yordam "
            "beradi. U rejani tasdiqlay olmaydi va davolashingizni sizdan "
            "yashirib o'zgartira olmaydi."
        ),
    },
    "report_a_problem": {
        "en": ("Safety concerns go to clinical review; technical problems go to support."),
        "ru": (
            "Вопросы безопасности направляются на клинический разбор; технические "
            "проблемы — в службу поддержки."
        ),
        "uz": (
            "Xavfsizlikka oid murojaatlar klinik ko'rikka yuboriladi; texnik "
            "muammolar qo'llab-quvvatlash xizmatiga boradi."
        ),
    },
    "emergency_title": {
        "en": "UzCure is not an emergency service",
        "ru": "UzCure не является службой экстренной помощи",
        "uz": "UzCure shoshilinch yordam xizmati emas",
    },
}


# ─── Schemas ────────────────────────────────────────────────────────────


class AppInfo(BaseModel):
    min_supported_version: Optional[str] = None
    update_required: bool = False


class CareTeamMember(BaseModel):
    name: str
    role: str


class CaregiverAccess(BaseModel):
    name: str
    relation: Optional[str] = None
    permissions: List[str]
    authorized_at: Optional[datetime] = None


class DataAccess(BaseModel):
    care_team: List[CareTeamMember]
    caregivers: List[CaregiverAccess]


class AiAssistance(BaseModel):
    # Structural, not a preference: a generated plan reaches a patient only
    # through the doctor's review and confirmation, which is what the screen's
    # "it cannot approve a plan" claim rests on. Nothing here is a patient
    # setting: there is no consent flag to report.
    requires_doctor_approval: bool = True


class EmergencyInfo(BaseModel):
    numbers: List[Dict[str, str]]


class AboutSafetyResponse(BaseModel):
    app: AppInfo
    data_access: DataAccess
    ai: AiAssistance
    emergency: EmergencyInfo
    # `copy` is the field the client reads, but it shadows BaseModel.copy, so the
    # attribute is named apart and aliased back on the way out. FastAPI
    # serialises response models by alias, so the JSON key is still "copy".
    copy_text: Dict[str, str] = Field(serialization_alias="copy")
    copy_version: str


class SafetyReportIn(BaseModel):
    kind: Literal["safety", "technical"]
    message: str = Field(min_length=1, max_length=2000)
    context: Optional[Dict[str, Any]] = None


class SafetyReportOut(BaseModel):
    report_id: str
    kind: str
    status: str
    routed_to: str


# ─── Helpers ────────────────────────────────────────────────────────────


def _pick_lang(lang: Optional[str]) -> str:
    code = (lang or "").strip().lower()[:2]
    return code if code in _SUPPORTED_LANGS else "uz"


def _version_tuple(raw: Optional[str]) -> tuple:
    """Leading integer groups of a version string, e.g. "2026.08.1" -> (2026, 8, 1).

    Anything unparseable yields (), which compares less than every real version
    and is therefore never used to force an update — see `_update_required`.
    """
    return tuple(int(p) for p in re.findall(r"\d+", raw or "")[:4])


def _update_required(client_version: Optional[str], minimum: Optional[str]) -> bool:
    """Whether the client must upgrade before it can be trusted.

    Fails OPEN on every uncertainty — no minimum configured, no version sent, or
    either one unparseable. Locking a patient out of a rehabilitation app over a
    version string this code could not read is a worse failure than briefly
    serving a client that should have upgraded.
    """
    floor = _version_tuple(minimum)
    current = _version_tuple(client_version)
    if not floor or not current:
        return False
    return current < floor


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _care_team(db: Session, patient_id: int, clinic_id: int) -> List[CareTeamMember]:
    rows = (
        db.query(DoctorPatient, User)
        .outerjoin(User, User.id == DoctorPatient.doctor_id)
        .filter(
            DoctorPatient.patient_id == patient_id,
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.status == "active",
        )
        .all()
    )
    members: List[CareTeamMember] = []
    for assignment, user in rows:
        members.append(
            CareTeamMember(
                name=safe_text(user, "full_name", "Shifokor"),
                role=getattr(assignment, "role", None) or "specialist",
            )
        )
    return members


def _caregivers(db: Session, patient_id: int) -> List[CaregiverAccess]:
    links = (
        db.query(CaregiverLink)
        .filter(
            CaregiverLink.patient_id == patient_id,
            CaregiverLink.is_active.is_(True),
            # An invite that was sent but never accepted grants nothing yet.
            # Listing it would tell the patient someone can see their record
            # when nobody can.
            CaregiverLink.accepted_at.isnot(None),
        )
        .all()
    )
    out: List[CaregiverAccess] = []
    for link in links:
        granted = [label for column, label in CAREGIVER_PERMISSIONS if getattr(link, column, False)]
        out.append(
            CaregiverAccess(
                name=safe_text(link, "caregiver_name", "G'amxo'r"),
                relation=getattr(link, "relation_type", None),
                permissions=granted,
                authorized_at=getattr(link, "accepted_at", None),
            )
        )
    return out


# ─── Endpoints ──────────────────────────────────────────────────────────


@router.get("/about-safety", response_model=AboutSafetyResponse)
def get_about_safety(
    lang: Optional[str] = Query(None, description="uz | ru | en; defaults to uz"),
    client_version: Optional[str] = Query(
        None, description="The app's own version, e.g. 2026.08.1"
    ),
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everything the About & safety screen renders, in one call.

    Mirrors the house pattern used by the notifications and daily-plan screens:
    one request per screen rather than a fan-out the client has to orchestrate.
    """
    user_id = get_user_id_as_int(current_user)
    patient = _resolve_patient(db, user_id, clinic_id)
    code = _pick_lang(lang)
    minimum = (settings.MOBILE_MIN_APP_VERSION or "").strip() or None

    return AboutSafetyResponse(
        app=AppInfo(
            min_supported_version=minimum,
            update_required=_update_required(client_version, minimum),
        ),
        data_access=DataAccess(
            care_team=_care_team(db, patient.id, clinic_id),
            caregivers=_caregivers(db, patient.id),
        ),
        ai=AiAssistance(),
        emergency=EmergencyInfo(numbers=[]),
        copy_text={key: block.get(code, block["en"]) for key, block in _COPY.items()},
        copy_version=COPY_VERSION,
    )


@router.post("/safety-reports", response_model=SafetyReportOut, status_code=201)
@limiter.limit("5/minute")
def create_safety_report(
    request: Request,
    payload: SafetyReportIn,
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Route one reported problem to the destination the screen promises.

    `safety` -> AdverseEvent, the same pharmacovigilance table a severe symptom
    already writes to (see patient_symptoms.log_symptom), so a patient-reported
    concern lands in the existing clinical review queue with `status=reported`
    rather than in a parallel store nobody triages.

    `technical` -> a SupportConversation carrying the report as its first
    message.

    No notification is fired here. `notification_router` exists and firing would
    be one line, but patient_symptoms carries the scar from doing exactly that:
    every logged symptom paged a clinician until the rule was narrowed to real
    deterioration. Which tier a free-text report deserves is a clinician's call,
    not a default — the row persists and is reviewable either way.
    """
    user_id = get_user_id_as_int(current_user)
    patient = _resolve_patient(db, user_id, clinic_id)
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="message must not be empty")

    context = payload.context or {}
    screen = str(context.get("screen") or "about_safety")[:60]
    app_version = str(context.get("app_version") or "unknown")[:40]

    if payload.kind == "safety":
        event_code = f"AE-{datetime.now(timezone.utc).year}-{secrets.token_hex(4).upper()}"
        event = AdverseEvent(
            clinic_id=clinic_id,
            patient_id=patient.id,
            event_code=event_code,
            event_type="patient_safety_report",
            # NOT "moderate". Nobody has triaged this yet, and defaulting to a
            # real severity band would either inflate the queue or bury a
            # serious report among mild ones. "unknown" reads as untriaged,
            # which is what it is.
            severity="unknown",
            description=f"[{screen} / app {app_version}] {message}",
            reported_by_role="patient",
            status="reported",
        )
        db.add(event)
        db.commit()
        logger.info(
            "safety_report_created code=%s patient=%s clinic=%s",
            event_code,
            patient.id,
            clinic_id,
        )
        return SafetyReportOut(
            report_id=event_code,
            kind="safety",
            status="received",
            routed_to="clinical_review",
        )

    conversation = SupportConversation(user_id=user_id, clinic_id=clinic_id, status="active")
    db.add(conversation)
    db.flush()  # need the id before the message row
    db.add(
        SupportMessage(
            conversation_id=conversation.id,
            # CHECK constraint allows only 'user' | 'ai'; the patient IS the user.
            sender_role="user",
            content=f"[{screen} / app {app_version}] {message}",
        )
    )
    db.commit()
    logger.info(
        "technical_report_created conversation=%s user=%s clinic=%s",
        conversation.id,
        user_id,
        clinic_id,
    )
    return SafetyReportOut(
        report_id=str(conversation.id),
        kind="technical",
        status="received",
        routed_to="support",
    )
