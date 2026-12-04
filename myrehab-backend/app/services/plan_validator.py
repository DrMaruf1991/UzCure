"""
Plan Validator Service - Hard Evidence-Based Enforcement
=========================================================
LEGACY (v1). Active pipeline uses plan_validator_v2.py (Phase 1 + Phase 2 shadow).
This file kept because service_hub.py still calls validate_plan_before_approval()
which has no equivalent in v2 yet. Migrate that call to v2 before removing.
"""

from typing import Dict, List, Tuple
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.baseline_assessment import BaselineAssessment


class ValidationError:
    def __init__(self, code: str, message: str, severity: str = "error", field: str = None):
        self.code = code
        self.message = message
        self.severity = severity  # "error" = reject, "warning" = allow with note
        self.field = field

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "field": self.field,
        }


class PlanValidator:
    """Structural approval validator with no application-owned clinical rules."""

    def __init__(self, db: Session):
        self.db = db
        self.errors: List[ValidationError] = []
        self.warnings: List[ValidationError] = []

    def validate_plan(self, plan: RehabPlan, strict: bool = True) -> Tuple[bool, Dict]:
        """
        Validate a rehabilitation plan against evidence-based criteria.

        Args:
            plan: RehabPlan to validate
            strict: If True, warnings are treated as errors

        Returns:
            (is_valid, validation_report)
        """
        self.errors = []
        self.warnings = []

        # 1. Validate required fields
        self._validate_required_fields(plan)

        # 2. Validate against baseline/contraindications
        self._validate_against_baseline(plan)

        # 3. Validate phase structure
        self._validate_phases(plan)

        # 4. Validate exercises
        self._validate_exercises(plan)

        # 5. Validate evidence references
        self._validate_evidence_references(plan)

        # Build report
        is_valid = len(self.errors) == 0
        if strict:
            is_valid = is_valid and len(self.warnings) == 0

        return is_valid, {
            "is_valid": is_valid,
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [w.to_dict() for w in self.warnings],
            "validated_at": datetime.now(timezone.utc).isoformat(),
            "strict_mode": strict,
        }

    def _validate_required_fields(self, plan: RehabPlan):
        """Check all required fields are present."""
        if not plan.diagnosis:
            self.errors.append(
                ValidationError(
                    "MISSING_DIAGNOSIS", "Plan must have a diagnosis", field="diagnosis"
                )
            )

        if not plan.total_phases or plan.total_phases < 1:
            self.errors.append(
                ValidationError(
                    "INVALID_PHASES", "Plan must have at least 1 phase", field="total_phases"
                )
            )

        if not getattr(plan, "short_term_goals", None) and not getattr(
            plan, "long_term_goals", None
        ):
            self.warnings.append(
                ValidationError(
                    "MISSING_GOALS",
                    "Plan should have defined goals",
                    severity="warning",
                    field="goals",
                )
            )

    def _validate_against_baseline(self, plan: RehabPlan):
        """Validate plan doesn't violate baseline contraindications."""
        baseline = (
            self.db.query(BaselineAssessment)
            .filter(BaselineAssessment.patient_id == plan.patient_id)
            .first()
        )

        if not baseline:
            self.warnings.append(
                ValidationError(
                    "NO_BASELINE",
                    "No baseline assessment found - plan may not be personalized",
                    severity="warning",
                )
            )
            return

        # Clinician-recorded absolute contraindications require explicit review.
        # Do not interpret free text through an application-owned keyword list.
        if baseline.absolute_contraindications:
            self.errors.append(
                ValidationError(
                    "ABSOLUTE_CONTRAINDICATION_REVIEW_REQUIRED",
                    "The patient record contains an absolute contraindication requiring clinician review",
                    field="contraindications",
                )
            )

        # Check red flags
        if baseline.red_flags:
            red_flag_list = baseline.red_flags if isinstance(baseline.red_flags, list) else []
            if len(red_flag_list) > 0:
                self.warnings.append(
                    ValidationError(
                        "RED_FLAGS_PRESENT",
                        f"Patient has {len(red_flag_list)} red flags - ensure plan accounts for them",
                        severity="warning",
                    )
                )

    def _validate_phases(self, plan: RehabPlan):
        """Validate phase structure."""
        phases = plan.phases if hasattr(plan, "phases") else []

        if len(phases) == 0 and plan.total_phases > 0:
            self.warnings.append(
                ValidationError(
                    "NO_PHASE_DETAILS",
                    "Plan has phases defined but no phase details",
                    severity="warning",
                )
            )

    def _validate_exercises(self, plan: RehabPlan):
        """Validate structural exercise guidance without inventing dose limits."""
        exercises = (
            self.db.query(PlanExercise)
            .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active == True)
            .all()
        )

        for ex in exercises:
            # Check for video/instructions
            if not ex.video_url and not ex.exercise_description:
                self.warnings.append(
                    ValidationError(
                        "NO_EXERCISE_GUIDANCE",
                        f"Exercise '{ex.exercise_name}' has no video or description",
                        severity="warning",
                    )
                )

    def _validate_evidence_references(self, plan: RehabPlan):
        """Validate plan has evidence-based references."""
        if not plan.guideline_references:
            self.warnings.append(
                ValidationError(
                    "NO_GUIDELINE_REFERENCES",
                    "Plan should reference clinical guidelines",
                    severity="warning",
                )
            )

        if plan.ai_provider and not plan.ai_confidence_level:
            self.warnings.append(
                ValidationError(
                    "MISSING_AI_CONFIDENCE",
                    "AI-generated plan should have confidence level",
                    severity="warning",
                )
            )


def validate_plan_before_approval(db: Session, plan_id: int, strict: bool = False) -> dict:
    """
    Helper function to validate a plan before approval.
    Called by the plan approval endpoint.
    """
    plan = db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
    if not plan:
        return {
            "is_valid": False,
            "errors": [{"code": "PLAN_NOT_FOUND", "message": "Plan not found"}],
        }

    validator = PlanValidator(db)
    is_valid, report = validator.validate_plan(plan, strict=strict)

    return report
