"""Unit tests for AuditService."""
import pytest
from unittest.mock import MagicMock, patch

from app.services.audit_service import AuditService, audit_service


class TestAuditServiceHashAndSummarize:
    """Test internal helper methods."""
    
    def test_hash_data_none_returns_empty(self):
        """_hash_data(None) should return empty string."""
        result = AuditService._hash_data(None)
        assert result == ""
    
    def test_hash_data_dict_returns_sha256(self):
        """_hash_data(dict) should return SHA256 hash."""
        data = {"key": "value"}
        result = AuditService._hash_data(data)
        assert len(result) == 64  # SHA256 hex length
        assert result.isalnum()
    
    def test_hash_data_string_returns_sha256(self):
        """_hash_data(string) should return SHA256 hash."""
        data = "test string"
        result = AuditService._hash_data(data)
        assert len(result) == 64
    
    def test_hash_data_deterministic(self):
        """Same data should produce same hash."""
        data = {"diagnosis": "test", "status": "active"}
        result1 = AuditService._hash_data(data)
        result2 = AuditService._hash_data(data)
        assert result1 == result2
    
    def test_summarize_none_returns_empty(self):
        """_summarize(None) should return empty string."""
        result = AuditService._summarize(None)
        assert result == ""
    
    def test_summarize_dict_extracts_key_fields(self):
        """_summarize should extract diagnosis, condition, action, status, phase."""
        data = {
            "diagnosis": "ACL tear",
            "status": "pending",
            "phase": 2,
            "other_field": "ignored"
        }
        result = AuditService._summarize(data)
        assert "diagnosis=ACL tear" in result
        assert "status=pending" in result
        assert "phase=2" in result
        assert "other_field" not in result
    
    def test_summarize_truncates_long_data(self):
        """_summarize should truncate to max_length."""
        data = {"key": "x" * 1000}
        result = AuditService._summarize(data, max_length=50)
        assert len(result) <= 50
    
    def test_summarize_string_truncates(self):
        """_summarize(string) should truncate to max_length."""
        data = "a" * 1000
        result = AuditService._summarize(data, max_length=100)
        assert len(result) == 100


class TestAuditServiceLog:
    """Test the main log method with mocked DB."""
    
    @pytest.fixture
    def mock_db(self):
        """Create a mock database session."""
        db = MagicMock()
        db.add = MagicMock()
        db.commit = MagicMock()
        db.refresh = MagicMock()
        return db
    
    def test_log_creates_audit_entry(self, mock_db):
        """log() should create AIAuditLog with correct fields."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            result = audit_service.log(
                db=mock_db,
                action_type="test_action",
                patient_id=123,
                doctor_id=456,
            )
            
            mock_db.add.assert_called_once_with(mock_entry)
            mock_db.commit.assert_called_once()
            mock_db.refresh.assert_called_once_with(mock_entry)
            assert result == mock_entry
    
    def test_log_with_all_params(self, mock_db):
        """log() should handle all optional parameters."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            result = audit_service.log(
                db=mock_db,
                action_type="full_test",
                patient_id=1,
                doctor_id=2,
                user_id=3,
                input_data={"input": "data"},
                output_data={"output": "data"},
                model_name="claude-3",
                model_version="1.0",
                tokens_used=100,
                latency_seconds=0.5,
                cache_hit=True,
                safety_flags=["flag1"],
                requires_review=True,
                status="completed",
                error_message=None,
                client_ip="127.0.0.1",
                user_agent="test-agent",
                session_id="sess-123",
            )
            
            assert result == mock_entry

    def test_log_can_join_callers_transaction(self, mock_db):
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry

            result = audit_service.log(
                db=mock_db,
                action_type="phase_regression",
                patient_id=123,
                commit=False,
            )

            assert result == mock_entry
            mock_db.commit.assert_not_called()
            mock_db.flush.assert_called_once()
            mock_db.refresh.assert_called_once_with(mock_entry)


class TestAuditServiceSpecializedLogs:
    """Test specialized logging methods."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        db.add = MagicMock()
        db.commit = MagicMock()
        db.refresh = MagicMock()
        return db
    
    def test_log_generation_start(self, mock_db):
        """log_generation_start should log with in_progress status."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            audit_service.log_generation_start(
                db=mock_db,
                case_history_hash="abc123",
                patient_id=1,
                doctor_id=2,
            )
            
            # Verify the call was made
            MockLog.assert_called_once()
            call_kwargs = MockLog.call_args[1]
            assert call_kwargs["action_type"] == "generation_started"
            assert call_kwargs["status"] == "in_progress"
    
    def test_log_assessment(self, mock_db):
        """log_assessment should set requires_review based on confidence."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            # High confidence - no review required
            audit_service.log_assessment(
                db=mock_db,
                assessment_id="assess-1",
                confidence="high",
            )
            call_kwargs = MockLog.call_args[1]
            assert call_kwargs["requires_review"] == "false"
            
            MockLog.reset_mock()
            
            # Low confidence - review required
            audit_service.log_assessment(
                db=mock_db,
                assessment_id="assess-2",
                confidence="low",
            )
            call_kwargs = MockLog.call_args[1]
            assert call_kwargs["requires_review"] == "true"
    
    def test_log_safety_alert(self, mock_db):
        """log_safety_alert should set safety_flags and requires_review."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            audit_service.log_safety_alert(
                db=mock_db,
                alert_type="contraindication",
                details={"drug": "aspirin", "exercise": "high_impact"},
                patient_id=123,
            )
            
            call_kwargs = MockLog.call_args[1]
            assert call_kwargs["action_type"] == "safety_alert"
            assert call_kwargs["safety_flags"] == ["contraindication"]
            assert call_kwargs["requires_review"] == "true"
    
    def test_log_error(self, mock_db):
        """log_error should set status to failed."""
        with patch("app.services.audit_service.AIAuditLog") as MockLog:
            mock_entry = MagicMock()
            MockLog.return_value = mock_entry
            
            audit_service.log_error(
                db=mock_db,
                action_type="plan_generation",
                error_message="Model timeout",
                patient_id=1,
            )
            
            call_kwargs = MockLog.call_args[1]
            assert call_kwargs["status"] == "failed"
            assert call_kwargs["error_message"] == "Model timeout"


class TestAuditServiceQueries:
    """Test query methods."""
    
    @pytest.fixture
    def mock_db(self):
        """Create mock DB with query support."""
        db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value = mock_query
        mock_query.order_by.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.all.return_value = []
        db.query.return_value = mock_query
        return db
    
    def test_get_logs_no_filters(self, mock_db):
        """get_logs without filters should query all."""
        result = audit_service.get_logs(mock_db, limit=50)
        mock_db.query.assert_called_once()
        assert result == []
    
    def test_get_logs_with_filters(self, mock_db):
        """get_logs with filters should apply them."""
        audit_service.get_logs(
            mock_db,
            limit=10,
            patient_id=123,
            action_type="test_action",
            status="completed",
        )
        # Filter should be called multiple times for each filter
        assert mock_db.query.return_value.filter.call_count >= 3
    
    def test_mark_reviewed(self, mock_db):
        """mark_reviewed should update the log entry."""
        mock_log = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_log
        
        audit_service.mark_reviewed(
            db=mock_db,
            audit_id="audit-123",
            reviewed_by_id=456,
        )
        
        assert mock_log.reviewed_by_id == 456
        assert mock_log.reviewed_at is not None
        mock_db.commit.assert_called_once()
    
    def test_mark_reviewed_not_found(self, mock_db):
        """mark_reviewed should return None if not found."""
        mock_db.query.return_value.filter.return_value.first.return_value = None
        
        result = audit_service.mark_reviewed(
            db=mock_db,
            audit_id="nonexistent",
            reviewed_by_id=456,
        )
        
        assert result is None


class TestEngineVersion:
    """Test ENGINE_VERSION constant."""
    
    def test_engine_version_format(self):
        """ENGINE_VERSION should be semver format."""
        version = AuditService.ENGINE_VERSION
        parts = version.split(".")
        assert len(parts) == 3
        assert all(p.isdigit() for p in parts)
