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



# The server's record of review decisions an edit retired
# (application/review_binding.py). A finding's row there names the id the
# doctor's disposition used before the item changed, and the id that replaced it.
REVIEW_INVALIDATIONS = "review_invalidations"
FINDING_DISPOSITION = "finding_disposition"


def retired_finding_ids(result: dict[str, Any] | None) -> dict[str, str | None]:
    """Finding ids an edit retired because their subject changed, each with its successor (or None)."""
    meta = (result or {}).get("__meta") if isinstance(result, dict) else None
    rows = meta.get(REVIEW_INVALIDATIONS) if isinstance(meta, dict) else None
    retired: dict[str, str | None] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("kind") == FINDING_DISPOSITION and row.get("previous_finding_id"):
            retired[str(row["previous_finding_id"])] = str(row.get("finding_id") or "") or None
    return retired


def finding_id(alert: Any, detail: Any, occurrence: int = 1) -> str:
    """The id of the ``occurrence``-th alert with these words (1-based).

    The first occurrence keeps the id the words alone give, so every id issued
    before C8-8 still names the same row. A repeat of the same words is a
    separate row the doctor decides on separately, so it gets its own id; the
    same words used to share one, and a disposition per row was refused as a
    duplicate while one disposition silently answered both.
    """
    text = f"{str(alert or '').strip()}\n{str(detail or '').strip()}"
    if occurrence > 1:
        text += f"\n#{occurrence}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def safety_alert_ids(alerts: Any) -> list[str | None]:
    """The id of each row of ``safety_alerts``, by position (None for a non-row).

    Identical rows are numbered in plan order, so the ids are distinct and
    stable across reads, and an edit that keeps a row's words and its order
    among identical rows keeps its id.
    """
    seen: dict[str, int] = {}
    ids: list[str | None] = []
    for row in alerts if isinstance(alerts, list) else []:
        if not isinstance(row, dict):
            ids.append(None)
            continue
        base = finding_id(row.get("alert"), row.get("detail"))
        seen[base] = seen.get(base, 0) + 1
        ids.append(finding_id(row.get("alert"), row.get("detail"), seen[base]))
    return ids


def findings_of(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Every safety alert with its id, in plan order."""
    alerts = result.get("safety_alerts")
    if not isinstance(alerts, list):
        return []
    out: list[dict[str, Any]] = []
    for row, fid in zip(alerts, safety_alert_ids(alerts)):
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "finding_id": fid,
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


def _placed(row: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    from app.features.plan_generation.domain.plan_rows import row_path

    placed = {**row, "row": target}
    claim = row_path(row.get("claim_path"))
    if claim is not None and ".exercises." in claim:
        placed["exercise"] = target
    return placed


def annotate_findings(result: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with ``finding_id`` on every safety alert, and on every
    verification finding about a plan row the row's current address:
    ``row = {occurrence_id, path, delivered}`` (roots V5, 4.1; domain/plan_rows;
    a projection on read, so it follows pruning and the doctor's edits). A
    finding about an exercise also carries the same answer as ``exercise``
    (plan-review/1.1.0 readers)."""
    from app.features.plan_generation.domain.plan_rows import occurrence_paths, row_target

    out = result
    alerts = result.get("safety_alerts")
    if isinstance(alerts, list):
        out = {
            **out,
            "safety_alerts": [
                {**row, "finding_id": fid} if isinstance(row, dict) else row
                for row, fid in zip(alerts, safety_alert_ids(alerts))
            ],
        }
    rows = result.get("findings")
    if isinstance(rows, list):
        paths = occurrence_paths(result)
        targets = [row_target(row, result, paths) if isinstance(row, dict) else None for row in rows]
        if any(target is not None for target in targets):
            out = {
                **out,
                "findings": [
                    _placed(row, target) if target is not None else row
                    for row, target in zip(rows, targets)
                ],
            }
    return out


class DispositionsIncomplete(ValueError):
    """Approval asked without a disposition for every finding, or with Stop.

    `reason` is the ApprovalRefusal value approval answers with and
    `finding_ids` the findings it names (v2-api-contract gap 2).
    """

    def __init__(self, message: str, *, reason: str, finding_ids: list[str]):
        super().__init__(message)
        self.reason = reason
        self.finding_ids = list(finding_ids)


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
    from app.features.plan_generation.domain.review_gate import needs_decision

    safety_ids = {f["finding_id"] for f in findings}
    verification = [
        f for f in verification_findings_of(result) if f["finding_id"] not in safety_ids
    ]
    by_id = {f["finding_id"]: f for f in [*findings, *verification]}
    # A disposition naming a finding whose subject an edit changed was made on
    # content that is no longer in the plan: it decides nothing (P4).
    retired = retired_finding_ids(result)
    stale: list[str] = []
    # MINIMUM SAFETY LAYER (owner, 2026-10-07 / 2026-10-11): ONE predicate
    # (domain/review_gate.needs_decision) says which findings need a decision:
    # a genuine patient-safety concern (graded HOLD/BLOCK, or an acute signal),
    # one decision per concern; the case-safety concern of a plan under acute
    # activation review is decided by that review. The plan-level flag
    # `requires_verification_findings_review` is no longer read: any evidence
    # gap set it and it made every finding - PROCEED bookkeeping included - a
    # required decision (staging hip 092c21f0: 32 of 36 required findings were
    # graded PROCEED / DOCTOR_ATTENTION / ungraded by the engine itself). The
    # plan's safety alerts are its content, confirmed by approving the plan; a
    # decision on any finding is accepted, never required unless the predicate
    # says so.
    rows = {
        str(row["finding_id"]): row
        for row in (result.get("findings") if isinstance(result.get("findings"), list) else [])
        if isinstance(row, dict) and row.get("finding_id")
    }
    required = [f for f in verification if needs_decision(rows[f["finding_id"]], result)]
    seen: dict[str, dict[str, Any]] = {}
    for d in given:
        fid = str(d.get("finding_id") or "")
        if fid not in by_id and fid in retired:
            stale.append(fid)
            continue
        if fid not in by_id:
            raise DispositionsIncomplete(
                f"Disposition for a finding that is not in this plan ({fid or 'no id'}); reload and decide on the current findings.",
                reason="FINDING_DISPOSITION_UNKNOWN_FINDING",
                finding_ids=[fid],
            )
        if fid in seen:
            raise DispositionsIncomplete(
                f"More than one disposition was supplied for finding {fid}; submit exactly one decision per finding.",
                reason="FINDING_DISPOSITION_DUPLICATE",
                finding_ids=[fid],
            )
        if d.get("disposition") not in DISPOSITIONS:
            raise DispositionsIncomplete(
                f"Unknown disposition for finding {fid}.",
                reason="FINDING_DISPOSITION_INVALID",
                finding_ids=[fid],
            )
        seen[fid] = d
    missing = [f for f in required if f["finding_id"] not in seen]
    if stale:
        # The finding now in a stale disposition's place (followed through
        # later edits) needs its own decision, required or not: a decision on
        # old content, Stop included, never carries over and is never dropped
        # unanswered.
        successors = []
        for fid in stale:
            current, hops = retired.get(fid), 0
            while current and current not in by_id and current in retired and hops < 64:
                current, hops = retired[current], hops + 1
            if current and current in by_id and current not in seen:
                successors.append(current)
        undecided = list(dict.fromkeys([*(f["finding_id"] for f in missing), *successors]))
        if undecided:
            names = "; ".join(str(by_id[fid]["alert"] or by_id[fid]["detail"] or fid) for fid in undecided)
            raise DispositionsIncomplete(
                "A disposition was made before the content it was about changed; decide again on: " + names,
                reason="FINDING_DISPOSITION_INVALIDATED",
                finding_ids=undecided,
            )
    if missing:
        names = "; ".join(str(f["alert"] or f["detail"] or f["finding_id"]) for f in missing)
        raise DispositionsIncomplete(
            f"These review findings have no disposition: {names}",
            reason="FINDING_DISPOSITION_MISSING",
            finding_ids=[f["finding_id"] for f in missing],
        )
    stopped = [by_id[fid] for fid, d in seen.items() if d.get("disposition") == "stopped"]
    if stopped:
        names = "; ".join(str(f["alert"] or f["detail"] or f["finding_id"]) for f in stopped)
        raise DispositionsIncomplete(
            f"A finding is marked Stop, so this plan cannot be approved as it stands: {names}. Amend the plan or reject it.",
            reason="FINDING_STOPPED",
            finding_ids=[f["finding_id"] for f in stopped],
        )
    return [
        {
            "finding_id": f["finding_id"],
            "alert": f["alert"],
            "detail": f["detail"],
            "disposition": seen[f["finding_id"]]["disposition"],
            "note": (str(seen[f["finding_id"]].get("note") or "").strip() or None),
        }
        # The decisions given, in plan order: a safety alert's is optional.
        for f in [*findings, *verification]
        if f["finding_id"] in seen
    ]
