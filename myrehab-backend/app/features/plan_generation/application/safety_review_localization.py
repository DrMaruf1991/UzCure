"""Bind Doctor-facing assessment prose to the existing two localization stages.

Only presentation leaves travel. Clinical state, activation authority, source
identities and verbatim quotations are never writable by a translation.
"""
from copy import deepcopy
from typing import Any, Mapping

SOURCE_KIND = "assessment_safety_review"


def safety_review_disclosures(review: Mapping[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []

    def add(path: str, value: Any) -> None:
        if isinstance(value, str) and value.strip():
            rows.append({"source_kind": SOURCE_KIND, "source_path": path,
                         "source_text": value})

    add("reason", review.get("reason"))
    for key in ("blocking_missing_facts", "contradictions"):
        for index, value in enumerate(review.get(key) or []):
            add(f"{key}.{index}", value)
    for index, concern in enumerate(review.get("concerns") or []):
        for key in ("concern", "urgency", "required_action"):
            add(f"concerns.{index}.{key}", concern.get(key))
        for key in ("reassessment_criteria", "missing_information"):
            for item_index, value in enumerate(concern.get(key) or []):
                add(f"concerns.{index}.{key}.{item_index}", value)
    return rows


def localized_safety_review(
    review: Mapping[str, Any], disclosures: list[dict[str, Any]], target_language: str
) -> dict[str, Any]:
    """Apply only independently verified translations of exact server sources.

    Unverified prose remains its original source and stays explicitly identified
    for the existing disclosure/Doctor-review path. Never guess a translation,
    replace a clinical judgement with generic prose, or alter a quote.
    """
    result = deepcopy(dict(review))
    expected = {row["source_path"]: row for row in safety_review_disclosures(review)}
    selected: dict[str, list[dict[str, Any]]] = {}
    for row in disclosures:
        if row.get("source_kind") == SOURCE_KIND:
            selected.setdefault(str(row.get("source_path") or ""), []).append(row)
    if set(selected) != set(expected):
        raise ValueError("safety review localization source coverage changed")
    unverified: list[str] = []
    for path, source in expected.items():
        rows = selected[path]
        if len(rows) != 1 or any(rows[0].get(key) != value for key, value in source.items()):
            raise ValueError("safety review localization source identity changed")
        row = rows[0]
        text = row.get("text")
        if row.get("verification") != "verified" or not isinstance(text, str) or not text.strip():
            unverified.append(path)
            continue
        parts = path.split(".")
        node: Any = result
        for key in parts[:-1]:
            node = node[int(key)] if isinstance(node, list) else node[key]
        key = int(parts[-1]) if isinstance(node, list) else parts[-1]
        node[key] = text
    result["localization"] = {
        "target_language": target_language,
        "verification": "verified" if not unverified else "doctor_review_required",
        "unverified_paths": unverified,
    }
    return result
