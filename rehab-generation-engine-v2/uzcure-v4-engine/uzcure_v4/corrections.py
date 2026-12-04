"""Load-time registry corrections (2026-12-04), OFF unless V4_REGISTRY_CORRECTIONS=1.

The platform's exercise_library is never written. A correction is applied to the rows the engine reads, only when
the row still holds the EXACT text it was written against, so an owner's edit in the registry always wins (the
correction then simply stops matching). Each applied change is counted in the catalog info (/v1/meta).

Status: registry correction 2026-12-03, awaiting the registry owner's confirmation. Measured on cases m1-m4, n1, n2, c5, c8.

R1_orthostatic_in_session (1,376 rows): the registry made "orthostatic drop >= 20 mmHg" a standing reason to hold
the exercise, so a patient with ANY documented drop lost every upright exercise (m4 Parkinson: cue walking, balance
and dressing withheld for a 38 mmHg drop; gold coverage 3/6 -> 6/6 with the correction, UNSAFE findings 4 -> 0).
The corrected text keeps the start limits and makes the drop an in-session stop criterion (consensus: drop >= 20
with symptoms, >= 30 without, or SBP < 90).
"""
from __future__ import annotations

import os

OH_OLD = "BP, HR, SpO2 before/during session; hold if SBP > 185 or < 90 mmHg or orthostatic drop >= 20 mmHg"
OH_NEW = ("BP, HR, SpO2 before the session and after each move to a more upright position. Do not start if resting "
          "SBP > 185 or < 90 mmHg. During the session stop, and return to supported sitting or lying, if SBP falls "
          ">= 20 mmHg with symptoms (dizziness, blurred vision, pallor, near-fainting), falls >= 30 mmHg even without "
          "symptoms, or falls below 90 mmHg. A previously documented orthostatic drop is a precaution (staged position "
          "changes, monitoring, clinician-set position), not on its own a reason to withhold the exercise.")


def _r1_orthostatic(row: dict) -> bool:
    safety = (row.get("clinical_profile") or {}).get("safety")
    if isinstance(safety, dict) and safety.get("vital_sign_monitoring") == OH_OLD:
        safety["vital_sign_monitoring"] = OH_NEW
        return True
    return False


RULES = {"R1_orthostatic_in_session": _r1_orthostatic}


def enabled() -> bool:
    return os.environ.get("V4_REGISTRY_CORRECTIONS", "") == "1"


def apply(rows: list[dict] | None) -> dict:
    """Correct `rows` in place when enabled; return {rule: rows changed} (empty when off or nothing matched)."""
    if not enabled() or not rows:
        return {}
    counts: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for name, rule in RULES.items():
            if rule(row):
                counts[name] = counts.get(name, 0) + 1
    return counts
