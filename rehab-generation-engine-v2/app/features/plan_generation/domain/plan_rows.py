"""EVERY PLAN ROW HAS A STABLE IDENTITY THAT SURVIVES PRUNING AND EDITS (roots V5, 4.1).

Findings, the decision queue and the doctor's screen addressed plan rows by
array position (`medication_schedule.2`, `phases.1.exercises.0`). Positions
shift: verification withholds rows and `prune_plan` compacts every list, and a
doctor's edit can add, remove or reorder rows. A finding raised before the
prune kept the authored position; one raised after it used the delivered one.
V5 (9ff8298) gave EXERCISES an identity and left every other list positional:
on staging tka job 8b29f360 the withheld-claims finding about "Tapentadol"
(authored medication_schedule.7) was targeted at medication_schedule.7, which
the delivered plan shows as "Cholecalciferol"; the web shifted paths
client-side to compensate (plan-finding-target.ts).

ONE MECHANISM FOR EVERY LIST. A ROW is an element of a list of the plan's
content: the lists reached from a content section through object keys
(`medication_schedule`, `safety_alerts`, `drug_interactions`,
`diet_plan.<list>`, `goals`, `reassessment`, `uncertainty`,
`omitted_sections`, `phases`) and the exercises of a phase - exactly the units
`prune_plan` can remove and compact. Every row has an occurrence id:

    an object row CARRIES it (`occurrence_id`), stamped by the server the
    moment the authored plan exists, before any check names a row; never
    authored (llm_functions._SERVER_OWNED_PLAN_FIELDS);
    a scalar row (a bare string) has no field to carry it, and its whole value
    IS the row, so its id is derived from its list and its value.

A finding records the occurrence of the row it is about when it is raised
(finding_subjects), and every reader resolves that id against the plan it
reads - the delivered plan or the doctor's edited revision - to the row's
current path, or to "not delivered". Machine identity only: no clinical text
is interpreted.
"""

from __future__ import annotations

import copy
import hashlib
from typing import Any, Iterator, Mapping

FIELD = "occurrence_id"

# The plan's content sections that hold rows (domain/entities.GeneratedPlan):
# every list of plan content, and `diet_plan`, whose lists are rows.
# tests/unit/test_every_plan_row_finding_follows_its_row.py fails when a new
# list section of GeneratedPlan is not named here.
ROW_SECTIONS = frozenset(
    {
        "phases",
        "medication_schedule",
        "drug_interactions",
        "diet_plan",
        "safety_alerts",
        "goals",
        "reassessment",
        "uncertainty",
        "omitted_sections",
    }
)
# The one row list nested inside a row: a phase's exercises.
_NESTED = ("phases", "exercises")


def row_path(path: Any) -> str | None:
    """The row a path is inside (the innermost), from the path's structure alone, or None.

    `medication_schedule.2.dose_times.0` -> `medication_schedule.2`;
    `phases.1.exercises.0.sets` -> `phases.1.exercises.0`; `phases.1.goal` -> `phases.1`;
    `diet_plan.supplements.1.reason` -> `diet_plan.supplements.1`; `safety_alerts` -> None.
    """
    parts = str(path or "").split(".")
    if parts[0] not in ROW_SECTIONS:
        return None
    for index, part in enumerate(parts[1:], start=1):
        if part.isdigit():
            if (
                parts[0] == _NESTED[0]
                and index == 1
                and len(parts) >= 4
                and parts[2] == _NESTED[1]
                and parts[3].isdigit()
            ):
                return ".".join(parts[:4])
            return ".".join(parts[: index + 1])
    return None


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def iter_rows(plan: Any) -> Iterator[tuple[str, Any]]:
    """(path, row) for every row of the plan, parents before their nested rows."""
    if not isinstance(plan, Mapping):
        return

    def walk(value: Any, path: str) -> Iterator[tuple[str, Any]]:
        if isinstance(value, Mapping):
            for key, child in value.items():
                if key != FIELD:
                    yield from walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                if isinstance(child, Mapping) or _is_scalar(child):
                    yield f"{path}.{index}", child
                if path == _NESTED[0] and isinstance(child, Mapping):
                    for e, exercise in enumerate(child.get(_NESTED[1]) or []):
                        if isinstance(exercise, Mapping):
                            yield f"{path}.{index}.{_NESTED[1]}.{e}", exercise

    for section in ROW_SECTIONS:
        if section in plan:
            yield from walk(plan[section], section)


def _list_of(path: str) -> str:
    return path.rsplit(".", 1)[0]


def occurrence_of(path: str, row: Any) -> str:
    """The occurrence id of the row at `path`: carried by an object row, derived for a scalar one."""
    if isinstance(row, Mapping):
        return str(row.get(FIELD) or "")
    if _is_scalar(row):
        basis = f"{_list_of(path)}|{row}"
        return "val-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:10]
    return ""


def stamp_rows(plan: Any) -> None:
    """Give every object row of `plan` without one a stable, unique occurrence id (in place).

    Derived from the authored position and the row's own identity, so a replay
    of the same authored plan stamps the same ids. Exercises keep the V5 id form.
    """
    rows = list(iter_rows(plan))
    seen = {str(row.get(FIELD)) for _, row in rows if isinstance(row, Mapping) and row.get(FIELD)}
    for path, row in rows:
        if not isinstance(row, dict) or row.get(FIELD):
            continue
        prefix = "ex-" if f".{_NESTED[1]}." in path else "row-"
        basis = f"{path}|{row.get('exercise_id') or ''}|{row.get('name') or ''}"
        candidate, n = prefix + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:10], 1
        while candidate in seen:
            n += 1
            candidate = prefix + hashlib.sha1(f"{basis}#{n}".encode("utf-8")).hexdigest()[:10]
        row[FIELD] = candidate
        seen.add(candidate)


def occurrence_paths(plan: Any) -> dict[str, str]:
    """{occurrence_id: current row path} for every identified row of `plan`.

    Two identical scalar rows of one list are one occurrence (the same words in
    the same list); the first is where the doctor is sent.
    """
    out: dict[str, str] = {}
    for path, row in iter_rows(plan):
        occurrence = occurrence_of(path, row)
        if occurrence:
            out.setdefault(occurrence, path)
    return out


def occurrence_at(plan: Any, path: str) -> str:
    """The occurrence id of the row a path is inside (any field of it), or ""."""
    target = row_path(path)
    if target is None:
        return ""
    for at, row in iter_rows(plan):
        if at == target:
            return occurrence_of(at, row)
    return ""


def row_target(finding: Mapping[str, Any], plan: Any, paths: dict[str, str] | None = None) -> dict[str, Any] | None:
    """Where a finding's row is now: {occurrence_id, path, delivered}, or None for a
    finding about no row. A finding stored before row occurrences is resolved by
    `stored_row_target`."""
    occurrence = str(finding.get("row_occurrence") or finding.get("exercise_occurrence") or "")
    if not occurrence:
        return stored_row_target(finding, plan)
    current = (paths if paths is not None else occurrence_paths(plan)).get(occurrence)
    return {"occurrence_id": occurrence, "path": current, "delivered": current is not None}


def _value_at(plan: Any, path: str) -> Any:
    value = plan
    for part in path.split("."):
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
    return value


def _shifted(path: str, removed: set[str]) -> str:
    """`path` with each list index moved down by the removed siblings before it."""
    parts = path.split(".")
    out: list[str] = []
    for index, part in enumerate(parts):
        if index and part.isdigit():
            parent = ".".join(parts[:index])
            earlier = sum(
                1 for gone in removed
                if gone.startswith(parent + ".") and gone[len(parent) + 1:].isdigit()
                and int(gone[len(parent) + 1:]) < int(part)
            )
            out.append(str(int(part) - earlier))
        else:
            out.append(part)
    return ".".join(out)


def removed_units(removed: Any, plan: Any = None) -> set[str]:
    """The plan units a removal takes with it (ONE definition; claim_provenance_projection
    and the prune read it): a medicine's schedule row cannot outlive its refused
    identity. Schema structure, not any drug name or clinical classification.
    With `plan`, only a row the plan holds as an object is closed over."""
    result = {str(p) for p in removed or ()}
    rows = plan.get("medication_schedule") if isinstance(plan, Mapping) else None
    for path in list(result):
        parts = path.split(".")
        if len(parts) == 3 and parts[0] == "medication_schedule" and parts[1].isdigit() and parts[2] == "medication":
            index = int(parts[1])
            if plan is None or (isinstance(rows, list) and index < len(rows) and isinstance(rows[index], Mapping)):
                result.add(f"medication_schedule.{index}")
    return result


def stored_row_target(finding: Mapping[str, Any], plan: Any) -> dict[str, Any] | None:
    """The same answer for a finding stored before row occurrences (the staging jobs).

    Such a finding names its item by the words it captured when it was raised
    (`subject`, source "plan") and by a position that is either the authored
    one (raised before the prune) or the delivered one (raised after it). The
    signed artifact records which authored units the prune removed
    (`__meta.artifact.withheld`, closed by `removed_units`), which is exactly
    the shift of every later row of that list. Resolved, in order:

    1. the item at its own position is the one it names: delivered there;
    2. its position is a removed unit, or inside a removed row: not delivered
       (the withheld record is in authored positions, the positions every
       withheld-content finding names);
    3. its position shifted by the removed rows holds the item it names:
       delivered there;
    4. otherwise nothing proves where it is: path None, delivered None.

    Identity is the item's own words, compared whole. None when the finding
    names no row.
    """
    from app.features.plan_generation.domain.finding_subjects import subject_at

    claim = str(finding.get("claim_path") or "")
    target = row_path(claim)
    if target is None:
        return None
    meta = (plan or {}).get("__meta") if isinstance(plan, Mapping) else None
    artifact = meta.get("artifact") if isinstance(meta, Mapping) else None
    removed = removed_units((artifact or {}).get("withheld") or [])
    removed_rows = {unit for unit in removed if row_path(unit) == unit}
    subject = str(finding.get("subject") or "").strip()
    named = bool(subject) and str(finding.get("subject_source") or "") == "plan"

    def words(path: str) -> str | None:
        found = subject_at(path, plan=plan) if isinstance(plan, Mapping) else None
        return str(found.get("text") or "").strip() if found else None

    if named and words(claim) == subject:
        return {"occurrence_id": None, "path": target, "delivered": True}
    if claim in removed or any(target == row or target.startswith(row + ".") for row in removed_rows):
        return {"occurrence_id": None, "path": None, "delivered": False}
    shifted = _shifted(claim, removed_rows)
    if named and words(shifted) == subject:
        return {"occurrence_id": None, "path": row_path(shifted), "delivered": True}
    return {"occurrence_id": None, "path": None, "delivered": None}


def without_row_identity(value: Any) -> Any:
    """A copy of `value` without the server's row identity: the authored content
    a schema built from the authored contract judges."""
    if isinstance(value, Mapping):
        return {key: without_row_identity(child) for key, child in value.items() if key != FIELD}
    if isinstance(value, list):
        return [without_row_identity(child) for child in value]
    return copy.copy(value)


def carry_identity(old: Any, new: Any) -> Any:
    """A replacement of a whole row (a bounded repair) is the same occurrence: the
    server's identity of the row it replaces, never one the author wrote."""
    if isinstance(new, dict):
        new.pop(FIELD, None)
        if isinstance(old, Mapping) and old.get(FIELD):
            new[FIELD] = old[FIELD]
    return new
