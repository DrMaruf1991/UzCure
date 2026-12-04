"""Server-projected Source3 dose review, distinct from a numerical range's shape."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

CONTRACT = "registry-dose-review-binding/1"
SOURCE_CONTRACT = "registry-metadata-source/3"
DOSE_FIELDS = ("default_sets", "default_reps", "default_hold", "default_frequency",
               "dosage_ranges", "amount_requirement")
REQUIRED_BINDING_KEYS = frozenset({
    "contract",
    "exercise_id",
    "registry_version",
    "row_id",
    "audit_id",
    "review_id",
    "source_contract",
    "dose",
    "dose_sha256",
})
OPTIONAL_HEX64_KEYS = frozenset({"draft_sha256", "source_sha256"})
ALLOWED_BINDING_KEYS = REQUIRED_BINDING_KEYS | OPTIONAL_HEX64_KEYS
_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")


def is_positive_int(value: Any) -> bool:
    """Strict positive non-bool integer check (rejects booleans, floats, strings, <=0)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_nonempty_stripped_str(value: Any) -> bool:
    """Non-empty string without leading or trailing whitespace."""
    return isinstance(value, str) and bool(value) and value == value.strip()


def is_nonblank_str(value: Any) -> bool:
    """Strict string containing at least one non-whitespace character."""
    return isinstance(value, str) and bool(value.strip())


def is_hex64(value: Any) -> bool:
    """Strict 64-character lowercase hexadecimal SHA-256 string."""
    return isinstance(value, str) and bool(_HEX64.fullmatch(value))


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def dose_state(row: Any) -> dict[str, Any]:
    return {field: getattr(row, field, None) for field in DOSE_FIELDS}


def dose_digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def has_current_dose_review(row: Any) -> bool:
    """Consume only the SQL producer's receipt-bound projection for this DTO.

    This is not an acceptance API: callers must obtain RegistryExercise from
    the trusted repository. A model-authored dictionary is never a registry row.
    """
    binding = getattr(row, "dose_review_binding", None)
    if not isinstance(binding, dict):
        return False
    keys = set(binding)
    if not (REQUIRED_BINDING_KEYS <= keys <= ALLOWED_BINDING_KEYS):
        return False
    try:
        exercise_id = row.exercise_id
        registry_version = row.registry_version
        if not is_nonempty_stripped_str(exercise_id) or not is_positive_int(registry_version):
            return False
        if (
            not isinstance(binding["contract"], str)
            or binding["contract"] != CONTRACT
            or not isinstance(binding["source_contract"], str)
            or binding["source_contract"] != SOURCE_CONTRACT
            or not is_nonempty_stripped_str(binding["exercise_id"])
            or binding["exercise_id"] != exercise_id
            or not is_positive_int(binding["registry_version"])
            or binding["registry_version"] != registry_version
            or not is_positive_int(binding["row_id"])
            or not is_positive_int(binding["audit_id"])
            or not is_nonblank_str(binding["review_id"])
            or not is_hex64(binding["dose_sha256"])
        ):
            return False
        for optional_key in OPTIONAL_HEX64_KEYS:
            if optional_key in binding and not is_hex64(binding[optional_key]):
                return False
        binding_dose = binding["dose"]
        if not isinstance(binding_dose, dict) or set(binding_dose) != set(DOSE_FIELDS):
            return False
        current = dose_state(row)
        if canonical_json(binding_dose) != canonical_json(current):
            return False
        return binding["dose_sha256"] == dose_digest(current)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
