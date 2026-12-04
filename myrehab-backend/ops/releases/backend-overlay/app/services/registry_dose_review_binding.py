"""Read committed review authority in bulk for the current physical registry rows."""
from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa

from app.features.plan_generation.domain.registry_dose_review import (
    is_hex64,
    is_nonblank_str,
    is_nonempty_stripped_str,
    is_positive_int,
)
from app.services import registry_metadata_review as review


def current_dose_reviews(connection: Any, rows: list[Any]) -> dict[str, dict[str, Any]]:
    """One audit read per row population; no cache or approval-status inference.

    An acceptance binds the Source3 context, all committed changes, physical
    row identity and resulting revision. Equal old/new ranges are still an
    explicit review. A withdrawal or any later source/revision change removes
    this authority. A recreated natural identifier cannot inherit a receipt.
    """
    if not rows:
        return {}
    current = {
        row.exercise_id: row
        for row in rows
        if is_nonempty_stripped_str(getattr(row, "exercise_id", None))
    }
    if not current:
        return {}
    audit = review._audit_table()
    records = connection.execute(sa.select(audit.c.id, audit.c.resource_id, audit.c.event_type,
                                           audit.c.success, audit.c.detail).where(
        audit.c.resource_type == "exercise_library", audit.c.resource_id.in_(current),
        audit.c.event_type.in_(["registry.metadata.accept", "registry.metadata.withdraw"]))).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    invalid: set[str] = set()
    for audit_id, eid, event, success, raw in records:
        if not is_nonempty_stripped_str(eid):
            continue
        if not is_positive_int(audit_id):
            invalid.add(eid)
            continue
        try:
            detail = json.loads(raw)
            decision_name = detail.get("decision") if isinstance(detail, dict) else None
            if (
                not isinstance(detail, dict)
                or not isinstance(detail.get("contract"), str)
                or detail.get("contract") != review.CONTRACT
                or not isinstance(decision_name, str)
                or event != "registry.metadata." + decision_name
                or success != "true"
            ):
                invalid.add(eid)
                continue
            if decision_name == review.WITHDRAW and not is_positive_int(detail.get("acceptance_audit_id")):
                invalid.add(eid)
                continue
            grouped.setdefault(eid, []).append({**detail, "audit_id": audit_id})
        except (TypeError, ValueError):
            invalid.add(eid)
    result: dict[str, dict[str, Any]] = {}
    for eid, items in grouped.items():
        if eid in invalid:
            continue
        row = current.get(eid)
        if row is None or not (
            is_nonempty_stripped_str(getattr(row, "exercise_id", None))
            and row.exercise_id == eid
            and is_positive_int(getattr(row, "id", None))
            and is_positive_int(getattr(row, "version", None))
        ):
            continue
        withdrawn = {item["acceptance_audit_id"] for item in items if item["decision"] == review.WITHDRAW}
        eligible = []
        for item in items:
            if item["decision"] != review.ACCEPT or item["audit_id"] in withdrawn:
                continue
            try:
                context = item["source_context"]
                decision = item["review"]
                changes = item["changes"]
                if (
                    not isinstance(context, dict)
                    or not isinstance(decision, dict)
                    or not isinstance(changes, dict)
                    or not isinstance(item.get("source_contract"), str)
                    or item["source_contract"] != review.SOURCE_CONTRACT
                    or set(context) != set(review.SOURCE_FIELDS)
                    or not is_hex64(item.get("source_sha256"))
                    or review.source_digest(context) != item["source_sha256"]
                    or not is_positive_int(item.get("row_id"))
                    or item["row_id"] != row.id
                    or not is_positive_int(item.get("version_after"))
                    or item["version_after"] != row.version
                    or not isinstance(decision.get("Decision"), str)
                    or decision["Decision"] != review.ACCEPT
                    or not is_nonblank_str(item.get("review_id"))
                    or not is_nonblank_str(decision.get("ReviewID"))
                    or decision["ReviewID"] != item["review_id"]
                    or not is_hex64(item.get("draft_sha256"))
                    or not is_hex64(decision.get("DraftSHA256"))
                    or decision["DraftSHA256"] != item["draft_sha256"]
                ):
                    continue
                effective = dict(context)
                for field, change in changes.items():
                    if (
                        field not in review.SOURCE_FIELDS
                        or not isinstance(change, dict)
                        or "before" not in change
                        or "after" not in change
                        or review._canonical(change["before"]) != review._canonical(context[field])
                    ):
                        raise ValueError("Receipt changes do not match reviewed source")
                    effective[field] = change["after"]
                stored = {field: getattr(row, field) for field in review.SOURCE_FIELDS}
                if review._canonical(effective) != review._canonical(stored):
                    continue
                eligible.append(item)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        if eligible:
            # Multiple explicit reviews can attest unchanged content; retain
            # the most recent current receipt, never an arbitrary first row.
            item = max(eligible, key=lambda value: value["audit_id"])
            result[eid] = {key: item[key] for key in
                           ("audit_id", "review_id", "row_id", "draft_sha256", "source_sha256", "source_contract")}
    return result
