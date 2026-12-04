"""
Tests for app/services/audit_logger.py
======================================
Tests for file-based audit logging service.
"""
import pytest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from app.services.audit_logger import (
    AuditLogger,
    AuditEventType,
    AuditLogEntry,
)


class TestAuditEventType:
    """Test AuditEventType enum."""
    
    def test_plan_events_exist(self):
        """Should have plan lifecycle events."""
        assert AuditEventType.PLAN_GENERATED == "plan_generated"
        assert AuditEventType.PLAN_MODIFIED == "plan_modified"
        assert AuditEventType.PLAN_APPROVED == "plan_approved"
        assert AuditEventType.PLAN_REJECTED == "plan_rejected"
    
    def test_extraction_events_exist(self):
        """Should have extraction events."""
        assert AuditEventType.CASE_HISTORY_EXTRACTED == "case_history_extracted"
        assert AuditEventType.EXTRACTION_FAILED == "extraction_failed"
    
    def test_safety_events_exist(self):
        """Should have safety-related events."""
        assert AuditEventType.RED_FLAG_DETECTED == "red_flag_detected"
        assert AuditEventType.FAIL_SAFE_ACTIVATED == "fail_safe_activated"
        assert AuditEventType.DOCTOR_REVIEW_REQUIRED == "doctor_review_required"
    
    def test_api_events_exist(self):
        """Should have Claude API events."""
        assert AuditEventType.CLAUDE_API_CALLED == "claude_api_called"
        assert AuditEventType.CLAUDE_API_ERROR == "claude_api_error"


class TestAuditLogEntry:
    """Test AuditLogEntry model."""
    
    def test_create_minimal_entry(self):
        """Should create entry with minimal fields."""
        entry = AuditLogEntry(
            timestamp="2024-01-15T10:00:00Z",
            event_type=AuditEventType.PLAN_GENERATED,
            action="Generated plan"
        )
        assert entry.timestamp == "2024-01-15T10:00:00Z"
        assert entry.event_type == AuditEventType.PLAN_GENERATED
        assert entry.action == "Generated plan"
        assert entry.details == {}
        assert entry.red_flags == []
        assert entry.requires_review is False
    
    def test_create_full_entry(self):
        """Should create entry with all fields."""
        entry = AuditLogEntry(
            timestamp="2024-01-15T10:00:00Z",
            event_type=AuditEventType.RED_FLAG_DETECTED,
            action="Detected red flag",
            user_id=1,
            user_role="doctor",
            patient_id=100,
            plan_id=50,
            details={"flag": "severe_pain"},
            ip_address="192.168.1.1",
            user_agent="Mozilla/5.0",
            ai_model="claude-3-sonnet",
            ai_confidence="high",
            tokens_used=500,
            red_flags=["severe_pain"],
            requires_review=True
        )
        assert entry.user_id == 1
        assert entry.user_role == "doctor"
        assert entry.patient_id == 100
        assert entry.plan_id == 50
        assert entry.red_flags == ["severe_pain"]
        assert entry.requires_review is True
        assert entry.ai_model == "claude-3-sonnet"
        assert entry.tokens_used == 500
    
    def test_entry_serializes_to_json(self):
        """Should serialize to JSON correctly."""
        entry = AuditLogEntry(
            timestamp="2024-01-15T10:00:00Z",
            event_type=AuditEventType.PLAN_GENERATED,
            action="Generated plan",
            user_id=1
        )
        json_str = entry.model_dump_json()
        data = json.loads(json_str)
        assert data["event_type"] == "plan_generated"
        assert data["user_id"] == 1


class TestAuditLoggerInit:
    """Test AuditLogger initialization."""
    
    def test_creates_log_directory(self):
        """Should create log directory if not exists."""
        with tempfile.TemporaryDirectory() as tmpdir:
            log_dir = Path(tmpdir) / "audit_logs"
            assert not log_dir.exists()
            
            AuditLogger(log_dir=str(log_dir))
            
            assert log_dir.exists()
            assert log_dir.is_dir()
    
    def test_creates_daily_log_file(self):
        """Should create today's log file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            AuditLogger(log_dir=tmpdir)
            
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            expected_file = Path(tmpdir) / f"audit_{today}.jsonl"
            assert expected_file.exists()


class TestAuditLoggerLog:
    """Test AuditLogger.log() method."""
    
    @pytest.fixture
    def logger(self):
        """Create logger with temp directory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield AuditLogger(log_dir=tmpdir)
    
    def test_log_creates_entry(self):
        """Should create and return log entry."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log(
                event_type=AuditEventType.PLAN_GENERATED,
                action="Generated test plan",
                user_id=1,
                patient_id=100
            )
            
            assert isinstance(entry, AuditLogEntry)
            assert entry.event_type == AuditEventType.PLAN_GENERATED
            assert entry.user_id == 1
            assert entry.patient_id == 100
    
    def test_log_writes_to_file(self):
        """Should append entry to log file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            logger.log(
                event_type=AuditEventType.PLAN_GENERATED,
                action="Test action"
            )
            
            # Read back the file
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            log_file = Path(tmpdir) / f"audit_{today}.jsonl"
            content = log_file.read_text()
            
            assert "plan_generated" in content
            assert "Test action" in content
    
    def test_log_multiple_entries(self):
        """Should append multiple entries."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            logger.log(event_type=AuditEventType.PLAN_GENERATED, action="First")
            logger.log(event_type=AuditEventType.PLAN_APPROVED, action="Second")
            logger.log(event_type=AuditEventType.FEEDBACK_RECEIVED, action="Third")
            
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            log_file = Path(tmpdir) / f"audit_{today}.jsonl"
            lines = log_file.read_text().strip().split("\n")
            
            assert len(lines) == 3


class TestAuditLoggerConvenienceMethods:
    """Test convenience logging methods."""
    
    def test_log_plan_generated(self):
        """Should log plan generation with all details."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log_plan_generated(
                doctor_id=1,
                patient_id=100,
                plan_id=50,
                diagnosis="Lumbar disc herniation",
                ai_model="claude-3-sonnet",
                ai_confidence="high",
                duration_weeks=8,
                red_flags=["severe_pain"]
            )
            
            assert entry.event_type == AuditEventType.PLAN_GENERATED
            assert entry.user_id == 1
            assert entry.user_role == "doctor"
            assert entry.patient_id == 100
            assert entry.plan_id == 50
            assert "Lumbar disc herniation" in entry.action
            assert entry.details["diagnosis"] == "Lumbar disc herniation"
            assert entry.details["duration_weeks"] == 8
            assert entry.ai_model == "claude-3-sonnet"
            assert entry.ai_confidence == "high"
            assert entry.red_flags == ["severe_pain"]
            assert entry.requires_review is True
    
    def test_log_extraction(self):
        """Should log case history extraction."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log_extraction(
                doctor_id=1,
                patient_id=100,
                confidence="medium",
                missing_fields=["age"],
                ambiguous_items=["onset_date"]
            )
            
            assert entry.event_type == AuditEventType.CASE_HISTORY_EXTRACTED
            assert entry.details["extraction_confidence"] == "medium"
            assert "age" in entry.details["missing_fields"]
            assert "onset_date" in entry.details["ambiguous_items"]
    
    def test_log_extraction_low_confidence_requires_review(self):
        """Should flag low confidence extractions for review."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log_extraction(
                doctor_id=1,
                patient_id=100,
                confidence="low"
            )
            
            assert entry.requires_review is True
    
    def test_log_feedback_received(self):
        """Should log patient feedback."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log_feedback_received(
                patient_id=100,
                plan_id=50,
                pain_score=7,
                completion_rate=0.85,
                adjustment_type="progression"
            )
            
            assert entry.event_type == AuditEventType.FEEDBACK_RECEIVED
            assert entry.user_role == "patient"
            assert entry.details["pain_score"] == 7
            assert entry.details["completion_rate"] == 0.85


class TestAuditLoggerJsonlFormat:
    """Test JSONL file format compliance."""
    
    def test_each_line_is_valid_json(self):
        """Should write valid JSON on each line."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            for i in range(5):
                logger.log(
                    event_type=AuditEventType.PLAN_VIEWED,
                    action=f"View {i}"
                )
            
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            log_file = Path(tmpdir) / f"audit_{today}.jsonl"
            
            for line in log_file.read_text().strip().split("\n"):
                # Should not raise
                data = json.loads(line)
                assert "event_type" in data
                assert "action" in data
    
    def test_timestamp_is_iso_format(self):
        """Should use ISO 8601 timestamps."""
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(log_dir=tmpdir)
            
            entry = logger.log(
                event_type=AuditEventType.PLAN_GENERATED,
                action="Test"
            )
            
            # Should parse as ISO datetime
            datetime.fromisoformat(entry.timestamp.replace("Z", "+00:00"))
