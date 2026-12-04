"""DoctorAction Model - Auditable doctor decisions on patient plans."""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, JSON, Boolean
from sqlalchemy.orm import relationship
import enum
from app.db.database import Base


class ActionType(str, enum.Enum):
    CONTINUE = "continue"
    MODIFY = "modify"
    PAUSE = "pause"
    RESUME = "resume"
    ESCALATE = "escalate"
    DISCHARGE = "discharge"


class DoctorAction(Base):
    __tablename__ = "doctor_actions"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id"), nullable=True, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    action_type = Column(String(50), nullable=False)
    rationale = Column(Text, nullable=False)
    previous_state = Column(JSON, nullable=True)
    new_state = Column(JSON, nullable=True)
    changes_summary = Column(Text, nullable=True)
    expected_resume_date = Column(DateTime, nullable=True)
    pause_reason = Column(String(100), nullable=True)
    escalation_to = Column(String(100), nullable=True)
    escalation_urgency = Column(String(20), nullable=True)
    patient_notified = Column(Boolean, default=False)
    notification_sent_at = Column(DateTime, nullable=True)
    outcome = Column(Text, nullable=True)
    outcome_recorded_at = Column(DateTime, nullable=True)
    triggered_by = Column(String(50), nullable=True)
    trigger_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    patient = relationship("Patient", back_populates="doctor_actions")
    plan = relationship("RehabPlan")
    doctor = relationship("User", foreign_keys=[doctor_id])

    @classmethod
    def create_continue_action(
        cls, patient_id, plan_id, doctor_id, rationale, triggered_by="scheduled_review"
    ):
        return cls(
            patient_id=patient_id,
            plan_id=plan_id,
            doctor_id=doctor_id,
            action_type=ActionType.CONTINUE,
            rationale=rationale,
            triggered_by=triggered_by,
        )

    @classmethod
    def create_modify_action(
        cls,
        patient_id,
        plan_id,
        doctor_id,
        rationale,
        previous_state,
        new_state,
        changes_summary,
        triggered_by="alert",
    ):
        return cls(
            patient_id=patient_id,
            plan_id=plan_id,
            doctor_id=doctor_id,
            action_type=ActionType.MODIFY,
            rationale=rationale,
            previous_state=previous_state,
            new_state=new_state,
            changes_summary=changes_summary,
            triggered_by=triggered_by,
        )

    @classmethod
    def create_pause_action(
        cls, patient_id, plan_id, doctor_id, rationale, pause_reason, expected_resume_date=None
    ):
        return cls(
            patient_id=patient_id,
            plan_id=plan_id,
            doctor_id=doctor_id,
            action_type=ActionType.PAUSE,
            rationale=rationale,
            pause_reason=pause_reason,
            expected_resume_date=expected_resume_date,
        )

    def record_outcome(self, outcome):
        self.outcome = outcome
        self.outcome_recorded_at = datetime.now(timezone.utc)

    def notify_patient(self):
        self.patient_notified = True
        self.notification_sent_at = datetime.now(timezone.utc)


DEFAULT_ACTION_TEMPLATES = {
    "continue_good_progress": {
        "action_type": "continue",
        "rationale_template": "Patient showing good progress.",
    },
    "modify_reduce_intensity": {
        "action_type": "modify",
        "rationale_template": "Reducing intensity due to pain.",
    },
    "pause_illness": {"action_type": "pause", "rationale_template": "Pausing due to illness."},
}
