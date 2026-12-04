"""Structural plan edits and source membership; no clinical interpretation."""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping

from app.features.plan_generation.policy.failure_policy import schema_violations


def body_source_violations(
    plan: Any, *, evidence_ids: set[str], registry_ids: set[str], fact_ids: set[str]
) -> list[str]:
    """Check every declared structured source alias, including nested arrays.

    An absent registry citation is a permissible catalogue miss. A nonempty
    declared ID must belong to this episode's actual supplied source universe.
    This is membership only; the independent verifier still checks entailment.
    """
    universes = {
        "pmid": evidence_ids,
        "evidence_id": evidence_ids,
        "evidence_pmids": evidence_ids,
        "evidence_ids": evidence_ids,
        "registry_id": registry_ids,
        "exercise_id": registry_ids,
        "patient_fact_id": fact_ids,
        "clinician_fact_id": fact_ids,
    }
    invalid: list[str] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                field = f"{path}.{key}" if path else str(key)
                if key in universes:
                    entries = item if isinstance(item, list) else [item]
                    if any(
                        str(entry).strip() not in universes[key]
                        for entry in entries
                        if entry is not None and str(entry).strip()
                    ):
                        invalid.append(field)
                else:
                    walk(item, field)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}.{index}")

    walk(plan, "")
    return invalid


def replacement_plan(
    plan: dict[str, Any],
    path: str,
    value_json: Any,
    *,
    allowed_paths: set[str],
    schema: dict[str, Any],
) -> dict[str, Any] | None:
    """Replace only an existing rejected leaf, preserving every other value.

    JSON decoding is structural; qualified numeric prose cannot become a dose.
    The full candidate schema is checked before the proposed copy is accepted.
    """
    if path not in allowed_paths or not isinstance(value_json, str):
        return None
    try:

        def reject_constant(_):
            raise ValueError("Nonfinite JSON is not a prescription value")

        value = json.loads(value_json, parse_constant=reject_constant)
        updated = copy.deepcopy(plan)
        parts = path.split(".")
        parent: Any = updated
        for part in parts[:-1]:
            parent = (
                parent[int(part)] if isinstance(parent, list) and part.isdigit() else parent[part]
            )
        key: Any = int(parts[-1]) if isinstance(parent, list) and parts[-1].isdigit() else parts[-1]
        parent[key]  # A patch cannot add an unreviewed path.
        parent[key] = value
        if schema_violations(updated, schema):
            return None
        return updated
    except (KeyError, IndexError, TypeError, ValueError):
        return None
