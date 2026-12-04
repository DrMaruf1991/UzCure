"""DailyLog Model - Patient daily check-in with Flare Classification v3.0"""

from app.core.clinic_time import clinic_today
from datetime import datetime, timezone
from sqlalchemy import (
    Numeric,
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Text,
    Boolean,
    Date,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
import enum
from app.db.database import Base
from app.core.encryption import EncryptedText


class FatigueLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class FlareType(str, enum.Enum):
    BENIGN = "benign"  # Expected, transient symptom increase
    WARNING = "warning"  # Significant increase requiring modification
    ADVERSE = "adverse"  # Concerning pattern requiring clinical review


class DailyLog(Base):
    __tablename__ = "daily_logs"
    # One daily log per patient per day. Without this, the get-or-create-for-today
    # upsert used by every check-in path races under concurrent requests and
    # inserts a duplicate day-row, corrupting pain trends / streaks / history.
    __table_args__ = (
        Index("ix_daily_logs_patient_log_date", "patient_id", "log_date"),
        UniqueConstraint("patient_id", "log_date", name="uq_daily_logs_patient_log_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    # RC-033: always the owning patient's clinic. v1217 makes it NOT NULL with no
    # default, and on PostgreSQL a trigger sets it from patients on every write;
    # the before_insert hook below stamps it for every ORM insert.
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)  # v1217 NOT NULL; stamped from the patient below
    log_date = Column(Date, nullable=False, default=clinic_today, index=True)

    # Pain tracking
    pain_score = Column(Integer, nullable=True)
    pain_location = Column(String(100), nullable=True)
    pain_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest
    pain_baseline = Column(Integer, nullable=True)  # Baseline for comparison

    # Other symptoms
    fatigue_level = Column(String(20), nullable=True)
    has_swelling = Column(Boolean, nullable=True)
    swelling_location = Column(String(100), nullable=True)
    felt_safe = Column(Boolean, nullable=True)
    something_wrong = Column(Boolean, default=False)
    something_wrong_description = Column(Text, nullable=True)

    # Task completion
    tasks_assigned = Column(Integer, default=0)
    tasks_completed = Column(Integer, default=0)

    # Additional tracking
    mood_score = Column(Integer, nullable=True)
    notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest

    # Timestamps
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Flare Classification (v3.0)
    flare_type = Column(String(20), nullable=True)
    flare_reason = Column(String(200), nullable=True)

    # Alert tracking
    alert_triggered = Column(Boolean, default=False)
    alert_type = Column(String(50), nullable=True)
    alert_acknowledged_at = Column(DateTime, nullable=True)
    alert_acknowledged_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    # Auto-regression tracking
    auto_regression_triggered = Column(Boolean, default=False)
    auto_regression_at = Column(DateTime, nullable=True)

    # Relationships
    patient = relationship("Patient", back_populates="daily_logs")
    acknowledged_by_user = relationship("User", foreign_keys=[alert_acknowledged_by])

    @property
    def completion_rate(self):
        return (self.tasks_completed / self.tasks_assigned * 100) if self.tasks_assigned else 0.0

    def classify_flare(self, baseline_pain: int | None = None) -> tuple:
        """Do not infer a clinical flare without an approved patient-specific policy."""
        return None, None

    def triggers_alert(self) -> tuple:
        """Legacy method for backward compatibility"""
        if self.something_wrong:
            return True, "something_wrong"
        if self.has_swelling:
            return True, "swelling"
        if self.felt_safe is False:
            return True, "felt_unsafe"
        return False, None

    # There is deliberately no "recommended action" on the day record. The old
    # `get_recommended_action()` answered `clinician_notify: False` / "none"
    # without any record of what happened, and three check-in reads served it
    # (RC-029). A check-in's review and care-team notice are the durable
    # `DailyLogReview` rows below, projected by the host check-in service.


class DailyLogReview(Base):
    """One clinician review raised from a day's check-in, with its notice outcome.

    One row per (day record, review code). The triggering value and time stay
    with the review, so a later check-in that changes the day's pain cannot make
    the review describe a value it was not caused by. `notice_status` records the
    care-team notice outcome in the same transaction as the notice itself:
    persisted | persisted_push_muted | deduplicated | failed | not_dispatched.
    """

    __tablename__ = "daily_log_reviews"
    __table_args__ = (
        UniqueConstraint("daily_log_id", "review_code", name="uq_daily_log_reviews_log_code"),
    )

    id = Column(Integer, primary_key=True, index=True)
    daily_log_id = Column(
        Integer, ForeignKey("daily_logs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    review_code = Column(String(60), nullable=False)
    trigger_pain_score = Column(Integer, nullable=True)
    triggered_at = Column(DateTime(timezone=True), nullable=False)
    notice_status = Column(String(30), nullable=True)
    notice_channel = Column(String(40), nullable=True)
    notice_recorded_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class DailyLogHistory(Base):
    __tablename__ = "daily_log_history"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    period_type = Column(String(20), nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    avg_pain_score = Column(Numeric(3, 1), nullable=True)
    max_pain_score = Column(Integer, nullable=True)
    days_with_swelling = Column(Integer, default=0)
    avg_completion_rate = Column(Numeric(5, 2), nullable=True)
    total_logs = Column(Integer, default=0)
    alerts_triggered = Column(Integer, default=0)
    warning_flares = Column(Integer, default=0)
    adverse_flares = Column(Integer, default=0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    patient = relationship("Patient")


# RC-033: a daily log carries its patient's clinic, read from the patient row.
from sqlalchemy import event as _event, select as _select  # noqa: E402


@_event.listens_for(DailyLog, "before_insert")
def _daily_log_clinic_follows_patient(_mapper, connection, target) -> None:
    from app.models.patient import Patient

    clinic_id = connection.execute(
        _select(Patient.clinic_id).where(Patient.id == target.patient_id)
    ).scalar_one_or_none()
    if clinic_id is None:
        raise ValueError(f"daily log for patient {target.patient_id}: the patient has no clinic")
    target.clinic_id = clinic_id
