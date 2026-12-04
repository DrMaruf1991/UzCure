"""
Adaptive Burden Controller (v4) — Patient Content Volume Management
===================================================================

Dynamically applies clinician-approved content-volume preferences.

The schedule defined in Patient Education §6 is the MAXIMUM.
This controller REDUCES it when the patient needs less.

"""

import logging
from typing import Optional

logger = logging.getLogger(__name__)


# Burden level schedules — articles per slot and types
BURDEN_SCHEDULES = {
    "full": {
        "morning": {
            "articles": 3,
            "types": [
                "medication_guide|lab_explainer",
                "condition_explainer|exercise_rationale",
                "disease_discovery|disease_news",
            ],
        },
        "midday": {
            "articles": 2,
            "types": ["nutrition_lifestyle", "treatment_advance|success_story"],
        },
        "evening": {
            "articles": 3,
            "types": ["mental_health", "disease_news|disease_discovery", "warning_signs"],
        },
    },
    "reduced": {
        "morning": {
            "articles": 2,
            "types": ["medication_guide|lab_explainer", "condition_explainer"],
        },
        "midday": {"articles": 1, "types": ["nutrition_lifestyle"]},
        "evening": {"articles": 1, "types": ["mental_health"]},
    },
    "minimal": {
        "morning": {"articles": 1, "types": ["medication_guide"]},
        "midday": None,  # skip midday entirely
        "evening": {"articles": 1, "types": ["mental_health"]},
    },
    "comfort_only": {
        "morning": {"articles": 1, "types": ["mental_health"]},
        "midday": None,
        "evening": None,
        "tone_override": "comfort",
    },
}

BURDEN_LEVELS = frozenset(BURDEN_SCHEDULES)


class AdaptiveBurdenController:
    """
    Applies an explicitly approved content burden without deriving clinical
    decisions from pain, mood, age, engagement, or treatment phase.
    """

    def compute_burden_level(self, patient_ctx: dict) -> str:
        """
        Read a clinician-approved burden level, failing closed to ``reduced``.
        Returns: "full" | "reduced" | "minimal" | "comfort_only"
        """
        level = patient_ctx.get("approved_content_burden_level")
        approved = patient_ctx.get("content_burden_clinician_approved") is True
        if approved and level in BURDEN_LEVELS:
            return str(level)
        return "reduced"

    def get_schedule(self, burden_level: str) -> dict:
        """Get the delivery schedule for a burden level."""
        return BURDEN_SCHEDULES.get(burden_level, BURDEN_SCHEDULES["reduced"])

    def get_max_articles(self, burden_level: str, slot: str) -> int:
        """Get max articles for a specific slot at a burden level."""
        schedule = self.get_schedule(burden_level)
        slot_config = schedule.get(slot)
        if slot_config is None:
            return 0
        return slot_config.get("articles", 0)

    def get_allowed_types(self, burden_level: str, slot: str) -> list:
        """Get allowed content types for a specific slot at a burden level."""
        schedule = self.get_schedule(burden_level)
        slot_config = schedule.get(slot)
        if slot_config is None:
            return []
        return slot_config.get("types", [])

    def should_skip_slot(self, burden_level: str, slot: str) -> bool:
        """Check if a slot should be skipped entirely."""
        schedule = self.get_schedule(burden_level)
        return schedule.get(slot) is None

    def get_tone_override(self, burden_level: str) -> Optional[str]:
        """Get tone override if applicable (e.g., 'comfort' mode)."""
        schedule = self.get_schedule(burden_level)
        return schedule.get("tone_override")

    def apply_population_adjustment(self, burden_level: str, patient_ctx: dict) -> dict:
        """
        Apply explicitly approved, non-inferred delivery adjustments.
        Returns adjusted parameters.
        """
        raw_adjustments = patient_ctx.get("approved_content_adjustments")
        adjustments = (
            dict(raw_adjustments)
            if patient_ctx.get("content_burden_clinician_approved") is True
            and isinstance(raw_adjustments, dict)
            else {}
        )

        return {
            "burden_level": burden_level,
            "adjustments": adjustments,
            "max_articles_per_day": adjustments.get("max_articles_per_day"),
            "prefer_short": adjustments.get("prefer_short", False),
            "tone_override": self.get_tone_override(burden_level),
        }

    def apply_to_cards(self, cards: list, patient_ctx: dict, slot: Optional[str] = None) -> list:
        """
        Apply burden control to a list of education cards.
        Limits the number and type of cards based on patient state.
        """
        burden_level = self.compute_burden_level(patient_ctx)
        adjustment = self.apply_population_adjustment(burden_level, patient_ctx)
        max_total = adjustment.get("max_articles_per_day")

        if slot and self.should_skip_slot(burden_level, slot):
            return []

        if slot:
            max_for_slot = self.get_max_articles(burden_level, slot)
            cards = cards[:max_for_slot]

        if max_total and len(cards) > max_total:
            cards = cards[:max_total]

        return cards
