"""
Doctor Activity Feed
====================
Unified activity feed combining multiple sources for a single doctor.

Sources (per doctor, scoped to attached patients via DoctorPatient.status='active'
in current clinic):

  * AI audit (AIAuditLog where doctor_id == me OR patient_id IN my_patients)
  * Patient alerts (DailyLog where alert_triggered=true)
  * Missed medications (MedicationIntakeLog where status IN ('missed','skipped'))
  * Teleconsult sessions (TeleconsultSession where doctor_id == me)
  * MDT meetings (MdtMeeting via MdtMember.user_id == me)

Each source returns structured data — frontend renders localized prose.
No PHI in logs; patient_name is joined at query time for authorized display only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Set

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.models.ai_audit_log import AIAuditLog
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.mdt import MdtMeeting, MdtMember, MdtTeam
from app.models.patient import Patient
from app.models.patient_medication import PatientMedication
from app.models.teleconsultation import TeleconsultSession
from app.models.user import User


ActivityKind = Literal[
    "ai_audit",
    "patient_alert",
    "missed_medication",
    "teleconsult",
    "mdt_meeting",
]

Severity = Literal["info", "warn", "crit"]


class ActivityFeedItem(BaseModel):
    """Structured activity row. UI text built client-side via i18n."""

    id: str
    kind: ActivityKind
    sub_kind: Optional[str] = None
    timestamp: datetime
    patient_id: Optional[int] = None
    patient_name: Optional[str] = None
    severity: Severity = "info"
    reference_id: Optional[int] = None
    data: Dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(from_attributes=False)


class ActivityFeedResponse(BaseModel):
    items: List[ActivityFeedItem]
    total: int
    page: int
    limit: int
    total_pages: int
    total_by_kind: Dict[str, int] = Field(default_factory=dict)


def patient_name_map(db: Session, patient_ids: Set[int]) -> Dict[int, str]:
    """Display names for patients, for authorized screens only; never logged."""
    if not patient_ids:
        return {}
    rows = (
        db.query(Patient.id, User)
        .join(User, User.id == Patient.user_id)
        .filter(Patient.id.in_(patient_ids))
        .all()
    )
    return {pid: (user.full_name or "").strip() for pid, user in rows}


class DoctorActivityFeedService:
    """Builds the unified activity feed for a single doctor in a single clinic."""

    PER_SOURCE_CAP = 500

    def __init__(self, db: Session, doctor_id: int, clinic_id: int):
        self.db = db
        self.doctor_id = doctor_id
        self.clinic_id = clinic_id

    # ─── patient scoping ─────────────────────────────────────────────────

    def _my_patient_ids(self) -> Set[int]:
        rows = (
            self.db.query(DoctorPatient.patient_id)
            .filter(
                active_assignment_filter(doctor_id=self.doctor_id, clinic_id=self.clinic_id),
            )
            .all()
        )
        return {r[0] for r in rows}

    def _patient_name_map(self, patient_ids: Set[int]) -> Dict[int, str]:
        return patient_name_map(self.db, patient_ids)

    # ─── collectors ──────────────────────────────────────────────────────

    def _collect_ai_audit(
        self,
        patient_ids: Set[int],
        date_from: Optional[datetime],
        date_to: Optional[datetime],
    ) -> List[ActivityFeedItem]:
        q = self.db.query(AIAuditLog).filter(
            (AIAuditLog.doctor_id == self.doctor_id)
            | (AIAuditLog.patient_id.in_(patient_ids) if patient_ids else False)
        )
        if date_from is not None:
            q = q.filter(AIAuditLog.timestamp >= date_from)
        if date_to is not None:
            q = q.filter(AIAuditLog.timestamp <= date_to)
        rows = q.order_by(AIAuditLog.timestamp.desc()).limit(self.PER_SOURCE_CAP).all()

        out: List[ActivityFeedItem] = []
        for r in rows:
            severity: Severity = (
                "warn" if (r.requires_review == "true" or r.status != "completed") else "info"
            )
            out.append(
                ActivityFeedItem(
                    id=f"ai:{r.audit_id}",
                    kind="ai_audit",
                    sub_kind=r.action_type,
                    timestamp=r.timestamp,
                    patient_id=r.patient_id,
                    severity=severity,
                    reference_id=r.id,
                    data={
                        "model_name": r.model_name,
                        "action_type": r.action_type,
                        "status": r.status,
                    },
                )
            )
        return out

    def _collect_patient_alerts(
        self,
        patient_ids: Set[int],
        date_from: Optional[datetime],
        date_to: Optional[datetime],
    ) -> List[ActivityFeedItem]:
        if not patient_ids:
            return []
        q = self.db.query(DailyLog).filter(
            DailyLog.patient_id.in_(patient_ids),
            (DailyLog.alert_triggered.is_(True)) | (DailyLog.something_wrong.is_(True)),
        )
        if date_from is not None:
            q = q.filter(DailyLog.created_at >= date_from)
        if date_to is not None:
            q = q.filter(DailyLog.created_at <= date_to)
        rows = q.order_by(DailyLog.created_at.desc()).limit(self.PER_SOURCE_CAP).all()

        out: List[ActivityFeedItem] = []
        for r in rows:
            if r.alert_triggered:
                sub_kind = r.alert_type or "alert"
                severity: Severity = "crit" if sub_kind in ("emergency", "severe_pain") else "warn"
                data = {
                    "pain_score": r.pain_score,
                    "pain_baseline": r.pain_baseline,
                    "alert_type": r.alert_type,
                    "flare_type": r.flare_type,
                }
            else:
                sub_kind = "something_wrong"
                severity = "warn"
                data = {
                    "description": (r.something_wrong_description or "")[:200],
                }
            out.append(
                ActivityFeedItem(
                    id=f"pain:{r.id}",
                    kind="patient_alert",
                    sub_kind=sub_kind,
                    timestamp=r.created_at
                    or datetime.combine(r.log_date, datetime.min.time()).replace(
                        tzinfo=timezone.utc
                    ),
                    patient_id=r.patient_id,
                    severity=severity,
                    reference_id=r.id,
                    data=data,
                )
            )
        return out

    def _collect_missed_meds(
        self,
        patient_ids: Set[int],
        date_from: Optional[datetime],
        date_to: Optional[datetime],
    ) -> List[ActivityFeedItem]:
        if not patient_ids:
            return []
        q = (
            self.db.query(MedicationIntakeLog, PatientMedication)
            .outerjoin(
                PatientMedication,
                PatientMedication.id == MedicationIntakeLog.medication_id,
            )
            .filter(
                MedicationIntakeLog.patient_id.in_(patient_ids),
                MedicationIntakeLog.status.in_(("missed", "skipped")),
            )
        )
        if date_from is not None:
            q = q.filter(MedicationIntakeLog.created_at >= date_from)
        if date_to is not None:
            q = q.filter(MedicationIntakeLog.created_at <= date_to)
        rows = q.order_by(MedicationIntakeLog.created_at.desc()).limit(self.PER_SOURCE_CAP).all()

        out: List[ActivityFeedItem] = []
        for intake, med in rows:
            med_name = ""
            dose = ""
            if med is not None:
                med_name = med.drug_name or med.medication_name or ""
                dose = med.dose or ""
            out.append(
                ActivityFeedItem(
                    id=f"med:{intake.id}",
                    kind="missed_medication",
                    sub_kind=intake.slot,
                    timestamp=intake.created_at,
                    patient_id=intake.patient_id,
                    severity="warn",
                    reference_id=intake.id,
                    data={
                        "medication": med_name,
                        "dose": dose,
                        "slot": intake.slot,
                        "intake_date": intake.intake_date.isoformat()
                        if intake.intake_date
                        else None,
                        "status": intake.status,
                    },
                )
            )
        return out

    def _collect_teleconsults(
        self,
        date_from: Optional[datetime],
        date_to: Optional[datetime],
    ) -> List[ActivityFeedItem]:
        q = self.db.query(TeleconsultSession).filter(
            TeleconsultSession.doctor_id == self.doctor_id,
            TeleconsultSession.clinic_id == self.clinic_id,
        )
        if date_from is not None:
            q = q.filter(TeleconsultSession.scheduled_at >= date_from)
        if date_to is not None:
            q = q.filter(TeleconsultSession.scheduled_at <= date_to)
        rows = q.order_by(TeleconsultSession.scheduled_at.desc()).limit(self.PER_SOURCE_CAP).all()

        out: List[ActivityFeedItem] = []
        for r in rows:
            sub_kind = r.status or "scheduled"
            severity: Severity = "info"
            if sub_kind == "cancelled":
                severity = "warn"
            out.append(
                ActivityFeedItem(
                    id=f"tele:{r.id}",
                    kind="teleconsult",
                    sub_kind=sub_kind,
                    timestamp=r.scheduled_at or r.created_at,
                    patient_id=r.patient_id,
                    severity=severity,
                    reference_id=r.id,
                    data={
                        "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                        "duration_minutes": r.duration_minutes,
                        "actual_duration_minutes": r.actual_duration_minutes,
                        "status": r.status,
                    },
                )
            )
        return out

    def _collect_mdt(
        self,
        date_from: Optional[datetime],
        date_to: Optional[datetime],
    ) -> List[ActivityFeedItem]:
        team_ids = [
            tid
            for (tid,) in self.db.query(MdtMember.team_id)
            .filter(MdtMember.user_id == self.doctor_id, MdtMember.is_active.is_(True))
            .all()
        ]
        if not team_ids:
            return []
        q = (
            self.db.query(MdtMeeting, MdtTeam)
            .outerjoin(MdtTeam, MdtTeam.id == MdtMeeting.team_id)
            .filter(MdtMeeting.team_id.in_(team_ids))
        )
        if date_from is not None:
            q = q.filter(MdtMeeting.meeting_date >= date_from)
        if date_to is not None:
            q = q.filter(MdtMeeting.meeting_date <= date_to)
        rows = q.order_by(MdtMeeting.meeting_date.desc()).limit(self.PER_SOURCE_CAP).all()

        out: List[ActivityFeedItem] = []
        for meeting, team in rows:
            team_name = team.team_name if team else None
            attendees_count: Optional[int] = None
            if isinstance(meeting.attendees, list):
                attendees_count = len(meeting.attendees)
            out.append(
                ActivityFeedItem(
                    id=f"mdt:{meeting.id}",
                    kind="mdt_meeting",
                    sub_kind=meeting.status or "scheduled",
                    timestamp=meeting.meeting_date or meeting.created_at,
                    patient_id=None,
                    severity="info",
                    reference_id=meeting.id,
                    data={
                        "team_name": team_name,
                        "meeting_type": meeting.meeting_type,
                        "status": meeting.status,
                        "duration_minutes": meeting.duration_minutes,
                        "attendees_count": attendees_count,
                    },
                )
            )
        return out

    # ─── public API ──────────────────────────────────────────────────────

    def get_feed(
        self,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        kinds: Optional[List[ActivityKind]] = None,
        page: int = 1,
        limit: int = 50,
    ) -> ActivityFeedResponse:
        patient_ids = self._my_patient_ids()

        # Always collect every kind in the date window so per-kind counts are
        # accurate regardless of the active kind filter. Filtering happens
        # after counting.
        all_items: List[ActivityFeedItem] = []
        all_items.extend(self._collect_ai_audit(patient_ids, date_from, date_to))
        all_items.extend(self._collect_patient_alerts(patient_ids, date_from, date_to))
        all_items.extend(self._collect_missed_meds(patient_ids, date_from, date_to))
        all_items.extend(self._collect_teleconsults(date_from, date_to))
        all_items.extend(self._collect_mdt(date_from, date_to))

        total_by_kind: Dict[str, int] = {
            "ai_audit": 0,
            "patient_alert": 0,
            "missed_medication": 0,
            "teleconsult": 0,
            "mdt_meeting": 0,
        }
        for it in all_items:
            total_by_kind[it.kind] = total_by_kind.get(it.kind, 0) + 1

        allowed = set(kinds) if kinds else None
        items = [it for it in all_items if allowed is None or it.kind in allowed]

        items.sort(
            key=lambda it: it.timestamp or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )

        names = self._patient_name_map({it.patient_id for it in items if it.patient_id is not None})
        for it in items:
            if it.patient_id and it.patient_id in names:
                it.patient_name = names[it.patient_id]

        total = len(items)
        safe_page = max(1, page)
        safe_limit = max(1, min(limit, 200))
        offset = (safe_page - 1) * safe_limit
        page_items = items[offset : offset + safe_limit]
        total_pages = ((total - 1) // safe_limit + 1) if total > 0 else 0

        return ActivityFeedResponse(
            items=page_items,
            total=total,
            page=safe_page,
            limit=safe_limit,
            total_pages=total_pages,
            total_by_kind=total_by_kind,
        )

    def export_csv_rows(
        self,
        date_from: Optional[datetime],
        date_to: Optional[datetime],
        kinds: Optional[List[ActivityKind]],
    ) -> List[List[Any]]:
        feed = self.get_feed(
            date_from=date_from, date_to=date_to, kinds=kinds, page=1, limit=10_000
        )
        rows: List[List[Any]] = []
        for it in feed.items:
            rows.append(
                [
                    it.timestamp.isoformat() if it.timestamp else "",
                    it.kind,
                    it.sub_kind or "",
                    it.severity,
                    it.patient_id if it.patient_id is not None else "",
                    it.patient_name or "",
                    it.reference_id if it.reference_id is not None else "",
                    str(it.data),
                ]
            )
        return rows
