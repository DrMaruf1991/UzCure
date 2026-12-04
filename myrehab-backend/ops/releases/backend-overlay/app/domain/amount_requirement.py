"""Reviewed numeric-amount requirement; scheduling and safety remain independent.

NULL is unrecorded, never an exemption. The registry declaration is reviewed
data; a canonical exemption additionally carries its server-bound snapshot.
No name, media state, category, zero or 1x1 value supplies this declaration.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

FIELD = "amount_requirement"
REQUIRED = "required"
NOT_REQUIRED = "not_required"
AMOUNT_FIELDS = ("sets", "reps", "hold_seconds", "duration_minutes", "duration_seconds")
INDEPENDENT_RANGE_KEYS = frozenset(
    name + suffix
    for name in ("days", "days_per_week", "sessions_per_day", "sessions_per_week", "rest", "rest_seconds", "rest_minutes")
    for suffix in ("", "_min", "_max")
) | {"frequency"}
CONTRACT = "reviewed-amount-requirement/1"


def normalize_requirement(value: Any) -> str | None:
    if value is None:
        return None
    if value not in (REQUIRED, NOT_REQUIRED):
        raise ValueError("AMOUNT_REQUIREMENT_INVALID")
    return value


def validate_registry_amount_requirement(row: Mapping[str, Any]) -> None:
    if normalize_requirement(row.get(FIELD)) != NOT_REQUIRED:
        return
    if any(row.get(key) not in (None, "") for key in ("default_sets", "default_reps", "default_hold")):
        raise ValueError("AMOUNT_REQUIREMENT_CONFLICT: registry records an amount default")
    ranges = row.get("dosage_ranges")
    if ranges is None:
        return
    if not isinstance(ranges, Mapping) or any(key not in INDEPENDENT_RANGE_KEYS and value is not None for key, value in ranges.items()):
        raise ValueError("AMOUNT_REQUIREMENT_CONFLICT: registry records an amount or unsupported range")


class AmountRequirementConflict(ValueError):
    """An amount is prescribed where the reviewed declaration says none applies (a ValueError, as before)."""


def validate_prescribed_amount_requirement(row: Mapping[str, Any], *, prefix: str = "") -> None:
    if normalize_requirement(row.get(FIELD)) == NOT_REQUIRED and any(row.get(prefix + key) is not None for key in AMOUNT_FIELDS):
        raise AmountRequirementConflict("AMOUNT_REQUIREMENT_CONFLICT: an amount is prescribed where it is explicitly not required")


def registry_requirement(row: Any) -> str | None:
    recorded = {key: getattr(row, key, None) for key in (FIELD, "default_sets", "default_reps", "default_hold", "dosage_ranges")}
    validate_registry_amount_requirement(recorded)
    return normalize_requirement(recorded[FIELD])


def bound_requirement(row: Mapping[str, Any]) -> str | None:
    """Read a stored server snapshot, never the mutable current registry.

    Entry points must retain/rebind server-owned fields before storing edits;
    this structural check is not authentication of a client-supplied object.
    """
    value = row.get(FIELD)
    if value not in (REQUIRED, NOT_REQUIRED):
        return None
    proof = row.get("registry_provenance")
    if not isinstance(proof, Mapping) or proof.get(FIELD) != value:
        return None
    identifier = proof.get("registry_id")
    version = proof.get("registry_version")
    digest = proof.get("registry_content_sha256")
    if not isinstance(identifier, str) or not identifier or isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return None
    if row.get("exercise_id") not in (None, identifier):
        return None
    return value


def amount_not_required(row: Mapping[str, Any]) -> bool:
    return bound_requirement(row) == NOT_REQUIRED and all(row.get(key) is None for key in AMOUNT_FIELDS)


def bind_registry_requirement(exercise: dict[str, Any], registry_row: Any, *, judge_amount: bool = True) -> None:
    """Replace any author/client declaration with the selected registry's data.

    A prescribed amount the reviewed row excludes is refused (AmountRequirementConflict)
    unless `judge_amount` is False: the generation pipeline binds before and during
    verification with it off, because there the conflict is the verifier's dose finding
    (registry_dose_support.dose_comparison CONTRADICTED reviewed_amount_not_required,
    placeholder_dose_admission.admit_reviewed_amount_verdicts), withheld per leaf; its
    final bind judges again and stops typed (A3).
    """
    value = registry_requirement(registry_row) if registry_row is not None else None
    exercise[FIELD] = value
    prior = exercise.get("registry_provenance")
    proof = dict(prior) if isinstance(prior, Mapping) else {}
    proof.pop(FIELD, None)
    if value is not None:
        proof.update(registry_id=registry_row.exercise_id, registry_version=registry_row.registry_version,
                     registry_content_sha256=registry_row.registry_content_sha256, amount_requirement=value)
        exercise["registry_provenance"] = proof
        if bound_requirement(exercise) != value:
            raise ValueError("AMOUNT_REQUIREMENT_AUTHORITY_MISSING: reviewed registry snapshot is incomplete")
        if judge_amount:
            validate_prescribed_amount_requirement(exercise)
    elif isinstance(prior, Mapping):
        exercise["registry_provenance"] = proof
