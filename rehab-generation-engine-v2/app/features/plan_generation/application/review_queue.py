"""The doctor's decision list and the read-only review notes, as the server owns them.

The review screen counted the same plan four ways (23 ids, 16 groups, nav 11,
5 categories; audit A19) because each panel derived its own list from the raw
result. One projection builds every review record (`review_records`); it is
split ONCE (`split_review`) into what the doctor must decide
(`review.decision_queue`: a safety decision, or an item approval is refused
on) and what is shown but never decided (`review.notes`: editable content the
doctor edits in place and confirms by approving, and audit records). Every
count on the screen is derived from those two lists (`review.counts`).

UI-R9 (owner 2026-10-11, "you see how many unnecessary commands"): staging
stroke job bdd24020 projected 25 "tasks" of which one was a decision, because
the queue was "every review task": records, editable notes, the start date and
an "accept without video" question per exercise were all queue items, counted
as tasks, with actions. A missing video is never a task (media rule 2):
approval already closes an unanswered media question as approved without a
video (approval_use_case._answer_media_questions), so the question decided
nothing. Media state is `review.exercises[].media`, never a review record.

Whether an item blocks approval is never decided here. It is read from the
blockers `approval_readiness.approval_blockers` returns - the function the
approve route raises from - so an item blocks exactly when, and for exactly the
paths and finding ids for which, an Approve of this revision would be refused.

A projection over server records and codes: no clinical text is inspected,
nothing is inferred from words, no threshold is applied. Severity is the
server's `alert_severity` of the underlying record (alert_severity.py); a task
that is not an alert (a timeline confirmation, a draft, a start date, a media
question) has severity "none" and is ordered by whether it blocks.

EVERY ITEM STATES ITS GATE CLASS (`gate`, domain/review_gate; owner rule
2026-10-11, minimum safety layer): `safety_decision` (a genuine patient-safety
concern named in the case: the acute review, a Block interaction, a finding
graded HOLD/BLOCK), `editable_field` (content the doctor edits in place and
confirms by approving: the timeline, a draft exercise, a server disclosure, the
start date, a media question, an empty required section) or `record` (an audit
record shown, never a task). Findings are grouped by CONCERN, not by code: the
gate's records of the case's acute concern are the acute review's evidence and
are decided by it, once (staging hip 092c21f0 decided one concern five times).
Engine process states are never tasks: the self-check is engine telemetry and
is not in the queue; withheld source text is a disclosure line (`record`).
"""

from __future__ import annotations

from typing import Any

from app.features.plan_generation.application import alert_severity as sev
from app.features.plan_generation.application.approval_readiness import (
    CRITICAL_ACK_REQUIRED,
    Blocker,
)
from app.features.plan_generation.domain import review_gate as rg
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal as R

KINDS: tuple[str, ...] = (
    "acute_review",
    "critical_interaction",
    "safety_alert",
    "required_content",
    "finding_group",
    "timeline",
    "exercise_draft",
    "disclosure",
    "source_preparation",
    "start_date",
)
GATES: tuple[str, ...] = (rg.SAFETY_DECISION, rg.EDITABLE_FIELD, rg.RECORD)
_SEVERITY_RANK = {sev.CRITICAL: 0, sev.ATTENTION: 1, sev.NONE: 2}
_CONTENT_REASONS = (R.PLAN_INCOMPLETE, R.DRAFT_HAS_NO_PLAN, R.NO_EXERCISE, R.REQUIRED_SECTION_BLANK)
DISPOSITION_ACTIONS = ["acknowledged", "amended", "stopped"]
# What the doctor can do with a finding group, by its gate: decide a safety
# concern; edit the content an editable finding is about; nothing for a record.
_GROUP_ACTIONS = {rg.SAFETY_DECISION: DISPOSITION_ACTIONS, rg.EDITABLE_FIELD: ["edit"], rg.RECORD: []}


def _item(kind: str, key: str, **fields: Any) -> dict[str, Any]:
    item = {
        "id": f"{kind}:{key}",
        "kind": kind,
        "gate": rg.RECORD,
        "code": "",
        "severity": sev.NONE,
        "outcome": None,
        "blocks_approval": False,
        "blocking_reason": None,
        "targets": [],
        "finding_ids": [],
        "allowed_actions": [],
        "current_decision": None,
        "revision": 0,
        "details": {},
    }
    item.update(fields)
    return item


def _decision(record: dict, *keys: str) -> dict | None:
    """The doctor's recorded decision, machine values only (no note text)."""
    if not record:
        return None
    return {key: record[key] for key in keys if key in record} or None


_INVALIDATION_FIELDS = ("revision", "confirmed_revision", "reason", "path", "previous_finding_id", "finding_id")


def _invalidated(meta: dict, kind: str, decision: dict | None, *, path: str | None = None,
                 finding_ids: list[str] | None = None) -> list[dict]:
    """The server's record of this item's decisions an edit retired since its current one (P4).

    Machine values only (revision, reason, path, finding ids); the retired
    record's own text stays in `__meta.review_invalidations`.
    """
    after = int((decision or {}).get("revision") or -1) if decision else -1
    rows = []
    for row in meta.get("review_invalidations") or []:
        if not isinstance(row, dict) or row.get("kind") != kind:
            continue
        if path is not None and row.get("path") != path:
            continue
        if finding_ids is not None and row.get("finding_id") not in finding_ids:
            continue
        if int(row.get("revision") or 0) <= after:
            continue
        rows.append({key: row.get(key) for key in _INVALIDATION_FIELDS if key in row})
    return rows


class _Blocking:
    """Which reasons, paths and finding ids the readiness blockers name."""

    def __init__(self, blockers: list[Blocker]):
        self.by_reason = {b.reason: b for b in blockers}

    def reason(self, reason: str) -> bool:
        return reason in self.by_reason

    def names(self, reason: str, key: str, value: str) -> bool:
        blocker = self.by_reason.get(reason)
        return blocker is not None and value in (blocker.details.get(key) or [])


def review_records(result: Any, *, blockers: list[Blocker], revision: int) -> list[dict]:
    """Every review record of the stored `result`, ordered; `split_review` divides them."""
    from app.features.plan_generation.application import approval_use_case as gates
    from app.features.plan_generation.domain.findings import (
        findings_of,
        verification_findings_of,
    )
    from app.features.plan_generation.domain.retired_plan_fields import without_retired_plan_fields

    blocking = _Blocking(blockers)
    items: list[dict] = []
    # Content blockers (an empty phase goal, no exercise): the doctor edits.
    for reason in _CONTENT_REASONS:
        blocker = blocking.by_reason.get(reason.value)
        if blocker is not None:
            items.append(
                # An integrity gate (an empty required section, no exercise),
                # never weakened: the doctor writes the content.
                _item(
                    "required_content", reason.value, gate=rg.EDITABLE_FIELD, code=reason.value,
                    blocks_approval=True,
                    blocking_reason=reason.value, targets=list(blocker.details.get("paths") or []),
                    allowed_actions=["edit"], details=dict(blocker.details),
                )
            )
    if not isinstance(result, dict) or not result:
        return _ordered(items, revision)
    body = without_retired_plan_fields(result)
    meta = body.get("__meta") if isinstance(body.get("__meta"), dict) else {}
    recorded = {
        str(row.get("finding_id")): row
        for row in meta.get("finding_dispositions") or []
        if isinstance(row, dict)
    }

    rows = body.get("findings") if isinstance(body.get("findings"), list) else []
    known = {row["finding_id"] for row in verification_findings_of(body)}
    alert_ids = [str(row["finding_id"]) for row in findings_of(body)]
    finding_rows = [
        (index, row) for index, row in enumerate(rows)
        if isinstance(row, dict) and str(row.get("finding_id") or "") in known
        and str(row["finding_id"]) not in alert_ids
    ]

    # Acute review (ACUTE_ACTIVATION_REVIEW): the doctor permits activation or
    # rejects. It is THE decision on the case's safety concern: the gate's own
    # records of that concern (acute signals, the model's proposed hold, the
    # missing stability fact, the review state) are its evidence, listed in
    # `finding_ids`, and need no disposition of their own (review_gate).
    review = gates.safety_review_record(body)
    if str(review.get("state") or "") == gates.ACUTE_ACTIVATION_REVIEW:
        case_safety = [str(row["finding_id"]) for _, row in finding_rows if rg.decided_by_acute_review(row, body)]
        reason = R.ACUTE_REVIEW_UNDECIDED.value
        # A permission counts only while it is bound to the plan it permitted
        # (review_binding, P4); a retired or unbound one is no decision.
        acute = None if gates.acute_review_awaiting_doctor(body) else _decision(
            gates.acute_review_decision(body), "decision", "revision", "at"
        )
        items.append(
            _item(
                "acute_review", "safety_review", gate=rg.SAFETY_DECISION, code=gates.ACUTE_ACTIVATION_REVIEW,
                severity=sev._review_severity(review), outcome=str(review.get("gate_disposition") or "") or None,
                blocks_approval=blocking.reason(reason), blocking_reason=reason,
                targets=["__meta.artifact.safety_review"], finding_ids=case_safety,
                allowed_actions=["permit_activation", "reject"],
                current_decision=acute,
                details={
                    "concerns": [str(r.get("rule_id") or "") for r in review.get("concerns") or [] if isinstance(r, dict)],
                    "invalidated": _invalidated(meta, "acute_review", acute),
                },
            )
        )

    # A "Block"-severity drug interaction: one acknowledgement on the approval.
    interactions = body.get("drug_interactions") if isinstance(body.get("drug_interactions"), list) else []
    block_paths = [
        f"drug_interactions.{i}" for i, row in enumerate(interactions)
        if isinstance(row, dict) and str(row.get("severity") or "").strip().lower() == "block"
    ]
    if block_paths or gates._result_has_block_ddi(body):
        items.append(
            _item(
                "critical_interaction", "block", gate=rg.SAFETY_DECISION, code=CRITICAL_ACK_REQUIRED,
                severity=sev.CRITICAL,
                blocks_approval=blocking.reason(CRITICAL_ACK_REQUIRED), blocking_reason=CRITICAL_ACK_REQUIRED,
                targets=block_paths or ["drug_exercise_interaction_matrix"], allowed_actions=["acknowledge"],
            )
        )

    # Safety alerts are the plan's content, not tasks (minimum safety layer,
    # owner 2026-10-07): approving the plan confirms its safety section.
    missing = R.FINDING_DISPOSITION_MISSING.value

    def blocks(fid: str) -> bool:
        return blocking.names(missing, "finding_ids", fid)

    # Verification findings: ONE ITEM PER CONCERN (review_gate.finding_concern),
    # with every path and finding id it covers. A concern that another item
    # already is (the acute review, the timeline, the disclosures) is that
    # item, never a second task beside it.
    groups: dict[str, list[tuple[int, dict]]] = {}
    for index, row in finding_rows:
        if rg.decided_by_acute_review(row, body):
            continue
        groups.setdefault(rg.finding_concern(row), []).append((index, row))
    absorbed: dict[str, list[tuple[int, dict]]] = {
        concern: groups.pop(concern) for concern in (rg.TIMELINE_CONCERN, rg.DISCLOSURE_CONCERN) if concern in groups
    }
    for concern, members in groups.items():
        items.append(_finding_group(concern, members, recorded=recorded, meta=meta, blocks=blocks, plan=body))

    # Timeline the verifier did not accept: the doctor confirms or edits.
    timeline = gates.timeline_record(body)
    if str(timeline.get("state") or "") == gates.TIMELINE_AWAITING_DOCTOR:
        reason = R.TIMELINE_UNCONFIRMED.value
        paths = [str(p) for p in timeline.get("paths") or [] if str(p)] or [
            str(timeline.get("claim_path") or "plan_metadata.total_duration_weeks")
        ]
        confirmed = None if gates.timeline_awaiting_doctor(body) else _decision(
            gates.timeline_confirmation(body), "state", "revision", "at"
        )
        # An editable duration, confirmed by approving the plan (owner rule
        # 2026-10-11): never an approval blocker. Its findings are this item.
        records = absorbed.pop(rg.TIMELINE_CONCERN, [])
        items.append(
            _item(
                "timeline", "programme_length", gate=rg.EDITABLE_FIELD, code=gates.TIMELINE_AWAITING_DOCTOR,
                blocking_reason=reason, targets=paths,
                finding_ids=[str(row["finding_id"]) for _, row in records],
                allowed_actions=["edit"],
                current_decision=confirmed,
                details={"invalidated": _invalidated(meta, "timeline_confirmation", confirmed)},
            )
        )

    # Draft exercises: editable content the doctor confirms by approving the
    # plan, or edits, replaces or removes. Never an approval blocker.
    reason = R.EXERCISE_DRAFT_UNCONFIRMED.value
    confirmations = meta.get("exercise_confirmations") if isinstance(meta.get("exercise_confirmations"), dict) else {}
    awaiting_paths = set(gates.exercise_drafts_awaiting_doctor(body))
    for path, info in sorted(gates.exercise_drafts(body).items()):
        confirmed = None if path in awaiting_paths else _decision(
            confirmations.get(path) or {}, "exercise_id", "revision", "at"
        )
        items.append(
            _item(
                "exercise_draft", path, gate=rg.EDITABLE_FIELD, code=reason, blocking_reason=reason,
                targets=[path], allowed_actions=["edit", "replace", "remove"],
                current_decision=confirmed,
                details={
                    "registry_id": str(info.get("registry_id") or "") or None,
                    "invalidated": _invalidated(meta, "exercise_confirmation", confirmed, path=path),
                },
            )
        )

    # Server-stated disclosures: editable sentences, confirmed by approving.
    reason = R.DISCLOSURE_UNCONFIRMED.value
    pending = gates.disclosures_awaiting_doctor(body)
    record = meta.get("disclosure_confirmation") if isinstance(meta.get("disclosure_confirmation"), dict) else {}
    records = absorbed.pop(rg.DISCLOSURE_CONCERN, [])
    if pending or record or records:
        # While the sentences are unconfirmed, a stored record is not a
        # decision (one no longer bound to its sentences, P4).
        recorded_decision = None if pending else _decision(record, "state", "revision", "at")
        paths = list(pending or record.get("claim_paths") or gates._server_sentence_disclosures(body))
        items.append(
            _item(
                "disclosure", reason, gate=rg.EDITABLE_FIELD, code=reason, blocking_reason=reason,
                targets=paths, finding_ids=[str(row["finding_id"]) for _, row in records],
                allowed_actions=["edit"], current_decision=recorded_decision,
                details={"paths": paths,
                         "invalidated": _invalidated(meta, "disclosure_confirmation", recorded_decision)},
            )
        )

    # Source text withheld at the privacy boundary: a disclosure line the
    # doctor reads (a `record`), never a task. The self-check of the engine's
    # own output is engine telemetry (`__meta.self_check`): not in the queue.
    reason = R.SOURCE_PREPARATION_UNREVIEWED.value
    codes = gates.source_preparation_notice_codes(body)
    if codes:
        record = meta.get("source_preparation_review") if isinstance(meta.get("source_preparation_review"), dict) else {}
        items.append(
            _item(
                "source_preparation", reason, gate=rg.RECORD, code=reason, blocking_reason=reason,
                targets=["__meta.safety.source_preparation_notices"],
                current_decision=_decision(record, "state", "revision", "at"),
                details={"codes": codes},
            )
        )

    # A concern whose item this plan does not carry (a finding stored without
    # its artifact record) is still listed, as its own group.
    for concern, members in absorbed.items():
        items.append(_finding_group(concern, members, recorded=recorded, meta=meta, blocks=blocks, plan=body))

    # An undated plan starts on its approval date (PL-8): shown, editable, never a block.
    default = gates.start_date_default(body)
    if default is not None:
        items.append(
            _item(
                "start_date", "plan_metadata.start_date", gate=rg.EDITABLE_FIELD, code="START_DATE_DEFAULT",
                targets=["plan_metadata.start_date"], allowed_actions=["accept_default", "set_date"],
                details={"rule": default["rule"], "date": default["date"]},
            )
        )

    return _ordered(items, revision)


def _target(row: dict, index: int, paths: dict[str, str], plan: dict | None) -> str | None:
    """Where the screen sends the doctor for a finding: the CURRENT path of the
    plan row it is about (roots V5, 4.1; domain/plan_rows), none for a row the
    plan does not deliver (or whose place nothing proves), else its claim path."""
    from app.features.plan_generation.domain.plan_rows import row_target

    target = row_target(row, plan, paths)
    if target is not None:
        return target["path"]
    return str(row.get("claim_path") or f"findings.{index}")


def _finding_group(concern: str, members: list[tuple[int, dict]], *, recorded: dict, meta: dict, blocks,
                   plan: dict | None = None) -> dict:
    """One item for one concern's findings, gated by its strongest member."""
    from app.features.plan_generation.domain.plan_rows import occurrence_paths

    paths = occurrence_paths(plan)
    ids = [str(row["finding_id"]) for _, row in members]
    severities = [sev._finding_severity(row) for _, row in members]
    strongest = min(range(len(members)), key=lambda i: _SEVERITY_RANK[severities[i]])
    member_gates = {rg.finding_gate(row) for _, row in members}
    gate = next(g for g in GATES if g in member_gates)
    decided = {fid: recorded[fid].get("disposition") for fid in ids if fid in recorded}
    key = concern.split(":", 1)[1] if concern.startswith("code:") else concern
    return _item(
        "finding_group", key, gate=gate, code=str(members[strongest][1].get("code") or ""),
        severity=severities[strongest],
        outcome=str(members[strongest][1].get("outcome") or "") or None,
        blocks_approval=any(blocks(fid) for fid in ids),
        blocking_reason=R.FINDING_DISPOSITION_MISSING.value,
        targets=list(dict.fromkeys(t for t in (_target(row, i, paths, plan) for i, row in members) if t)),
        finding_ids=ids, allowed_actions=list(_GROUP_ACTIONS[gate]),
        current_decision={"dispositions": decided} if len(decided) == len(ids) else None,
        details={
            "concern": concern,
            "codes": list(dict.fromkeys(str(row.get("code") or "") for _, row in members)),
            "finding_paths": [f"findings.{i}" for i, _ in members],
            # Findings re-identified because the item they are about changed (P4).
            "invalidated": _invalidated(meta, "finding_disposition", None, finding_ids=ids),
        },
    )


def _position(alerts: Any, fid: str, fallback: int) -> int:
    from app.features.plan_generation.domain.findings import safety_alert_ids

    ids = safety_alert_ids(alerts)
    return ids.index(fid) if fid in ids else fallback


def _ordered(items: list[dict], revision: int) -> list[dict]:
    for item in items:
        item["revision"] = revision
        # The reason is named only on an item that blocks: a finding no
        # approval requires a decision on is optional, not "blocked by" one.
        if not item["blocks_approval"]:
            item["blocking_reason"] = None
    # A finding group about the paths another task already covers (the
    # timeline findings beside the timeline confirmation) names that task:
    # one root, two server records, never presented as unrelated work.
    for item in items:
        if item["kind"] != "finding_group":
            continue
        targets = set(item["targets"])
        item["details"]["related_items"] = [
            other["id"] for other in items
            if other is not item and other["kind"] != "finding_group" and targets & set(other["targets"])
        ]
    kind_rank = {kind: i for i, kind in enumerate(KINDS)}
    return [
        item
        for _, item in sorted(
            enumerate(items),
            key=lambda pair: (
                not pair[1]["blocks_approval"],
                _SEVERITY_RANK[pair[1]["severity"]],
                kind_rank[pair[1]["kind"]],
                pair[0],
            ),
        )
    ]


def is_decision(item: dict) -> bool:
    """A decision: a patient-safety concern the doctor decides, or an item approval is refused on."""
    return item["gate"] == rg.SAFETY_DECISION or bool(item["blocks_approval"])


def split_review(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """(decision_queue, notes): the one division of the review records."""
    return [i for i in items if is_decision(i)], [i for i in items if not is_decision(i)]


NOTE_GATES: tuple[str, ...] = (rg.EDITABLE_FIELD, rg.RECORD)


def queue_counts(decisions: list[dict], notes: list[dict]) -> dict[str, Any]:
    """Every number the screen shows: the decisions, and how many notes there are."""
    by_kind = {kind: 0 for kind in KINDS}
    by_severity = {sev.CRITICAL: 0, sev.ATTENTION: 0, sev.NONE: 0}
    by_gate = {gate: 0 for gate in GATES}
    for item in decisions:
        by_kind[item["kind"]] += 1
        by_severity[item["severity"]] += 1
        by_gate[item["gate"]] += 1
    return {
        "total": len(decisions),
        "blocking": sum(1 for item in decisions if item["blocks_approval"]),
        "decided": sum(1 for item in decisions if item["current_decision"] is not None),
        "by_severity": by_severity,
        "by_kind": by_kind,
        "by_gate": by_gate,
        "notes": len(notes),
        "notes_by_gate": {gate: sum(1 for item in notes if item["gate"] == gate) for gate in NOTE_GATES},
    }
