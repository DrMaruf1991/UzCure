"""
Audit Logging Service for Rehabilitation Plans
===============================================
DEPRECATED (2026-04-27): Use app.services.audit_service.audit_service instead.
This module remains only for local JSON file logging (JSONL under ./logs/audit/).
All DB writes (AIAuditLog table) must go through audit_service.log() which:
  - commits the session correctly
  - stores SHA256 hashes for FDA 21 CFR Part 11 integrity
  - supports structured filtering and export

Migration:
  OLD: from app.services.audit_logger import log_audit_event, AuditEventType
       log_audit_event(db=db, event_type=AuditEventType.X, ...)
  NEW: from app.services.audit_service import audit_service
       audit_service.log(db=db, action_type="x", ...)
"""

import json
import logging
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from enum import Enum
from pathlib import Path

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class AuditEventType(str, Enum):
    # Plan events
    PLAN_GENERATED = "plan_generated"
    PLAN_MODIFIED = "plan_modified"
    PLAN_APPROVED = "plan_approved"
    PLAN_REJECTED = "plan_rejected"

    # Extraction events
    CASE_HISTORY_EXTRACTED = "case_history_extracted"
    EXTRACTION_FAILED = "extraction_failed"

    # Feedback events
    FEEDBACK_RECEIVED = "feedback_received"
    FEEDBACK_TRIGGERED_REGRESSION = "feedback_triggered_regression"
    FEEDBACK_TRIGGERED_PROGRESSION = "feedback_triggered_progression"

    # Safety events
    RED_FLAG_DETECTED = "red_flag_detected"
    FAIL_SAFE_ACTIVATED = "fail_safe_activated"
    DOCTOR_REVIEW_REQUIRED = "doctor_review_required"

    # Access events
    PLAN_VIEWED = "plan_viewed"
    PLAN_EXPORTED = "plan_exported"

    # API events
    CLAUDE_API_CALLED = "claude_api_called"
    CLAUDE_API_ERROR = "claude_api_error"

    # Auto-monitoring events
    AUTO_REGRESSION = "auto_regression"
    PLAN_PAUSED = "plan_paused"


class AuditLogEntry(BaseModel):
    """Single audit log entry"""

    timestamp: str
    event_type: AuditEventType
    user_id: Optional[int] = None
    user_role: Optional[str] = None  # doctor, patient, admin
    patient_id: Optional[int] = None
    plan_id: Optional[int] = None

    # Event details
    action: str
    details: Dict[str, Any] = {}

    # Context
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None

    # AI specific
    ai_model: Optional[str] = None
    ai_confidence: Optional[str] = None
    tokens_used: Optional[int] = None

    # Safety
    red_flags: List[str] = []
    requires_review: bool = False


class AuditLogger:
    """
    Audit logging service for rehabilitation plans.

    Logs to:
    1. Local JSON file (development)
    2. Database table (production) - DONE (see log_rehabilitation_plan -> AIAuditLog)
    3. External logging service (future) - TODO
    """

    def __init__(self, log_dir: str = None):
        from app.core.config import settings

        self.log_dir = Path(log_dir or settings.AUDIT_LOG_DIR)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_log_file()

    def _ensure_log_file(self):
        """Ensure today's log file exists."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.current_log_file = self.log_dir / f"audit_{today}.jsonl"
        if not self.current_log_file.exists():
            self.current_log_file.touch()

    def _write_entry(self, entry: AuditLogEntry):
        """Write entry to log file."""
        self._ensure_log_file()
        with open(self.current_log_file, "a", encoding="utf-8") as f:
            f.write(entry.model_dump_json() + "\n")

    def log(
        self,
        event_type: AuditEventType,
        action: str,
        user_id: int = None,
        user_role: str = None,
        patient_id: int = None,
        plan_id: int = None,
        details: Dict[str, Any] = None,
        red_flags: List[str] = None,
        requires_review: bool = False,
        ai_model: str = None,
        ai_confidence: str = None,
        tokens_used: int = None,
        ip_address: str = None,
        user_agent: str = None,
    ):
        """Log an audit event."""
        entry = AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            event_type=event_type,
            user_id=user_id,
            user_role=user_role,
            patient_id=patient_id,
            plan_id=plan_id,
            action=action,
            details=details or {},
            red_flags=red_flags or [],
            requires_review=requires_review,
            ai_model=ai_model,
            ai_confidence=ai_confidence,
            tokens_used=tokens_used,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self._write_entry(entry)
        return entry

    # Convenience methods

    def log_plan_generated(
        self,
        doctor_id: int,
        patient_id: int,
        plan_id: int,
        diagnosis: str,
        ai_model: str,
        ai_confidence: str,
        duration_weeks: int,
        red_flags: List[str] = None,
    ):
        """Log plan generation event."""
        return self.log(
            event_type=AuditEventType.PLAN_GENERATED,
            action=f"Generated rehabilitation plan for diagnosis: {diagnosis}",
            user_id=doctor_id,
            user_role="doctor",
            patient_id=patient_id,
            plan_id=plan_id,
            details={
                "diagnosis": diagnosis,
                "duration_weeks": duration_weeks,
                "generation_method": "claude_api",
            },
            ai_model=ai_model,
            ai_confidence=ai_confidence,
            red_flags=red_flags or [],
            requires_review=bool(red_flags),
        )

    def log_extraction(
        self,
        doctor_id: int,
        patient_id: int,
        confidence: str,
        missing_fields: List[str] = None,
        ambiguous_items: List[str] = None,
    ):
        """Log case history extraction event."""
        return self.log(
            event_type=AuditEventType.CASE_HISTORY_EXTRACTED,
            action="Extracted patient data from case history",
            user_id=doctor_id,
            user_role="doctor",
            patient_id=patient_id,
            details={
                "extraction_confidence": confidence,
                "missing_fields": missing_fields or [],
                "ambiguous_items": ambiguous_items or [],
            },
            ai_confidence=confidence,
            requires_review=confidence == "low",
        )

    def log_feedback_received(
        self,
        patient_id: int,
        plan_id: int,
        pain_score: int = None,
        completion_rate: float = None,
        adjustment_type: str = None,
        red_flags: List[str] = None,
    ):
        """Log patient feedback event."""
        return self.log(
            event_type=AuditEventType.FEEDBACK_RECEIVED,
            action="Patient submitted daily feedback",
            user_id=patient_id,
            user_role="patient",
            patient_id=patient_id,
            plan_id=plan_id,
            details={
                "pain_score": pain_score,
                "completion_rate": completion_rate,
                "adjustment_triggered": adjustment_type,
            },
            red_flags=red_flags or [],
            requires_review=bool(red_flags),
        )

    def log_red_flag(
        self,
        patient_id: int,
        plan_id: int,
        red_flags: List[str],
        source: str,  # "feedback", "extraction", "generation"
    ):
        """Log red flag detection event."""
        return self.log(
            event_type=AuditEventType.RED_FLAG_DETECTED,
            action=f"Red flags detected from {source}",
            patient_id=patient_id,
            plan_id=plan_id,
            details={"source": source},
            red_flags=red_flags,
            requires_review=True,
        )

    def log_fail_safe(self, patient_id: int, plan_id: int, reason: str):
        """Log fail-safe mode activation."""
        return self.log(
            event_type=AuditEventType.FAIL_SAFE_ACTIVATED,
            action=f"Fail-safe mode activated: {reason}",
            patient_id=patient_id,
            plan_id=plan_id,
            details={"reason": reason},
            requires_review=True,
        )

    def log_api_call(self, model: str, tokens_used: int, success: bool, error_message: str = None):
        """Log Claude API call."""
        event_type = (
            AuditEventType.CLAUDE_API_CALLED if success else AuditEventType.CLAUDE_API_ERROR
        )
        return self.log(
            event_type=event_type,
            action="Claude API call" if success else f"Claude API error: {error_message}",
            ai_model=model,
            tokens_used=tokens_used,
            details={"error": error_message} if error_message else {},
        )

    def log_doctor_review(
        self,
        doctor_id: int,
        patient_id: int,
        plan_id: int,
        action: str,  # "approved", "rejected", "modified"
        notes: str = None,
    ):
        """Log doctor review action."""
        event_type = (
            AuditEventType.PLAN_APPROVED if action == "approved" else AuditEventType.PLAN_REJECTED
        )
        return self.log(
            event_type=event_type,
            action=f"Doctor {action} plan",
            user_id=doctor_id,
            user_role="doctor",
            patient_id=patient_id,
            plan_id=plan_id,
            details={"review_action": action, "notes": notes},
        )

    # Query methods

    def get_patient_audit_trail(self, patient_id: int, days: int = 30) -> List[Dict]:
        """Get audit trail for a specific patient."""
        entries = []
        # Read from log files
        for log_file in sorted(self.log_dir.glob("audit_*.jsonl"), reverse=True)[:days]:
            with open(log_file, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        entry = json.loads(line)
                        if entry.get("patient_id") == patient_id:
                            entries.append(entry)
                    except json.JSONDecodeError:
                        continue
        return entries

    def get_pending_reviews(self) -> List[Dict]:
        """Get all entries requiring doctor review."""
        entries = []
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        log_file = self.log_dir / f"audit_{today}.jsonl"
        if log_file.exists():
            with open(log_file, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        entry = json.loads(line)
                        if entry.get("requires_review"):
                            entries.append(entry)
                    except json.JSONDecodeError:
                        continue
        return entries


# Global audit logger instance
audit_logger = AuditLogger()


def log_audit_event(db=None, event_type=None, user_id=None, plan_id=None, details=None):
    # 1. Always write to JSONL (existing behavior — unchanged)
    audit_logger.log(
        event_type=event_type
        if isinstance(event_type, AuditEventType)
        else AuditEventType.PLAN_MODIFIED,
        action=event_type.value if event_type else "unknown",
        user_id=user_id,
        patient_id=details.get("patient_id") if details else None,
        plan_id=plan_id,
        details=details or {},
    )
    # 2. Persist to AIAuditLog DB table when session available (FDA compliance)
    if db is not None:
        try:
            import uuid
            from app.models.ai_audit_log import AIAuditLog

            db_entry = AIAuditLog(
                audit_id=str(uuid.uuid4()),
                action_type=event_type.value if event_type else "unknown",
                user_id=user_id,
                patient_id=details.get("patient_id") if details else None,
                output_summary=f"plan_id={plan_id}" if plan_id else None,
                output_data=details,
                status="completed",
            )
            db.add(db_entry)
            db.commit()
        except Exception as e:
            # HIPAA: audit loss must be observable even if we don't break the caller.
            logger.error(
                "audit_log_write_failed",
                extra={
                    "error": str(e),
                    "error_type": type(e).__name__,
                    "event_type": event_type.value if event_type else "unknown",
                    "user_id": user_id,
                    "plan_id": plan_id,
                },
                exc_info=True,
            )
