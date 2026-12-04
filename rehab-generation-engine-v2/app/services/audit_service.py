"""
AI Audit Service - FDA/CE Compliant Database-Backed Audit Trail
================================================================
Replaces the in-memory AuditTrail class with persistent database storage.
"""

import json
import hashlib
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from sqlalchemy.orm import Session

from app.models.ai_audit_log import AIAuditLog
from app.core.manifest import ENGINE_VERSION as _MANIFEST_ENGINE_VERSION


class AuditService:
    """
    Database-backed audit trail for FDA 21 CFR Part 11 compliance.

    Usage:
    # M-02 FIX: Removed self-import — available in module scope

        # Log an AI generation
        audit_service.log_generation(
            db=db,
            action_type="plan_generation",
            patient_id=123,
            doctor_id=456,
            input_data={"case_history": "..."},
            output_data={"plan": {...}},
            model_name=MODEL_NAME
        )
    """

    ENGINE_VERSION = _MANIFEST_ENGINE_VERSION  # canonical source: app/core/manifest.py

    @staticmethod
    def _hash_data(data: Any) -> str:
        """Create SHA256 hash of data for integrity verification."""
        if data is None:
            return ""
        if isinstance(data, dict):
            data = json.dumps(data, sort_keys=True)
        return hashlib.sha256(str(data).encode()).hexdigest()

    @staticmethod
    def _summarize(data: Any, max_length: int = 500) -> str:
        """Create a summary of data for quick viewing."""
        if data is None:
            return ""
        if isinstance(data, dict):
            # Extract key fields for summary
            summary_parts = []
            for key in ["diagnosis", "condition", "action", "status", "phase"]:
                if key in data:
                    summary_parts.append(f"{key}={data[key]}")
            if summary_parts:
                return "; ".join(summary_parts)[:max_length]
            return json.dumps(data)[:max_length]
        return str(data)[:max_length]

    def log(
        self,
        db: Session,
        action_type: str,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        user_id: Optional[int] = None,
        input_data: Optional[Dict] = None,
        output_data: Optional[Dict] = None,
        model_name: Optional[str] = None,
        model_version: Optional[str] = None,
        tokens_used: Optional[int] = None,
        latency_seconds: Optional[float] = None,
        cache_hit: bool = False,
        safety_flags: Optional[List[str]] = None,
        requires_review: bool = False,
        status: str = "completed",
        error_message: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        session_id: Optional[str] = None,
        commit: bool = True,
        engine_version: Optional[str] = None,
        clinic_id: Optional[int] = None,
    ) -> AIAuditLog:
        """
        Log an AI action to the database.

        `clinic_id` is the tenant the action belongs to; omitted, the column's
        default applies (callers that predate it).

        Returns the created AIAuditLog record.
        """
        audit_entry = AIAuditLog(
            audit_id=str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc),
            action_type=action_type,
            patient_id=patient_id,
            doctor_id=doctor_id,
            user_id=user_id,
            input_hash=self._hash_data(input_data),
            input_summary=self._summarize(input_data),
            input_data=input_data,
            output_hash=self._hash_data(output_data),
            output_summary=self._summarize(output_data),
            output_data=output_data,
            model_name=model_name,
            model_version=model_version,
            # The writer names its own engine (plan generation: engine_identity, ledger E2-9);
            # rows without one keep the host API's version.
            engine_version=engine_version or self.ENGINE_VERSION,
            tokens_used=tokens_used,
            latency_seconds=latency_seconds,
            cache_hit="true" if cache_hit else "false",
            safety_flags=safety_flags,
            requires_review="true" if requires_review else "false",
            status=status,
            error_message=error_message,
            client_ip=client_ip,
            user_agent=user_agent,
            session_id=session_id,
        )
        if clinic_id is not None:
            audit_entry.clinic_id = clinic_id

        db.add(audit_entry)
        if commit:
            db.commit()
        else:
            db.flush()
        db.refresh(audit_entry)

        return audit_entry

    def log_generation_start(
        self,
        db: Session,
        case_history_hash: str,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
    ) -> AIAuditLog:
        """Log the start of plan generation."""
        return self.log(
            db=db,
            action_type="generation_started",
            patient_id=patient_id,
            doctor_id=doctor_id,
            input_data={"case_hash": case_history_hash},
            status="in_progress",
        )

    def log_assessment(
        self,
        db: Session,
        assessment_id: str,
        confidence: str,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        assessment_data: Optional[Dict] = None,
        model_name: Optional[str] = None,
        latency_seconds: Optional[float] = None,
    ) -> AIAuditLog:
        """Log assessment generation."""
        return self.log(
            db=db,
            action_type="assessment_generated",
            patient_id=patient_id,
            doctor_id=doctor_id,
            output_data={
                "assessment_id": assessment_id,
                "confidence": confidence,
                "assessment": assessment_data,
            },
            model_name=model_name,
            latency_seconds=latency_seconds,
            requires_review=confidence != "high",
        )

    def log_phase_generation(
        self,
        db: Session,
        phase_number: int,
        exercises_count: int,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        phase_data: Optional[Dict] = None,
    ) -> AIAuditLog:
        """Log phase generation."""
        return self.log(
            db=db,
            action_type="phase_generated",
            patient_id=patient_id,
            doctor_id=doctor_id,
            output_data={
                "phase": phase_number,
                "exercises": exercises_count,
                "phase_data": phase_data,
            },
        )

    def log_plan_approval(
        self,
        db: Session,
        plan_id: int,
        approved_by_id: int,
        patient_id: Optional[int] = None,
        modifications: Optional[List[str]] = None,
        clinical_notes: Optional[str] = None,
    ) -> AIAuditLog:
        """Log plan approval by doctor."""
        return self.log(
            db=db,
            action_type="plan_approved",
            patient_id=patient_id,
            doctor_id=approved_by_id,
            output_data={
                "plan_id": plan_id,
                "approved_by": approved_by_id,
                "modifications": modifications or [],
                "clinical_notes": clinical_notes,
            },
        )

    def log_safety_alert(
        self,
        db: Session,
        alert_type: str,
        details: Dict,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
    ) -> AIAuditLog:
        """Log safety-related alerts (contraindications, red flags, etc.)."""
        return self.log(
            db=db,
            action_type="safety_alert",
            patient_id=patient_id,
            doctor_id=doctor_id,
            output_data={
                "alert_type": alert_type,
                "details": details,
            },
            safety_flags=[alert_type],
            requires_review=True,
        )

    def log_error(
        self,
        db: Session,
        action_type: str,
        error_message: str,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        input_data: Optional[Dict] = None,
    ) -> AIAuditLog:
        """Log an error during AI processing."""
        return self.log(
            db=db,
            action_type=action_type,
            patient_id=patient_id,
            doctor_id=doctor_id,
            input_data=input_data,
            status="failed",
            error_message=error_message,
        )

    def get_logs(
        self,
        db: Session,
        limit: int = 100,
        patient_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        action_type: Optional[str] = None,
        status: Optional[str] = None,
        requires_review: Optional[bool] = None,
    ) -> List[AIAuditLog]:
        """Query audit logs with filters."""
        query = db.query(AIAuditLog)

        if patient_id:
            query = query.filter(AIAuditLog.patient_id == patient_id)
        if doctor_id:
            query = query.filter(AIAuditLog.doctor_id == doctor_id)
        if action_type:
            query = query.filter(AIAuditLog.action_type == action_type)
        if status:
            query = query.filter(AIAuditLog.status == status)
        if requires_review is not None:
            query = query.filter(
                AIAuditLog.requires_review == ("true" if requires_review else "false")
            )

        return query.order_by(AIAuditLog.timestamp.desc()).limit(limit).all()

    def export_for_audit(
        self,
        db: Session,
        patient_id: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> str:
        """Export logs as JSON for regulatory audit."""
        query = db.query(AIAuditLog)

        if patient_id:
            query = query.filter(AIAuditLog.patient_id == patient_id)
        if start_date:
            query = query.filter(AIAuditLog.timestamp >= start_date)
        if end_date:
            query = query.filter(AIAuditLog.timestamp <= end_date)

        logs = query.order_by(AIAuditLog.timestamp.asc()).all()

        return json.dumps([log.to_dict() for log in logs], indent=2)

    def mark_reviewed(
        self,
        db: Session,
        audit_id: str,
        reviewed_by_id: int,
    ) -> Optional[AIAuditLog]:
        """Mark an audit entry as reviewed."""
        log_entry = db.query(AIAuditLog).filter(AIAuditLog.audit_id == audit_id).first()
        if log_entry:
            log_entry.reviewed_by_id = reviewed_by_id
            log_entry.reviewed_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(log_entry)
        return log_entry


# Singleton instance for easy import
audit_service = AuditService()


# =============================================================================
# BACKWARD COMPATIBILITY: Legacy AuditTrail class wrapper
# =============================================================================


class AuditTrail:
    """
    Legacy wrapper for backward compatibility.

    DEPRECATED: Use audit_service directly instead.

    This wrapper maintains the old API but logs to database when db is available,
    falls back to in-memory when not (e.g., during testing).
    """

    _logs: List[dict] = []  # Fallback for when db is not available
    _db: Optional[Session] = None

    @classmethod
    def set_db(cls, db: Session):
        """Set the database session for logging."""
        cls._db = db

    @classmethod
    def log(cls, event_type: str, data: dict, user_id: str = None):
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "user_id": user_id,
            "data": data,
            # One source for the constant (ledger E2-9: a second literal copy).
            "engine_version": cls.ENGINE_VERSION,
        }

        # Always get a fresh db session to avoid stale/closed session issues
        db = cls._db
        if db is None:
            try:
                from app.db.database import get_db

                db = next(get_db())
            except Exception as e:
                logging.error(f"P2-2: Audit DB unavailable, entry lost: {event_type} - {e}")
                return entry

        try:
            audit_service.log(
                db=db,
                action_type=event_type,
                user_id=int(user_id) if user_id and user_id.isdigit() else None,
                output_data=data,
            )
        except Exception as e:
            # P2-2 FIX: Log error instead of silently losing to memory
            logging.error(f"Audit write failed: {event_type} - {e}")
        finally:
            # If we created our own session, close it
            if cls._db is None:
                try:
                    db.close()
                except Exception as e:
                    # Not fatal, but observability matters for connection-pool health.
                    logging.getLogger(__name__).warning(
                        "audit_db_close_failed",
                        extra={"error": str(e), "error_type": type(e).__name__},
                    )

        return entry

    @classmethod
    def log_generation_start(cls, case_history_hash: str, user_id: str = None):
        return cls.log("generation_started", {"case_hash": case_history_hash}, user_id)

    @classmethod
    def log_assessment(cls, assessment_id: str, confidence: str, user_id: str = None):
        return cls.log(
            "assessment_generated",
            {"assessment_id": assessment_id, "confidence": confidence},
            user_id,
        )

    @classmethod
    def log_phase(cls, phase_number: int, exercises_count: int, user_id: str = None):
        return cls.log(
            "phase_generated", {"phase": phase_number, "exercises": exercises_count}, user_id
        )

    @classmethod
    def log_approval(cls, plan_id: str, approved_by: str, modifications: list = None):
        return cls.log(
            "plan_approved",
            {"plan_id": plan_id, "approved_by": approved_by, "modifications": modifications or []},
        )

    @classmethod
    def get_logs(cls, limit: int = 100) -> List[dict]:
        if cls._db:
            try:
                logs = audit_service.get_logs(cls._db, limit=limit)
                return [log.to_dict() for log in logs]
            except Exception as e:
                logging.debug(f"Audit logging exception (non-critical): {e}")
        return cls._logs[-limit:]

    @classmethod
    def export_for_audit(cls) -> str:
        if cls._db:
            try:
                return audit_service.export_for_audit(cls._db)
            except Exception as e:
                logging.debug(f"Audit logging exception (non-critical): {e}")
        return json.dumps(cls._logs, indent=2)
