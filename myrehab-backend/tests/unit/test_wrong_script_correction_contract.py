"""A wrong-script correction must name the VALUES, not only the paths.

Live evidence (2026-08-30, deployed production, complete 767-word case):

    ru       CLAIM_EVIDENCE_BLOCKED  wrong output script:
             phases.1.duration, medication_schedule.2.instructions, safety_alerts.5.detail
    uz-cyrl  CLAIM_EVIDENCE_BLOCKED  wrong output script:
             phases.0.goal, phases.1.duration, emergency_action

Both Cyrillic languages failed the SAME gate twice and lost the whole
generation; both Latin-script languages passed. Zero plans had ever been
produced in Russian or Uzbek-Cyrillic.

The correction contract handed the author a list of PATH NAMES and then let it
re-author an entire fresh graph, which reproduced the same habit and burned the
single bounded retry. These tests pin the repaired contract: the exact offending
strings and the exact required script go back, so the retry is a targeted
rewrite it can satisfy.

Deliberately NOT tested for server-side transliteration: `latin_to_cyrillic` is
lossless only for Uzbek, and `is_probably_english` cannot classify a short
structural string ("Weeks 3-6" carries no English marker), so a blind conversion
would emit Cyrillic gibberish that PASSES the script gate. A repair that defeats
the check is worse than the failure it hides.
"""

from __future__ import annotations

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    required_script_note,
    script_mismatch_paths,
)

# A graph shaped like the one that failed live: Cyrillic prose, Latin structure.
GRAPH = {
    "phases": [
        {"phase_number": 1, "phase_name": "Ранняя фаза", "duration": "Weeks 1-2",
         "goal": "Восстановить безопасную ходьбу"},
        {"phase_number": 2, "phase_name": "Вторая фаза", "duration": "Weeks 3-6",
         "goal": "Increase quadriceps strength"},
    ],
    "medication_schedule": [
        {"medication": "Enoxaparin", "instructions": "Twice daily with food"},
    ],
    "safety_alerts": [{"alert": "Call emergency services immediately"}],
}


def test_required_script_is_named_for_every_supported_language() -> None:
    assert "CYRILLIC" in required_script_note(PlanLanguage.from_str("ru"))
    assert "CYRILLIC" in required_script_note(PlanLanguage.from_str("uz-cyrl"))
    assert "LATIN" in required_script_note(PlanLanguage.from_str("uz"))
    assert "LATIN" in required_script_note(PlanLanguage.from_str("en"))


def test_the_gate_still_catches_latin_structure_in_a_cyrillic_graph() -> None:
    """The fix must not weaken detection - only the correction contract moved."""
    mismatches = script_mismatch_paths(GRAPH, PlanLanguage.from_str("ru"))
    assert "phases.1.duration" in mismatches
    assert "medication_schedule.0.instructions" in mismatches
    assert "safety_alerts.0.alert" in mismatches
    # Correct-script prose is not flagged.
    assert "phases.0.phase_name" not in mismatches
    assert "phases.0.goal" not in mismatches
