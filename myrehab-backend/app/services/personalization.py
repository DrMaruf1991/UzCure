"""
Personalization Configuration
=============================
F-10: Configurable parameters for personalized rehabilitation protocols.
Allows AI to adjust recommendations based on patient factors.
"""

from typing import Dict, Any, Optional
from dataclasses import dataclass
from enum import Enum


class ActivityLevel(Enum):
    SEDENTARY = "sedentary"
    LIGHT = "light"
    MODERATE = "moderate"
    ACTIVE = "active"


class EnvironmentType(Enum):
    HOME = "home"
    CLINIC = "clinic"
    GYM = "gym"
    OUTDOOR = "outdoor"


@dataclass
class PatientPersonalization:
    """
    Patient-specific factors for personalizing rehabilitation.
    Used by AI to adjust exercise recommendations.
    """

    # Demographics
    age: int
    gender: Optional[str] = None

    # Physical factors
    activity_level: Optional[ActivityLevel] = None
    fatigue_sensitivity: Optional[int] = None
    pain_tolerance: Optional[int] = None

    # Environment
    environment: Optional[EnvironmentType] = None
    has_equipment: Optional[bool] = None
    has_caregiver: Optional[bool] = None

    # Preferences
    preferred_time_of_day: Optional[str] = None  # morning, afternoon, evening
    session_duration_preference: Optional[int] = None
    rest_day_preference: Optional[str] = None  # e.g., "sunday"

    # Trainer preference for videos
    trainer_gender_preference: Optional[str] = None  # male, female, any

    # Language
    preferred_language: Optional[str] = None

    def to_ai_context(self) -> str:
        """Generate context string for AI prompts."""
        context_parts = [f"Patient is {self.age} years old"]
        if self.gender:
            context_parts.append(f"Gender: {self.gender}")
        if self.activity_level is not None:
            context_parts.append(f"Activity level: {self.activity_level.value}")
        if self.pain_tolerance is not None:
            context_parts.append(f"Pain tolerance: {self.pain_tolerance}/10")
        if self.fatigue_sensitivity is not None:
            context_parts.append(f"Fatigue sensitivity: {self.fatigue_sensitivity}/10")
        if self.environment is not None:
            context_parts.append(f"Exercise environment: {self.environment.value}")

        if self.has_equipment:
            context_parts.append("Has access to exercise equipment")
        elif self.has_equipment is False:
            context_parts.append("No special equipment available")

        if self.has_caregiver:
            context_parts.append("Has caregiver assistance available")
        elif self.has_caregiver is False:
            context_parts.append("No caregiver assistance available")

        if self.preferred_time_of_day:
            context_parts.append(f"Prefers exercising in the {self.preferred_time_of_day}")

        if self.session_duration_preference is not None:
            context_parts.append(
                f"Preferred session duration: {self.session_duration_preference} minutes"
            )
        if self.rest_day_preference:
            context_parts.append(f"Preferred rest day: {self.rest_day_preference}")
        if self.trainer_gender_preference:
            context_parts.append(f"Trainer gender preference: {self.trainer_gender_preference}")
        if self.preferred_language:
            context_parts.append(f"Preferred language: {self.preferred_language}")

        return ". ".join(context_parts) + "."


class PatientSpecificRecommendationRequired(ValueError):
    """These inputs are facts, not authority to prescribe clinical changes."""

    code = "PATIENT_SPECIFIC_RECOMMENDATION_REQUIRED"

    def __init__(self):
        super().__init__("A reviewed patient-specific recommendation is required")


def get_age_adjustments(age: int) -> Dict[str, float]:
    """Age alone cannot supply evidence-grounded exercise dose factors."""
    raise PatientSpecificRecommendationRequired()


def get_environment_exercises(env: EnvironmentType) -> Dict[str, Any]:
    """A location does not establish equipment, suitability or contraindications."""
    raise PatientSpecificRecommendationRequired()


def personalize_exercise(
    exercise: Dict[str, Any], personalization: PatientPersonalization
) -> Dict[str, Any]:
    """Never rewrite a dose using unsupported age/pain/fatigue heuristics.

    Full-case interpretation, retrieval and clinician review belong to the
    governed generation workflow. This legacy helper has none of that authority.
    """
    raise PatientSpecificRecommendationRequired()
