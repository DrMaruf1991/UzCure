"""External evidence that could not be read is an explicit evidence GAP, never a stopped plan.

THE INVARIANT. An external evidence source (PubMed, the openFDA regulatory
labels, PubMed's current publication types) is a per-question input, not a
whole-job dependency. When it is refused (permission_required), unreachable
(source_unavailable) or does not answer inside the evidence window (timeout):

* the plan is generated from everything that IS available (the full case,
  the internal registry, every other source);
* each missing safety domain is recorded here as a structured gap - domain,
  source, reason code, affected medications or items, and
  `clinician_verification_required` - on the signed artifact, on the delivered
  plan (`GeneratedPlan.evidence_gaps`) and in the evidence ledger;
* Call 2 and Call 3 receive the gaps (`model_view`), so content that would rest
  on the missing evidence is limited, never invented - inside the same three
  calls;
* each gap is a Doctor Attention finding that requires the doctor's recorded
  decision before approval (EVIDENCE_GAP_FINDINGS ->
  requires_verification_findings_review -> findings.reconcile_dispositions);
* a permission refusal is decided at once (it is a decision, not an outage)
  and the operator is alerted with the refusal's diagnostic codes.

NOTHING CLINICAL IS WRITTEN HERE. The functions read retrieval audit rows and
emit codes, ids and the case's own item names. The doctor-facing sentence is
reviewed static copy in review_localization (en / ru / uz / uz-cyrl).

Whole-job causes are NOT gaps: a database outage, a lost worker claim, a
missing server-owned context remain whole-job failures. A dispatched provider
failure produces a technical draft without another paid attempt.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence

# The finding the doctor decides on, one per gap (EVIDENCE_GAP_FINDINGS).
EXTERNAL_EVIDENCE_GAP = "external_evidence_gap"
# The audit row a question-level gap is recorded as (checkpointed with the
# question, so a resumed attempt replays the identical gap and the identical
# Call 2 request: no stage is bought twice).
SOURCE_GAP_AUDIT = "evidence_source_gap"

PERMISSION_REQUIRED = "permission_required"
SOURCE_UNAVAILABLE = "source_unavailable"
TIMEOUT = "timeout"
GAP_REASONS: tuple[str, ...] = (PERMISSION_REQUIRED, SOURCE_UNAVAILABLE, TIMEOUT)

# Source ids as the adapters record them (codes, never prose).
PUBMED = "pubmed"
OPENFDA_LABEL = "openfda_drug_label"
PUBMED_PUBLICATION_TYPES = "pubmed_publication_types"

# A label lookup outcome that is a gap in reading, by reason. `empty` (no
# label exists for the name) is an answer; `not_requested_over_bound` is the
# per-question bound, disclosed by safety_domains.label_lookup_findings.
_LABEL_GAP_OUTCOMES = {PERMISSION_REQUIRED: PERMISSION_REQUIRED, "failed": SOURCE_UNAVAILABLE}

# Gap domain for a source-currency check that is not a clinical domain.
RETRACTION_STATUS_DOMAIN = "retraction_status"


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split())


def is_source_refusal(exc: BaseException | None) -> bool:
    """The source's own grant decision refused the use (SourceUseRefused)."""
    from app.features.plan_generation.infrastructure.source_permission_repo import SourceUseRefused

    return isinstance(exc, SourceUseRefused)


def classify_source_failure(exc: BaseException | None) -> dict[str, Any] | None:
    """The gap an external-evidence failure is, or None when it is whole-job.

    * SourceUseRefused -> permission_required, with the refusal's codes;
    * EvidenceSourceUnreachable (the source answered with an outage after its
      own bounded retries) -> source_unavailable;
    * anything whose cause chain is a database outage, a lost claim, a missing
      context or any other PermissionAuthorityError -> None: the job's hold.
    """
    from app.core.db_retry import is_db_outage
    from app.features.plan_generation.application.technical_failure import permission_diagnostic
    from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable

    if exc is None or is_db_outage(exc):
        return None
    if is_source_refusal(exc):
        diagnostic = permission_diagnostic(exc) or {}
        dataset = str(diagnostic.get("source") or "")
        return {
            "reason": PERMISSION_REQUIRED,
            "source": _source_id(dataset),
            "source_dataset": dataset or None,
            "permission": diagnostic,
        }
    if isinstance(exc, EvidenceSourceUnreachable):
        return {"reason": SOURCE_UNAVAILABLE, "source": PUBMED, "source_dataset": None, "permission": None}
    return None


def _source_id(dataset: str) -> str:
    """`openfda/drug-label-search` -> the adapter's source id."""
    head = dataset.partition("/")[0]
    if head == "openfda":
        return OPENFDA_LABEL
    if dataset == "pubmed/eutils-publication-types":
        return PUBMED_PUBLICATION_TYPES
    return head or "unknown"


def source_gap_row(query: Any, failure: Mapping[str, Any], *, stage: str) -> dict[str, Any]:
    """The audit row of one question whose external source could not be read."""
    return {
        "kind": SOURCE_GAP_AUDIT,
        "query_id": str(getattr(query, "query_id", "") or ""),
        "domain": str(getattr(query, "safety_domain", "") or getattr(query, "domain", "") or ""),
        "drugs": [_norm(d) for d in getattr(query, "drugs", ()) or () if _norm(d)],
        "subject": " — ".join(
            _norm(getattr(query, key, "")) for key in ("intervention", "condition") if _norm(getattr(query, key, ""))
        ),
        "source": str(failure.get("source") or "unknown"),
        "source_dataset": failure.get("source_dataset"),
        "reason": str(failure["reason"]),
        "outcome": str(failure["reason"]),
        "permission": failure.get("permission"),
        "stage": stage,
        "physical_request": False,
    }


def gap_id(gap: Mapping[str, Any]) -> str:
    material = json.dumps(
        [gap.get("source"), gap.get("reason"), gap.get("scope"), gap.get("domain"), gap.get("query_id"),
         sorted(gap.get("affected_items") or [])],
        ensure_ascii=False, separators=(",", ":"),
    )
    return "evidence_gap:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def _query_of(row: Mapping[str, Any]) -> Mapping[str, Any]:
    query = row.get("query")
    return query if isinstance(query, Mapping) else {}


def evidence_gaps(
    audit_rows: Iterable[Mapping[str, Any]] | None,
    *,
    planned: Sequence[Mapping[str, Any]] = (),
    timed_out_ids: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Every external-evidence gap of this run, canonical and deterministic.

    Read from the retrieval audit (so a checkpoint replay reproduces it) and
    the questions the evidence window cancelled. One gap per (question, source,
    reason); a later successful read of the same medicine's label at the same
    source reconciles a label gap.
    """
    rows = [row for row in audit_rows or [] if isinstance(row, Mapping)]
    gaps: dict[tuple, dict[str, Any]] = {}

    def add(*, query_id, domain, source, reason, items, kind, scope, dataset=None, permission=None):
        items = list(dict.fromkeys(i for i in (_norm(v) for v in items) if i))
        key = (query_id, source, reason, scope)
        gap = gaps.get(key)
        if gap is None:
            gaps[key] = {
                "query_id": query_id, "domain": domain or "evidence", "source": source,
                "source_dataset": dataset, "reason": reason, "scope": scope, "affected_kind": kind,
                "affected_items": items, "clinician_verification_required": True,
                **({"permission": dict(permission)} if permission else {}),
            }
        else:
            gap["affected_items"] = list(dict.fromkeys([*gap["affected_items"], *items]))

    # 1. A question whose source could not be read at all.
    for row in rows:
        if row.get("kind") != SOURCE_GAP_AUDIT or row.get("reason") not in GAP_REASONS:
            continue
        drugs = list(row.get("drugs") or [])
        add(query_id=str(row.get("query_id") or ""), domain=str(row.get("domain") or ""),
            source=str(row.get("source") or "unknown"), reason=str(row["reason"]),
            items=drugs or [row.get("subject")], kind="medication" if drugs else "question",
            scope="question", dataset=row.get("source_dataset"), permission=row.get("permission"))

    # 2. A medicine's regulatory label that was refused or unreachable.
    def label_identity(row, name):
        return (str(row.get("source") or OPENFDA_LABEL), _norm(name).casefold())

    labels = [row for row in rows if row.get("kind") == "drug_label_lookup"]
    read = {label_identity(row, row.get("generic_name")) for row in labels
            if row.get("outcome") == "returned" and row.get("generic_name")}
    for row in labels:
        reason = _LABEL_GAP_OUTCOMES.get(str(row.get("outcome") or ""))
        if reason is None:
            continue
        query = _query_of(row)
        names = [row.get("generic_name")] if row.get("generic_name") else list(query.get("drugs") or [])
        names = [n for n in names if _norm(n) and label_identity(row, n) not in read]
        if not names:
            continue
        add(query_id=str(row.get("query_id") or query.get("query_id") or ""),
            domain=str(query.get("safety_domain") or query.get("domain") or ""),
            source=str(row.get("source") or OPENFDA_LABEL), reason=reason, items=names,
            kind="medication", scope="label", dataset=row.get("source_dataset"),
            permission=row.get("permission"))

    # 3. The current-publication-type (retraction) check refused for some sources.
    for row in rows:
        if row.get("kind") != "pubmed_retraction_refresh" or row.get("outcome") != PERMISSION_REQUIRED:
            continue
        add(query_id=str(row.get("query_id") or ""), domain=RETRACTION_STATUS_DOMAIN,
            source=PUBMED_PUBLICATION_TYPES, reason=PERMISSION_REQUIRED,
            items=[str(p) for p in row.get("pmids") or []], kind="source_record",
            scope="source_record", dataset=row.get("source_dataset"), permission=row.get("permission"))

    # 4. A question the evidence window cancelled before its sources answered.
    by_id = {str(q.get("query_id") or ""): q for q in planned if isinstance(q, Mapping)}
    for query_id in dict.fromkeys(str(i) for i in timed_out_ids if str(i)):
        query = by_id.get(query_id, {})
        drugs = [_norm(d) for d in query.get("drugs") or [] if _norm(d)]
        subject = " — ".join(_norm(query.get(k)) for k in ("intervention", "condition") if _norm(query.get(k)))
        add(query_id=query_id, domain=str(query.get("safety_domain") or query.get("domain") or ""),
            source=PUBMED, reason=TIMEOUT, items=drugs or [subject],
            kind="medication" if drugs else "question", scope="question")

    out = []
    for gap in gaps.values():
        if not gap["affected_items"]:
            gap["affected_items"] = [gap["query_id"] or gap["domain"]]
        out.append({"gap_id": gap_id(gap), **gap})
    return sorted(out, key=lambda g: (GAP_REASONS.index(g["reason"]), g["source"], g["query_id"], g["gap_id"]))


def gap_query_ids(gaps: Iterable[Mapping[str, Any]]) -> set[str]:
    """Questions answered by no source because of a gap (never 'searched, nothing passed')."""
    return {str(g.get("query_id")) for g in gaps if g.get("query_id") and g.get("scope") == "question"
            and g.get("reason") != TIMEOUT}


def gap_findings(gaps: Iterable[Mapping[str, Any]], *, already: Iterable[str] = ()) -> list[dict[str, Any]]:
    """One Doctor Attention finding per gap; its path is the gap's id.

    The detail is localized by review_localization from the structured fields
    (domain, source, reason); the subject is the affected items, the case's own
    medicine names or the question's own words.
    """
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    seen = set(already)
    out = []
    for gap in gaps:
        if gap["gap_id"] in seen:
            continue
        seen.add(gap["gap_id"])
        out.append({
            "kind": EXTERNAL_EVIDENCE_GAP,
            "outcome": "DOCTOR_ATTENTION",
            "detail": (
                f"External evidence was not retrieved ({gap['reason']}) from source {gap['source']} "
                f"for the {gap['domain']} domain; the plan was generated without it. "
                "Clinician must verify before release."
            ),
            "paths": [gap["gap_id"]],
            "subjects": {gap["gap_id"]: {
                "text": ", ".join(gap["affected_items"])[:SUBJECT_MAX_CHARS], "source": "evidence"}},
            "gap": {key: gap[key] for key in ("domain", "source", "reason")},
        })
    return out


def model_view(gaps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What Call 2 and Call 3 read: which evidence is missing (no operator codes)."""
    return [
        {"domain": g["domain"], "source": g["source"], "reason": g["reason"],
         "query_id": g["query_id"], "affected_items": list(g["affected_items"])}
        for g in gaps
    ]


def alert_operator(gaps: Iterable[Mapping[str, Any]], *, job_id: Any = None) -> list[str]:
    """One operator alert per (source, reason): the permission's codes ride on it."""
    from .operator_alert import operator_alert

    lines = []
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for gap in gaps:
        grouped.setdefault((gap["source"], gap["reason"]), []).append(gap)
    for (source, reason), rows in sorted(grouped.items()):
        permission = next((g.get("permission") for g in rows if g.get("permission")), None) or {}
        lines.append(operator_alert(
            "EXTERNAL_EVIDENCE_DEGRADED",
            job_id=str(job_id) if job_id else None,
            source=source,
            reason=reason,
            gaps=len(rows),
            dataset=str(permission.get("source") or next((g.get("source_dataset") for g in rows
                                                            if g.get("source_dataset")), "") or "-"),
            refused_at=str(permission.get("refused_at") or "-"),
            reasons=tuple(permission.get("reasons") or ()),
        ))
    return lines


def ledger_view(gaps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The audit row's record of each gap (codes and the case's item names)."""
    return [
        {key: g.get(key) for key in ("gap_id", "domain", "source", "source_dataset", "reason", "scope",
                                      "query_id", "affected_kind", "affected_items",
                                      "clinician_verification_required", "permission")}
        for g in gaps
    ]
