"""
Exercise Form Rules (Table 40) — Vision Guard

Deterministic geometric constraints for exercise form verification.
Each rule defines a relationship between body landmarks that, when
violated, indicates dangerous or incorrect form.

Landmarks follow MediaPipe Pose convention (33 points):
  0=nose, 11=left_shoulder, 12=right_shoulder, 13=left_elbow,
  14=right_elbow, 15=left_wrist, 16=right_wrist, 23=left_hip,
  24=right_hip, 25=left_knee, 26=right_knee, 27=left_ankle,
  28=right_ankle, 29=left_heel, 30=right_heel, 31=left_foot,
  32=right_foot
"""

import uuid
from sqlalchemy import Column, String, Integer, Float, Boolean, Text, ARRAY
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class ExerciseFormRule(Base):
    __tablename__ = "exercise_form_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # --- Exercise Mapping ---
    exercise_code = Column(String(50), nullable=False, index=True)  # squat, shoulder_flexion, etc.
    exercise_name = Column(String(200), nullable=False)
    rule_id = Column(String(50), nullable=False, unique=True)  # FORM-SQUAT-001

    # --- Geometric Rule ---
    rule_type = Column(String(30), nullable=False)
    # Types: ANGLE_MIN, ANGLE_MAX, POSITION_RELATIVE, ALIGNMENT, SYMMETRY, VELOCITY

    # Landmarks involved (MediaPipe indices or named)
    landmark_a = Column(String(30), nullable=False)  # e.g., "left_knee" or "25"
    landmark_b = Column(String(30), nullable=True)  # For angles: vertex point
    landmark_c = Column(String(30), nullable=True)  # For angles: third point

    # Thresholds
    threshold_value = Column(Float, nullable=False)  # Degrees or ratio
    tolerance = Column(Float, default=5.0)  # Acceptable deviation
    comparison = Column(String(5), default="GT")  # GT, LT, EQ, RANGE

    # --- Clinical Context ---
    severity = Column(
        String(10), default="YELLOW"
    )  # RED=injury risk, YELLOW=suboptimal, GREEN=info
    alert_message = Column(Text, nullable=False)  # Patient-facing: "Knees going past toes"
    clinical_rationale = Column(Text, nullable=True)  # Why this matters clinically
    correction_cue = Column(Text, nullable=False)  # "Push hips back, weight on heels"

    # --- Timing ---
    check_phase = Column(String(20), default="ALWAYS")  # CONCENTRIC, ECCENTRIC, ISOMETRIC, ALWAYS
    min_confidence = Column(Float, default=0.6)  # MediaPipe confidence threshold

    # --- Safety ---
    auto_pause_exercise = Column(Boolean, default=False)  # RED: stop reps until corrected
    consecutive_violations_to_alert = Column(Integer, default=2)  # Don't alert on single frame

    # --- Metadata ---
    evidence_source = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    applies_to_conditions = Column(
        ARRAY(String), nullable=True
    )  # Extra strict for certain conditions

    def to_dict(self):
        return {
            "rule_id": self.rule_id,
            "exercise_code": self.exercise_code,
            "rule_type": self.rule_type,
            "landmarks": [self.landmark_a, self.landmark_b, self.landmark_c],
            "threshold": self.threshold_value,
            "tolerance": self.tolerance,
            "comparison": self.comparison,
            "severity": self.severity,
            "alert_message": self.alert_message,
            "correction_cue": self.correction_cue,
            "check_phase": self.check_phase,
            "auto_pause": self.auto_pause_exercise,
        }
