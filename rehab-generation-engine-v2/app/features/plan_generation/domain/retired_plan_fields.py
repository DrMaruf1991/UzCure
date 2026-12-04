"""Plan sections retired on 2026-10-01 (owner decision), and the one strip.

Four sections left the rehabilitation plan: home monitoring with its
thresholds, the doctor's notes, the pre-start clearance list, and the plan-level
stop criteria with their emergency action. `GeneratedPlan` no longer declares
them, the author, verify and repair contracts no longer ask for them, and no
writer produces them.

Results stored before that date still carry the keys: a job's encrypted
`result_json`, its pre-edit original, and a plan row's `ai_raw_response`. The
entity's `extra="ignore"` drops them only where a result is validated, and most
read paths serve the stored dict as it is. So the keys are named HERE, once,
and `without_retired_plan_fields` removes them from a stored result before any
read path serves it, before an edit is stored and before an approval is
written. A legacy result therefore reaches no screen, no patient payload, no
preview and no "Save a copy" export with any of them.

Every row that names a retired path goes too: a C4 finding (it carries the
item's own words in `subject`), an evidence row in `claim_provenance` (it
carries the claim's text) and an omission row in `omitted_sections` whose
section keys are all retired. Such a row would show retired content under
another heading, or ask the doctor to decide on content that no longer exists.
`__meta` is never altered here: the signed artifact and the server's edit
history stay exactly as stored, and the doctor's projection of them leaves out
what concerns a retired path (routes._meta_for_doctor,
`without_retired_edit_changes`).
"""

from __future__ import annotations

from typing import Any

RETIRED_PLAN_FIELDS: tuple[str, ...] = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)

_RETIRED = frozenset(RETIRED_PLAN_FIELDS)

# A plan approved before 2026-10-01 also carries its compiled home-monitoring
# rules inside the server's approval record (`plan_writer.DELIVERY_APPROVAL_KEY`,
# signed with the content). The stored record stays exactly as signed, so the
# delivery guard can still verify it; a read serves it without them.
_APPROVAL_RECORD = "__delivery_approval"
_RETIRED_APPROVAL_KEYS = frozenset({"monitoring", "monitoring_schema_version"})


def is_retired_path(path: Any) -> bool:
    """True for a dotted plan path inside a retired section (`emergency_action`,
    `monitoring_parameters.0.max_value`)."""
    return str(path or "").split(".", 1)[0] in _RETIRED


def _not_about_a_retired_path(rows: Any, field: str) -> Any:
    if not isinstance(rows, list):
        return rows
    return [row for row in rows if not (isinstance(row, dict) and is_retired_path(row.get(field)))]


def _omissions_without_retired(rows: Any) -> Any:
    """Omission rows minus those about a retired section only.

    Identity is structural, never the localized label: `section_keys` when the
    row has them (a row naming a retired and a current section keeps the
    current one), otherwise a legacy row whose `section` is the key itself.
    """
    if not isinstance(rows, list):
        return rows
    kept: list[Any] = []
    for row in rows:
        if isinstance(row, dict):
            keys = row.get("section_keys")
            if isinstance(keys, list) and keys:
                live = [key for key in keys if str(key) not in _RETIRED]
                if not live:
                    continue
                if len(live) != len(keys):
                    row = {**row, "section_keys": live}
            elif str(row.get("section") or "").strip() in _RETIRED:
                continue
        kept.append(row)
    return kept


def _strip_plan(body: dict[str, Any]) -> dict[str, Any]:
    out = {key: value for key, value in body.items() if key not in _RETIRED}
    for field in ("findings", "claim_provenance"):
        if field in out:
            out[field] = _not_about_a_retired_path(out[field], "claim_path")
    if "omitted_sections" in out:
        out["omitted_sections"] = _omissions_without_retired(out["omitted_sections"])
    return out


def without_retired_edit_changes(history: Any) -> Any:
    """The doctor's change history without its changes to a retired section.

    Each revision still says who edited and when. A copy: the stored history is
    the server's attributed record and is never rewritten.
    """
    if not isinstance(history, list):
        return history
    out: list[Any] = []
    for entry in history:
        if isinstance(entry, dict) and isinstance(entry.get("changes"), list):
            entry = {**entry, "changes": _not_about_a_retired_path(entry["changes"], "path")}
        out.append(entry)
    return out


def without_retired_plan_fields(result: Any) -> Any:
    """A stored result without the retired sections. Anything else is returned unchanged.

    A copy: the caller's dict is never mutated. Covers the top-level plan keys,
    the legacy `rehabilitation_plan` wrapper some historical plan rows use, the
    monitoring rules a legacy approval record carries, and the finding,
    evidence and omission rows about a retired section.
    """
    if not isinstance(result, dict):
        return result
    out = _strip_plan(result)
    nested = out.get("rehabilitation_plan")
    if isinstance(nested, dict):
        out["rehabilitation_plan"] = _strip_plan(nested)
    approval = out.get(_APPROVAL_RECORD)
    if isinstance(approval, dict):
        out[_APPROVAL_RECORD] = {
            key: value for key, value in approval.items() if key not in _RETIRED_APPROVAL_KEYS
        }
    return out
