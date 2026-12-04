"""SafetyVerdict enum — shared safety verdict vocabulary (BLOCK / HARD_RESTRICT /
RESTRICT / OK). The legacy hardcoded safety_gate engine was removed; this enum is
retained as the canonical verdict vocabulary for the safety-rules registry and
any consumers."""

from enum import Enum


class SafetyVerdict(str, Enum):
    BLOCK = "BLOCK"  # DEPRECATED — Warn-Never-Block architecture; kept for enum completeness
    HARD_RESTRICT = (
        "HARD_RESTRICT"  # Critical — minimal safe exercises only, clinician review required
    )
    RESTRICT = "RESTRICT"  # Warning-level — excluded tags applied, plan still generated
    OK = "OK"
