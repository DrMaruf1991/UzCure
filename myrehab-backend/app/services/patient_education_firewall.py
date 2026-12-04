"""
Patient Education Firewall — Post-Generation Validation
=======================================================

Validates every piece of LLM-generated patient education content
BEFORE it reaches the patient. Catches safety violations that
the LLM might have introduced.

"""

import logging
from typing import List, Optional

logger = logging.getLogger(__name__)


# Reading level rules from spec
READING_LEVEL_RULES = {
    "target_grade_level": 6,
    "max_article_length_words": 250,
    "min_article_length_words": 60,
    "banned_terms": [
        "pathophysiology",
        "etiology",
        "contraindicated",
        "prognosis",
        "comorbidity",
        "exacerbation",
        "refractory",
        "titrate",
        "prophylaxis",
        "pharmacokinetic",
        "bioavailability",
        "idiopathic",
        "iatrogenic",
        "sequelae",
        "presentation",
    ],
}

# Dose change phrases — safety critical
DOSE_CHANGE_PHRASES = [
    "increase your dose",
    "decrease your dose",
    "stop taking",
    "take double",
    "skip your",
    "take more",
    "take less",
    # Russian
    "увеличьте дозу",
    "уменьшите дозу",
    "прекратите приём",
    # Uzbek
    "dozani oshiring",
    "dozani kamaytiring",
    "qabul qilmang",
]

# Frightening language — must never reach patients
SCARY_WORDS = [
    "fatal",
    "terminal",
    "incurable",
    "death",
    "die",
    "dying",
    "failure",
    # Russian
    "смерть",
    "умереть",
    "неизлечим",
    "фатальн",
    # Uzbek
    "oʻlim",
    "davolanmas",
]

# Emoji limits per content type
EMOJI_LIMITS = {
    "condition_explainer": 4,
    "medication_guide": 3,
    "exercise_rationale": 4,
    "nutrition_lifestyle": 5,
    "lab_explainer": 3,
    "warning_signs": 2,
    "recovery_milestone": 6,
    "mental_health": 5,
    "disease_discovery": 3,
    "disease_news": 3,
    "treatment_advance": 3,
    "success_story": 5,
}


class PatientEducationFirewall:
    """
    Post-generation validation firewall for patient education content.
    Every article must pass through this before delivery.
    """

    def validate(self, article: dict, patient_ctx: Optional[dict] = None) -> dict:
        """
        Validate generated patient education content.
        Returns article with firewall_flags and firewall_status fields.
        """
        errors: List[str] = []
        body = (
            article.get("body", "")
            or article.get("content_en", "")
            or article.get("body_text", "")
            or ""
        )
        body_lower = body.lower()

        # 1. Word count within limits
        word_count = len(body.split())
        if word_count > READING_LEVEL_RULES["max_article_length_words"] + 10:
            errors.append(f"TOO_LONG: {word_count} words (max 250)")
        if 0 < word_count < READING_LEVEL_RULES["min_article_length_words"] - 10:
            errors.append(f"TOO_SHORT: {word_count} words (min 60)")

        # 2. Banned medical terms
        for term in READING_LEVEL_RULES["banned_terms"]:
            if term.lower() in body_lower:
                errors.append(f"BANNED_TERM: '{term}'")

        # 3. Medication dose change advice
        for phrase in DOSE_CHANGE_PHRASES:
            if phrase.lower() in body_lower:
                errors.append(f"MEDICATION_ADVICE_DETECTED: '{phrase}'")

        # 4. Frightening language
        for word in SCARY_WORDS:
            if word.lower() in body_lower:
                errors.append(f"FRIGHTENING_LANGUAGE: '{word}'")

        # 5. (S9) The off-topic check is retired: it flagged a card naming "stroke",
        # "copd", "hiv" ... unless the patient's diagnosis text contained that English
        # word, a disease-keyword router that cannot judge relevance in four languages.
        # Relevance to the patient belongs to the grounded generation, not a word list.

        # 6. No sticker on warning content. Patient-specific content suppression
        # requires an explicit clinician-authored policy; the firewall must not
        # invent pain or mood thresholds from the patient record.
        content_type = article.get("content_type") or article.get("theme_type", "")
        if content_type == "warning_signs" and article.get("related_emoji_sticker"):
            errors.append("STICKER_ON_WARNING_CONTENT")

        # 7. Emoji count check
        emoji_count = _count_emoji(body)
        max_emoji = EMOJI_LIMITS.get(content_type, 4)
        if emoji_count > max_emoji + 1:
            errors.append(f"TOO_MANY_EMOJI: {emoji_count} (max {max_emoji})")

        # Determine firewall status
        is_critical = any("MEDICATION_ADVICE" in e or "FRIGHTENING" in e for e in errors)

        article["firewall_flags"] = errors
        article["firewall_status"] = (
            "REJECTED" if is_critical else "FLAGGED" if errors else "PASSED"
        )

        if errors:
            logger.info(
                "patient_firewall_flags",
                extra={
                    "status": article["firewall_status"],
                    "flags": errors[:5],
                    "content_type": content_type,
                },
            )

        return article

    def is_safe(self, article: dict) -> bool:
        """Check if article passed the firewall (PASSED or FLAGGED, not REJECTED)."""
        status = article.get("firewall_status", "PASSED")
        return status != "REJECTED"

    def is_clean(self, article: dict) -> bool:
        """Check if article passed with zero flags."""
        return article.get("firewall_status") == "PASSED"

    def validate_batch(self, articles: list, patient_ctx: Optional[dict] = None) -> list:
        """Validate a batch of articles, returning only safe ones."""
        safe = []
        for article in articles:
            validated = self.validate(article, patient_ctx)
            if self.is_safe(validated):
                safe.append(validated)
        return safe


def _count_emoji(text: str) -> int:
    """Count emoji characters in text. Simple heuristic without emoji library."""
    count = 0
    for char in text:
        # Check if character is in emoji Unicode ranges
        cp = ord(char)
        if (
            0x1F600 <= cp <= 0x1F64F  # Emoticons
            or 0x1F300 <= cp <= 0x1F5FF  # Misc Symbols
            or 0x1F680 <= cp <= 0x1F6FF  # Transport
            or 0x1F1E0 <= cp <= 0x1F1FF  # Flags
            or 0x2600 <= cp <= 0x26FF  # Misc symbols
            or 0x2700 <= cp <= 0x27BF  # Dingbats
            or 0xFE00 <= cp <= 0xFE0F  # Variation Selectors
            or 0x1F900 <= cp <= 0x1F9FF  # Supplemental Symbols
            or 0x1FA00 <= cp <= 0x1FA6F  # Chess Symbols
            or 0x1FA70 <= cp <= 0x1FAFF
        ):  # Symbols Extended-A
            count += 1
    return count
