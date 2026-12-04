"""Unit tests for GamificationService."""
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch


class TestGamificationServiceInit:
    """Test service initialization."""
    
    def test_init_stores_db(self):
        """Constructor should store db session."""
        from app.services.gamification_service import GamificationService
        mock_db = MagicMock()
        service = GamificationService(mock_db)
        assert service.db == mock_db


class TestGetOrCreatePoints:
    """Test get_or_create_points method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        return db
    
    def test_returns_existing_points(self, mock_db):
        """Should return existing PatientPoints if found."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.patient_id = 123
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        result = service.get_or_create_points(123)
        
        assert result == existing_points
        mock_db.add.assert_not_called()
    
    def test_creates_new_points_if_not_found(self, mock_db):
        """Should create new PatientPoints if not found."""
        from app.services.gamification_service import GamificationService
        
        mock_db.query.return_value.filter.return_value.first.return_value = None
        
        service = GamificationService(mock_db)
        with patch("app.services.gamification_service.PatientPoints") as MockPoints:
            mock_new_points = MagicMock()
            MockPoints.return_value = mock_new_points
            
            service.get_or_create_points(456)
            
            MockPoints.assert_called_once_with(patient_id=456)
            mock_db.add.assert_called_once_with(mock_new_points)
            mock_db.commit.assert_called()


class TestAwardPoints:
    """Test award_points method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        return db
    
    def test_award_points_updates_totals(self, mock_db):
        """award_points should update total and weekly points."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.total_points = 100
        existing_points.weekly_points = 50
        existing_points.level = 1
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        
        with patch("app.services.gamification_service.PointTransaction"):
            with patch("app.services.gamification_service.POINT_VALUES", {"checkin": 10}):
                result = service.award_points(123, "checkin", "Daily check-in")
                
                assert result["points_awarded"] == 10
                assert existing_points.total_points == 110
                assert existing_points.weekly_points == 60
    
    def test_award_points_default_value(self, mock_db):
        """Unknown reason should use default 10 points."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.total_points = 0
        existing_points.weekly_points = 0
        existing_points.level = 1
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        
        with patch("app.services.gamification_service.PointTransaction"):
            with patch("app.services.gamification_service.POINT_VALUES", {}):  # Empty
                result = service.award_points(123, "unknown_reason")
                
                assert result["points_awarded"] == 10


class TestUpdateStreak:
    """Test update_streak method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        return db
    
    def test_same_day_no_change(self, mock_db):
        """Same day activity should not increase streak."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.current_streak = 5
        existing_points.last_activity_date = datetime.now(timezone.utc)
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        result = service.update_streak(123)
        
        assert result["streak"] == 5
    
    def test_consecutive_day_increases_streak(self, mock_db):
        """Activity on consecutive day should increase streak."""
        from app.services.gamification_service import GamificationService
        
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        existing_points = MagicMock()
        existing_points.current_streak = 3
        existing_points.longest_streak = 5
        existing_points.last_activity_date = yesterday
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        service.update_streak(123)
        
        assert existing_points.current_streak == 4
    
    def test_gap_resets_streak(self, mock_db):
        """Gap of more than 1 day should reset streak."""
        from app.services.gamification_service import GamificationService
        
        three_days_ago = datetime.now(timezone.utc) - timedelta(days=3)
        existing_points = MagicMock()
        existing_points.current_streak = 10
        existing_points.longest_streak = 15
        existing_points.last_activity_date = three_days_ago
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        service.update_streak(123)
        
        assert existing_points.current_streak == 1
    
    def test_first_activity_starts_streak(self, mock_db):
        """First activity should start streak at 1."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.current_streak = 0
        existing_points.longest_streak = 0
        existing_points.last_activity_date = None
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        service.update_streak(123)
        
        assert existing_points.current_streak == 1
    
    def test_updates_longest_streak(self, mock_db):
        """Should update longest_streak when current exceeds it."""
        from app.services.gamification_service import GamificationService
        
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        existing_points = MagicMock()
        existing_points.current_streak = 9
        existing_points.longest_streak = 9
        existing_points.last_activity_date = yesterday
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        
        service = GamificationService(mock_db)
        service.update_streak(123)
        
        assert existing_points.longest_streak == 10


class TestCheckLevelUp:
    """Test _check_level_up method."""
    
    def test_level_up_when_threshold_reached(self):
        """Should level up when points reach threshold."""
        from app.services.gamification_service import GamificationService
        
        mock_db = MagicMock()
        service = GamificationService(mock_db)
        
        patient_points = MagicMock()
        patient_points.total_points = 500
        patient_points.level = 1
        
        with patch("app.services.gamification_service.LEVELS", [
            {"level": 1, "name": "Beginner", "min_points": 0},
            {"level": 2, "name": "Intermediate", "min_points": 100},
            {"level": 3, "name": "Advanced", "min_points": 500},
        ]):
            service._check_level_up(patient_points)
            
            assert patient_points.level == 3
            assert patient_points.level_name == "Advanced"


class TestCheckStreakBadges:
    """Test _check_streak_badges method."""
    
    @pytest.fixture
    def mock_db(self):
        return MagicMock()
    
    def test_week_warrior_badge(self, mock_db):
        """7-day streak should award week_warrior badge."""
        from app.services.gamification_service import GamificationService
        
        service = GamificationService(mock_db)
        service._award_badge = MagicMock()
        
        service._check_streak_badges(123, 7)
        
        service._award_badge.assert_called_with(123, "week_warrior")
    
    def test_month_master_badge(self, mock_db):
        """30-day streak should award month_master badge."""
        from app.services.gamification_service import GamificationService
        
        service = GamificationService(mock_db)
        service._award_badge = MagicMock()
        
        service._check_streak_badges(123, 30)
        
        # Should be called twice (week_warrior and month_master)
        calls = service._award_badge.call_args_list
        badge_codes = [call[0][1] for call in calls]
        assert "week_warrior" in badge_codes
        assert "month_master" in badge_codes


class TestAwardBadge:
    """Test _award_badge method."""
    
    @pytest.fixture
    def mock_db(self):
        return MagicMock()
    
    def test_badge_not_found_returns_false(self, mock_db):
        """Should return False if badge not found."""
        from app.services.gamification_service import GamificationService
        
        mock_db.query.return_value.filter.return_value.first.return_value = None
        
        service = GamificationService(mock_db)
        result = service._award_badge(123, "nonexistent_badge")
        
        assert result is False
    
    def test_already_has_badge_returns_false(self, mock_db):
        """Should return False if patient already has badge."""
        from app.services.gamification_service import GamificationService
        
        mock_badge = MagicMock()
        mock_badge.id = 1
        mock_badge.points_reward = 50
        
        # First query returns badge
        # Second query returns existing patient_badge
        mock_db.query.return_value.filter.return_value.first.side_effect = [
            mock_badge,  # Badge found
            MagicMock(),  # Patient already has badge
        ]
        
        service = GamificationService(mock_db)
        result = service._award_badge(123, "test_badge")
        
        assert result is False


class TestGetPatientStats:
    """Test get_patient_stats method."""
    
    @pytest.fixture
    def mock_db(self):
        return MagicMock()
    
    def test_returns_all_stats(self, mock_db):
        """Should return all gamification stats."""
        from app.services.gamification_service import GamificationService
        
        existing_points = MagicMock()
        existing_points.total_points = 250
        existing_points.level = 3
        existing_points.level_name = "Advanced"
        existing_points.current_streak = 7
        existing_points.longest_streak = 14
        mock_db.query.return_value.filter.return_value.first.return_value = existing_points
        mock_db.query.return_value.filter.return_value.count.return_value = 5
        
        service = GamificationService(mock_db)
        result = service.get_patient_stats(123)
        
        assert result["total_points"] == 250
        assert result["level"] == 3
        assert result["level_name"] == "Advanced"
        assert result["current_streak"] == 7
        assert result["longest_streak"] == 14
        assert result["badges_earned"] == 5
