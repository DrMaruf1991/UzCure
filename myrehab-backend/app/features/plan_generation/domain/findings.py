"""Safety findings have identities, so a doctor's disposition can name one.

A generated plan carries ``safety_alerts`` as text pairs (alert, detail) with
no key. The review screen could list them and the approval could carry one
checkbox for all of them; nothing could record that THIS finding was
acknowledged, THAT one was answered by amending the plan, and a third stopped
the approval (design board, cycle-3 order item 5; final round "finding
dispositions need backend ids").

The id is content-derived, so it is stable across reads and across edits that
leave the finding unchanged, and it changes when the finding's words change,
which is exactly when a recorded disposition should stop applying. Computed
on read (a projection, like dose_applicability), never authored by the model.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

Disposition = Literal["acknowledged", "amended", "stopped"]
DISPOSITIONS: tuple[str, ...] = ("acknowledged", "amended", "stopped")


def finding_id(alert: Any, detail: Any) -> str:
    text = f"{str(alert or '').strip()}\n{str(detail or '').strip()}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def findings_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Every safety alert with its id, in plan order."""
    alerts = result.get("safety_alerts")
    if not isinstance(alerts, list):
        return []
    out: list[dict[str, Any]] = []
    for row in alerts:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "finding_id": finding_id(row.get("alert"), row.get("detail")),
                "alert": row.get("alert"),
                "detail": row.get("detail"),
            }
        )
    return out


def verification_findings_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    """C4 ``result.findings[]`` rows, identified by the id the server stored.

    Unlike safety alerts they are not re-derived here: the pipeline set the id
    (candidate_runner.c4_findings), and the doctor's screen sends it back.
    """
    rows = result.get("findings")
    if not isinstance(rows, list):
        return []
    return [
        {
            "finding_id": str(row["finding_id"]),
            "alert": row.get("code"),
            "detail": row.get("detail"),
        }
        for row in rows
        if isinstance(row, dict) and row.get("finding_id")
    ]


def annotate_findings(result: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with ``finding_id`` on every safety alert."""
    alerts = result.get("safety_alerts")
    if not isinstance(alerts, list):
        return result
    return {
        **result,
        "safety_alerts": [
            {**row, "finding_id": finding_id(row.get("alert"), row.get("detail"))}
            if isinstance(row, dict)
            else row
            for row in alerts
        ],
    }


class DispositionsIncomplete(ValueError):
    """Approval asked without a disposition for every finding, or with Stop."""


def reconcile_dispositions(
    result: dict[str, Any], given: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Validate the doctor's dispositions against the plan's findings.

    Every finding needs exactly one disposition; a disposition for a finding
    that is not in this plan is refused (it was set on a different revision);
    a finding marked ``stopped`` refuses approval by name — the doctor edits
    the plan or rejects it. Returns the record to store with the approval:
    the finding's words beside the decision, so an audit reads without the
    generated plan at hand.
    """
    findings = findings_of(result)
    # The clinician-draft policy permits evidence gaps in generated content.
    # Its signed artifact therefore requires decisions on verification findings
    # as well as safety alerts. Older policies retain their original contract.
    safety_ids = {f["finding_id"] for f in findings}
    verification = [
        f for f in verification_findings_of(result) if f["finding_id"] not in safety_ids
    ]
    by_id = {f["finding_id"]: f for f in [*findings, *verification]}
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    required = [*findings, *verification] if artifact.get("requires_verification_findings_review") is True else findings
    seen: dict[str, dict[str, Any]] = {}
    for d in given:
        fid = str(d.get("finding_id") or "")
        if fid not in by_id:
            raise DispositionsIncomplete(
                f"Disposition for a finding that is not in this plan ({fid or 'no id'}); reload and decide on the current findings."
            )
        if fid in seen:
            raise DispositionsIncomplete(
                f"More than one disposition was supplied for finding {fid}; submit exactly one decision per finding."
            )
        if d.get("disposition") not in DISPOSITIONS:
            raise DispositionsIncomplete(f"Unknown disposition for finding {fid}.")
        seen[fid] = d
    missing = [f for f in required if f["finding_id"] not in seen]
    if missing:
        names = "; ".join(str(f["alert"] or f["detail"] or f["finding_id"]) for f in missing)
        raise DispositionsIncomplete(f"These review findings have no disposition: {names}")
    stopped = [by_id[fid] for fid, d in seen.items() if d.get("disposition") == "stopped"]
    if stopped:
        names = "; ".join(str(f["alert"] or f["detail"] or f["finding_id"]) for f in stopped)
        raise DispositionsIncomplete(
            f"A finding is marked Stop, so this plan cannot be approved as it stands: {names}. Amend the plan or reject it."
        )
    return [
        {
            "finding_id": f["finding_id"],
            "alert": f["alert"],
            "detail": f["detail"],
            "disposition": seen[f["finding_id"]]["disposition"],
            "note": (str(seen[f["finding_id"]].get("note") or "").strip() or None),
        }
        for f in [*findings, *(v for v in verification if v["finding_id"] in seen)]
    ]
