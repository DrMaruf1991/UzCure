"""The server's attributed record of what each doctor edit changed (2026-09-26).

An edit replaces the whole plan, so without this the stored plan only ever says
what it is now. Each edit appends one entry: the revision it produced, the
doctor, the time, and the changes as structured operations on the plan's own
paths (``add`` / ``remove`` / ``change``, with what was there before).

Lists are aligned item by item, so deleting the first of five safety alerts is
one removal, not four shifted "changes" and a deletion at the end. Keys the
server owns are not the doctor's changes and are never diffed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

from app.features.plan_generation.application.claim_provenance_projection import (
    clinical_claim_value,
)

# The server's record and the server's own projections of it: never authored
# by the doctor, so never reported as the doctor's change.
SERVER_OWNED_KEYS = frozenset({"__meta", "claim_provenance", "findings"})
VALUE_MAX_CHARS = 1000
MAX_CHANGES_PER_EDIT = 200


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        return value[:VALUE_MAX_CHARS]
    if isinstance(value, (dict, list)):
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if len(raw) <= VALUE_MAX_CHARS:
            return value
        return raw[:VALUE_MAX_CHARS]
    return value


def _key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _join(path: str, part: Any) -> str:
    return f"{path}.{part}" if path else str(part)


def _diff(before: Any, after: Any, path: str, out: list[dict[str, Any]]) -> None:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in list(before) + [k for k in after if k not in before]:
            if not path and key in SERVER_OWNED_KEYS:
                continue
            child = _join(path, key)
            if key not in after:
                out.append({"op": "remove", "path": child, "before": _clip(before[key])})
            elif key not in before:
                out.append({"op": "add", "path": child, "after": _clip(after[key])})
            else:
                _diff(before[key], after[key], child, out)
        return
    if isinstance(before, list) and isinstance(after, list):
        matcher = SequenceMatcher(
            a=[_key(v) for v in before], b=[_key(v) for v in after], autojunk=False
        )
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            if tag == "replace" and i2 - i1 == j2 - j1:
                # Same number of items in place: edited items, compared inside.
                for offset in range(i2 - i1):
                    _diff(before[i1 + offset], after[j1 + offset], _join(path, j1 + offset), out)
                continue
            for index in range(i1, i2):
                out.append(
                    {"op": "remove", "path": _join(path, index), "before": _clip(before[index])}
                )
            for index in range(j1, j2):
                out.append({"op": "add", "path": _join(path, index), "after": _clip(after[index])})
        return
    if before != after:
        out.append({"op": "change", "path": path, "before": _clip(before), "after": _clip(after)})


def plan_changes(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
    """What the doctor changed, as operations on the plan's own paths."""
    out: list[dict[str, Any]] = []
    # The read API adds finding IDs; returning those IDs is not a Doctor edit.
    # Share the exact bounded normalization used for evidence preservation.
    # Shallow copies protect both stored and edited clinical objects.
    old, new = dict(before or {}), dict(after or {})
    for value in (old, new):
        if "safety_alerts" in value:
            value["safety_alerts"] = clinical_claim_value(value, "safety_alerts")
    _diff(old, new, "", out)
    return out[:MAX_CHANGES_PER_EDIT]


def record_edit(
    stored: dict[str, Any],
    edited: dict[str, Any],
    *,
    revision: int,
    doctor_id: int,
    doctor_name: str | None,
    at: datetime | None = None,
) -> None:
    """Append this edit to the server's history in ``edited["__meta"]``.

    The history is taken from the STORED plan, never from the client, so a
    submitted history can neither forge an entry nor erase one.
    """
    history = list(((stored.get("__meta") or {}).get("edit_history")) or [])
    changes = plan_changes(stored, edited)
    if changes:
        history.append(
            {
                "revision": revision,
                "doctor_id": doctor_id,
                "doctor_name": (doctor_name or "").strip()[:200],
                "at": (at or datetime.now(timezone.utc)).isoformat(),
                "changes": changes,
            }
        )
    if history:
        edited.setdefault("__meta", {})["edit_history"] = history
    elif isinstance(edited.get("__meta"), dict):
        edited["__meta"].pop("edit_history", None)
