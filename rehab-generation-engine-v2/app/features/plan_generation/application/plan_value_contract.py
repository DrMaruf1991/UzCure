"""Structural plan edits and source membership; no clinical interpretation."""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping

from app.features.plan_generation.domain.plan_rows import carry_identity, without_row_identity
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
        # A drug interaction names the patient's medicines by fact id (R1i).
        "patient_fact_ids": fact_ids,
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


def schema_at_path(schema: Mapping[str, Any], path: str) -> dict[str, Any] | None:
    """The sub-schema of one dotted plan path, or None when the path names nothing.

    Structural only: object segments follow `properties`, numeric segments an
    array's `items`. The bounded repair receives the schema of each rejected
    leaf instead of the whole plan's (ledger V2-R1); the server still validates
    every replacement against the complete plan schema (`replacement_plan`).
    """
    node: Any = schema
    for segment in str(path or "").split("."):
        if not isinstance(node, Mapping) or not segment:
            return None
        if segment.isdigit():
            node = node.get("items")
        else:
            node = (node.get("properties") or {}).get(segment)
    return copy.deepcopy(dict(node)) if isinstance(node, Mapping) else None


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
        # A patch cannot add an unreviewed path. A repaired row is the same
        # occurrence: it keeps the server's row identity (domain/plan_rows).
        parent[key] = carry_identity(parent[key], value)
        # The schema judges the authored content; the row identity is the
        # server's, never the author's (V5 stamped it into the authored plan,
        # and every bounded repair failed this check on it).
        if schema_violations(without_row_identity(updated), schema):
            return None
        return updated
    except (KeyError, IndexError, TypeError, ValueError):
        return None
