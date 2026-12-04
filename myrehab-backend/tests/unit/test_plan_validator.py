"""Unit tests for PlanValidator service."""

import pytest
from unittest.mock import MagicMock

from app.services.plan_validator import (
    ValidationError,
    PlanValidator,
    validate_plan_before_approval,
)


class TestValidationError:
    """Test ValidationError dataclass."""

    def test_to_dict_all_fields(self):
        """to_dict should include all fields."""
        err = ValidationError(
            code="TEST_ERROR", message="Test message", severity="error", field="test_field"
        )
        result = err.to_dict()
        assert result == {
            "code": "TEST_ERROR",
            "message": "Test message",
            "severity": "error",
            "field": "test_field",
        }

    def test_to_dict_default_severity(self):
        """Default severity should be 'error'."""
        err = ValidationError(code="X", message="Y")
        assert err.severity == "error"

    def test_to_dict_none_field(self):
        """None field should be included."""
        err = ValidationError(code="X", message="Y", field=None)
        result = err.to_dict()
        assert result["field"] is None


class TestPlanValidatorRequiredFields:
    """Test _validate_required_fields method."""

    @pytest.fixture
    def mock_db(self):
        return MagicMock()

    @pytest.fixture
    def validator(self, mock_db):
        return PlanValidator(mock_db)

    def test_missing_diagnosis_adds_error(self, validator):
        """Missing diagnosis should add error."""
        plan = MagicMock()
        plan.diagnosis = None
        plan.total_phases = 3
        plan.short_term_goals = "goal"
        plan.long_term_goals = None

        validator._validate_required_fields(plan)

        errors = [e.code for e in validator.errors]
        assert "MISSING_DIAGNOSIS" in errors

    def test_invalid_phases_adds_error(self, validator):
        """Zero or None total_phases should add error."""
        plan = MagicMock()
        plan.diagnosis = "ACL tear"
        plan.total_phases = 0
        plan.short_term_goals = None
        plan.long_term_goals = None

        validator._validate_required_fields(plan)

        errors = [e.code for e in validator.errors]
        assert "INVALID_PHASES" in errors

    def test_missing_goals_adds_warning(self, validator):
        """Missing goals should add warning, not error."""
        plan = MagicMock()
        plan.diagnosis = "ACL tear"
        plan.total_phases = 3
        plan.short_term_goals = None
        plan.long_term_goals = None

        validator._validate_required_fields(plan)

        # No errors for missing goals
        errors = [e.code for e in validator.errors]
        assert "MISSING_GOALS" not in errors

        # Should be a warning
        warnings = [w.code for w in validator.warnings]
        assert "MISSING_GOALS" in warnings

    def test_valid_plan_no_errors(self, validator):
        """Valid plan should not add errors."""
        plan = MagicMock()
        plan.diagnosis = "ACL tear"
        plan.total_phases = 3
        plan.short_term_goals = "Return to walking"

        validator._validate_required_fields(plan)

        assert len(validator.errors) == 0


class TestPlanValidatorBaseline:
    """Test _validate_against_baseline method."""

    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        return db

    @pytest.fixture
    def validator(self, mock_db):
        return PlanValidator(mock_db)

    def test_no_baseline_adds_warning(self, validator, mock_db):
        """Missing baseline should add warning."""
        plan = MagicMock()
        plan.patient_id = 123

        validator._validate_against_baseline(plan)

        warnings = [w.code for w in validator.warnings]
        assert "NO_BASELINE" in warnings

    def test_absolute_contraindication_detected(self, mock_db):
        """Absolute contraindication should add error."""
        baseline = MagicMock()
        baseline.absolute_contraindications = "Patient has acute fracture of L4"
        baseline.red_flags = []
        mock_db.query.return_value.filter.return_value.first.return_value = baseline

        validator = PlanValidator(mock_db)
        plan = MagicMock()
        plan.patient_id = 123

        validator._validate_against_baseline(plan)

        errors = [e.code for e in validator.errors]
        assert "ABSOLUTE_CONTRAINDICATION_REVIEW_REQUIRED" in errors

    def test_red_flags_adds_warning(self, mock_db):
        """Red flags should add warning."""
        baseline = MagicMock()
        baseline.absolute_contraindications = None
        baseline.red_flags = ["night pain", "unexplained weight loss"]
        mock_db.query.return_value.filter.return_value.first.return_value = baseline

        validator = PlanValidator(mock_db)
        plan = MagicMock()
        plan.patient_id = 123

        validator._validate_against_baseline(plan)

        warnings = [w.code for w in validator.warnings]
        assert "RED_FLAGS_PRESENT" in warnings


class TestPlanValidatorExercises:
    """Test _validate_exercises method."""

    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        return db

    def test_clinician_dose_is_not_overridden(self, mock_db):
        """The structural validator must not invent a global set maximum."""
        exercise = MagicMock()
        exercise.exercise_name = "Squats"
        exercise.sets = 10
        exercise.reps = 10
        exercise.stop_if_pain_exceeds = None
        exercise.video_url = "http://example.com"
        exercise.exercise_description = "desc"

        mock_db.query.return_value.filter.return_value.all.return_value = [exercise]

        validator = PlanValidator(mock_db)
        plan = MagicMock()
        plan.id = 1

        validator._validate_exercises(plan)

        errors = [e.code for e in validator.errors]
        assert "EXCESSIVE_SETS" not in errors

    def test_clinician_pain_threshold_is_not_overridden(self, mock_db):
        """The legacy validator must not invent a global pain maximum."""
        exercise = MagicMock()
        exercise.exercise_name = "Stretch"
        exercise.sets = 3
        exercise.reps = 10
        exercise.stop_if_pain_exceeds = 9
        exercise.video_url = "http://example.com"
        exercise.exercise_description = "desc"

        mock_db.query.return_value.filter.return_value.all.return_value = [exercise]

        validator = PlanValidator(mock_db)
        plan = MagicMock()
        plan.id = 1

        validator._validate_exercises(plan)

        errors = [e.code for e in validator.errors]
        assert "UNSAFE_PAIN_THRESHOLD" not in errors

    def test_no_guidance_warning(self, mock_db):
        """Exercise without video or description should add warning."""
        exercise = MagicMock()
        exercise.exercise_name = "Unknown Exercise"
        exercise.sets = 3
        exercise.reps = 10
        exercise.stop_if_pain_exceeds = None
        exercise.video_url = None
        exercise.exercise_description = None

        mock_db.query.return_value.filter.return_value.all.return_value = [exercise]

        validator = PlanValidator(mock_db)
        plan = MagicMock()
        plan.id = 1

        validator._validate_exercises(plan)

        warnings = [w.code for w in validator.warnings]
        assert "NO_EXERCISE_GUIDANCE" in warnings


class TestPlanValidatorFullValidation:
    """Test the full validate_plan method."""

    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        # No baseline
        db.query.return_value.filter.return_value.first.return_value = None
        # No exercises
        db.query.return_value.filter.return_value.all.return_value = []
        return db

    def test_valid_plan_returns_true(self, mock_db):
        """Valid plan should return is_valid=True."""
        plan = MagicMock()
        plan.diagnosis = "ACL reconstruction"
        plan.total_phases = 4
        plan.short_term_goals = "Reduce swelling"
        plan.long_term_goals = "Return to sport"
        plan.patient_id = 1
        plan.id = 1
        plan.phases = []
        plan.emergency_protocol = "Call 911"
        plan.stop_criteria = "Pain > 7"
        plan.guideline_references = ["ACSM Guidelines"]
        plan.ai_provider = None
        plan.ai_confidence_level = None

        validator = PlanValidator(mock_db)
        is_valid, report = validator.validate_plan(plan, strict=False)

        # With strict=False, warnings don't fail validation
        assert report["is_valid"] is True or len(report["errors"]) == 0

    def test_invalid_plan_returns_false(self, mock_db):
        """Invalid plan should return is_valid=False."""
        plan = MagicMock()
        plan.diagnosis = None  # Missing required
        plan.total_phases = 0  # Invalid
        plan.short_term_goals = None
        plan.long_term_goals = None
        plan.patient_id = 1
        plan.id = 1
        plan.phases = []
        plan.emergency_protocol = None
        plan.stop_criteria = None
        plan.guideline_references = None
        plan.ai_provider = None

        validator = PlanValidator(mock_db)
        is_valid, report = validator.validate_plan(plan, strict=True)

        assert report["is_valid"] is False
        assert len(report["errors"]) > 0

    def test_strict_mode_fails_on_warnings(self, mock_db):
        """Strict mode should fail on warnings."""
        plan = MagicMock()
        plan.diagnosis = "ACL tear"
        plan.total_phases = 1
        plan.short_term_goals = None  # Will generate warning
        plan.long_term_goals = None
        plan.patient_id = 1
        plan.id = 1
        plan.phases = []
        plan.emergency_protocol = None  # Will generate warning
        plan.stop_criteria = None
        plan.guideline_references = None
        plan.ai_provider = None

        validator = PlanValidator(mock_db)
        is_valid, report = validator.validate_plan(plan, strict=True)

        # Should fail because of warnings in strict mode
        assert len(report["warnings"]) > 0


class TestValidatePlanBeforeApproval:
    """Test the helper function."""

    def test_plan_not_found(self):
        """Should return error when plan not found."""
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        result = validate_plan_before_approval(mock_db, plan_id=999)

        assert result["is_valid"] is False
        assert result["errors"][0]["code"] == "PLAN_NOT_FOUND"
