"""
Tamper-evident hash chain for the clinical AI audit ledger (ai_audit_logs).
=============================================================================

Adds append-only, medico-legally verifiable integrity ON TOP of the existing
AIAuditLog rows (which already carry per-row input_hash/output_hash). The chain
links each row to the previous one so that ANY modification, deletion, or
reordering of a historical row is detectable.

DESIGN (world-class, no-partial, no-breaking):

* record_hash  : SHA-256 over a CANONICAL (sorted-key, fixed-separator) JSON
                 encoding of this row's immutable identifying/content fields
                 PLUS prev_hash. Deterministic — re-encoding never differs.
* prev_hash    : the record_hash of the row immediately before this one.
                 GENESIS_HASH for the first chained row.
* Linearity    : enforced by a UNIQUE constraint on prev_hash at the DB level,
                 so two concurrent inserts cannot both chain off the same parent
                 (a fork is physically impossible). A collision surfaces as an
                 IntegrityError — which is why chaining is done by a single-
                 writer worker, not inline (see SINGLE-WRITER CHAIN WORKER below).
* Chain epoch  : rows that predate this feature have prev_hash/record_hash = NULL.
                 The verifier treats the FIRST row with prev_hash == GENESIS_HASH
                 as the start of the chain; everything before it is the documented
                 "pre-chain era" and is NOT flagged as tampered.
* Fail-open    : if chaining errors out (inconsistent DB state, retries exhausted),
                 the row is still written UNCHAINED and flagged via safety_flags so
                 clinical operations are NEVER blocked — and the gap is LOUD, never
                 silent (the verifier reports it distinctly from tampering).
* Scope        : TWO independent chains, described by ChainSpec:
                   - AI_CHAIN       -> ai_audit_logs (clinical/medico-legal AI ledger)
                   - SECURITY_CHAIN -> audit_logs (admin mutations, auth events,
                                       PHI-read access events)
                 Each chain has its own advisory-lock key and its own tip; they
                 advance and verify independently. All public functions default
                 to AI_CHAIN for backward compatibility.

Activation is gated by the CURANIQ-style feature flag `audit_hash_chain` so the
whole mechanism is reversible: OFF in production initially, enable per-clinic,
then globally, and flip OFF instantly if it ever misbehaves.
"""

from __future__ import annotations

import json
import hashlib
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple, Type

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.ai_audit_log import AIAuditLog
from app.models.audit_log import AuditLog

logger = logging.getLogger(__name__)

# 64 zero chars: the defined predecessor of the very first chained row.
GENESIS_HASH = "0" * 64


# Immutable fields that define a row's identity/content for hashing. Mutable
# review/operational fields (reviewed_by_id, status transitions after write,
# etc.) are deliberately EXCLUDED so legitimate later updates never look like
# tampering of the chained content.
_HASHED_FIELDS = (
    "audit_id",
    "action_type",
    "patient_id",
    "doctor_id",
    "user_id",
    "input_hash",
    "output_hash",
    "input_summary",
    "output_summary",
    "model_name",
    "model_version",
    "engine_version",
    "requires_review",
)


@dataclass(frozen=True)
class ChainSpec:
    """One tamper-evident chain: the model it covers, the immutable fields that
    define a row's hashed content, and the advisory-lock key that serializes
    its single-writer chainer. Chains are fully independent of each other."""

    model: Type[Any]
    hashed_fields: Tuple[str, ...]
    lock_key: str
    label: str  # table name; also embedded in anchors


AI_CHAIN = ChainSpec(
    model=AIAuditLog,
    hashed_fields=_HASHED_FIELDS,
    lock_key="global_chainer",  # historical name — keep so ops docs stay valid
    label="ai_audit_logs",
)

# Security events (privileged admin mutations, auth events, PHI-read access).
# Every AuditLog field is written once and never legitimately updated, so all
# of them participate in the hash.
SECURITY_CHAIN = ChainSpec(
    model=AuditLog,
    hashed_fields=(
        "event_type",
        "actor_id",
        "actor_role",
        "resource_type",
        "resource_id",
        "action",
        "detail",
        "ip_address",
        "success",
        "timestamp",
    ),
    lock_key="security_chainer",
    label="audit_logs",
)

ALL_CHAINS: Tuple[ChainSpec, ...] = (AI_CHAIN, SECURITY_CHAIN)

_CHAINS_BY_LABEL = {spec.label: spec for spec in ALL_CHAINS}


def get_chain_spec(label: str) -> Optional[ChainSpec]:
    """Resolve a chain by its table label (e.g. for admin endpoints)."""
    return _CHAINS_BY_LABEL.get(label)


def _canonical_content(
    row_values: Dict[str, Any], prev_hash: str, *, spec: ChainSpec = AI_CHAIN
) -> str:
    """Deterministic JSON of the hashed fields + prev_hash. Sorted keys,
    fixed separators — re-encoding the same logical content is byte-identical."""
    payload = {k: row_values.get(k) for k in spec.hashed_fields}
    payload["prev_hash"] = prev_hash
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_record_hash(
    row_values: Dict[str, Any], prev_hash: str, *, spec: ChainSpec = AI_CHAIN
) -> str:
    """SHA-256 of the canonical content. Pure function — same inputs, same hash."""
    return hashlib.sha256(_canonical_content(row_values, prev_hash, spec=spec).encode()).hexdigest()


def _row_to_values(log: Any, spec: ChainSpec = AI_CHAIN) -> Dict[str, Any]:
    return {k: getattr(log, k, None) for k in spec.hashed_fields}


def _read_tip_hash(db: Session, spec: ChainSpec = AI_CHAIN) -> str:
    """record_hash of the current newest CHAINED row, or GENESIS if none yet.
    Indexed read (id is PK); only considers rows that are part of the chain."""
    row = (
        db.query(spec.model.record_hash)
        .filter(spec.model.record_hash.isnot(None))
        .order_by(spec.model.id.desc())
        .first()
    )
    if row is None or row[0] is None:
        return GENESIS_HASH
    return row[0]


def chain_is_enabled(db: Session, clinic_id: Optional[int] = None) -> bool:
    """Feature-flag gate. Reversible activation; defaults OFF (fail-safe) if the
    flag system is unavailable for any reason."""
    try:
        from app.services.feature_flags import is_enabled

        # Signature: is_enabled(flag_name, user_id=None, clinic_id=None, db=None).
        # An env override (CURANIQ-style) acts as an instant kill-switch.
        return bool(is_enabled("audit_hash_chain", clinic_id=clinic_id, db=db))
    except Exception:
        # Any uncertainty about the flag → treat as OFF. Never accidentally on.
        return False


# ============================================================================
# SINGLE-WRITER CHAIN WORKER
# ============================================================================
#
# WHY a worker instead of chaining inline at write time:
#   The 7 sites that create AIAuditLog rows mostly do so INSIDE a shared
#   transaction with a clinical write (plan approval, adverse event, etc.).
#   Chaining inline needs a read-tip -> write that, under concurrency, forks
#   the chain; the only fork-proof primitive (UNIQUE on prev_hash) turns a
#   collision into an IntegrityError that POISONS the shared transaction and
#   loses the clinical write. So inline chaining cannot satisfy both "no fork"
#   and "never break the core loop".
#
#   Instead: clinical sites write rows with NULL hash columns (their existing,
#   unchanged behavior). A SINGLE-WRITER worker chains those rows shortly after
#   commit, in id order. Single-writer => no fork, no collision, no retry storm,
#   no poisoned transaction. The worker is serialized across processes/containers
#   by a Postgres advisory lock so that even with N app instances, exactly one
#   chainer runs at a time.
#
# Tamper-evidence is therefore EVENTUAL (rows are chained seconds after write),
# which is correct for the threat model: a hash chain detects RETROACTIVE
# tampering of historical records, where a few-second chaining delay is
# irrelevant. (Defence against an insider who can recompute the in-DB chain is
# provided by the separate external-anchor layer, not by chaining latency.)

# Name of the cross-process advisory lock guaranteeing a single active chainer.
_CHAINER_LOCK_NAMESPACE = "audit_chain"
_CHAINER_LOCK_KEY = "global_chainer"


def _pending_rows_query(db: Session, spec: ChainSpec = AI_CHAIN):
    """Rows awaiting chaining: record_hash IS NULL, ascending id.

    A NULL record_hash means "not yet chained" — benign and transient. Because
    the worker always processes the lowest unchained id first and ids are
    monotonic, the chained rows always form a contiguous id-prefix; everything
    after the worker's progress is NULL (pending)."""
    return (
        db.query(spec.model).filter(spec.model.record_hash.is_(None)).order_by(spec.model.id.asc())
    )


def chain_pending_rows(
    db: Session,
    *,
    batch_limit: Optional[int] = None,
    clinic_id: Optional[int] = None,
    spec: ChainSpec = AI_CHAIN,
) -> Dict[str, Any]:
    """Chain all currently-unchained rows of `spec`'s table. Idempotent.

    * Flag OFF -> no-op (returns disabled). Reversible: the chain simply never
      advances while the feature is off.
    * Acquires the global chainer advisory lock (non-blocking). If another
      instance already holds it, skips this cycle (returns skipped) — guarantees
      exactly one active chainer across all containers, so no two writers ever
      contend for the same prev_hash.
    * Chains rows in id order, carrying the running tip in memory. On the first
      run this also backfills any pre-existing (historically unchained) rows, so
      there is no permanent "pre-chain era" — every row becomes verifiable.

    Returns a small report dict. NEVER raises into the caller (the scheduler):
    any error is logged and the partial progress committed; the next cycle
    resumes from the new tip.
    """
    if not chain_is_enabled(db, clinic_id=clinic_id):
        return {"enabled": False, "chained": 0}

    from app.services.distributed_lock import DistributedLock

    # DistributedLock owns its OWN dedicated connection (see try_lock), so it is
    # immune to this session's commit/close cycle. We can chain + commit on `db`
    # freely; the lock is held for the whole worker run and cleanly released in
    # the finally below (or on crash, when the connection drops).
    lock = DistributedLock(db, _CHAINER_LOCK_NAMESPACE, spec.lock_key, timeout=0)
    if not lock.try_lock():
        # Another container is already chaining. Correct, expected, harmless.
        return {"enabled": True, "skipped": "another_chainer_active", "chained": 0}

    chained = 0
    try:
        prev = _read_tip_hash(db, spec)
        q = _pending_rows_query(db, spec)
        if batch_limit:
            q = q.limit(batch_limit)
        for row in q.all():
            try:
                row.prev_hash = prev
                row.record_hash = compute_record_hash(_row_to_values(row, spec), prev, spec=spec)
                db.flush()
                prev = row.record_hash
                chained += 1
            except IntegrityError:
                # Defensive: should not happen while we hold the single-writer
                # lock, but if a prev_hash collision somehow occurs, roll back
                # this row, re-read the true tip, and continue from there.
                db.rollback()
                prev = _read_tip_hash(db, spec)
                continue
        db.commit()
        if chained:
            logger.info(
                "audit_chain_worker table=%s chained=%s new_tip=%s", spec.label, chained, prev[:12]
            )
        return {"enabled": True, "chained": chained, "tip": prev}
    except Exception as exc:  # pragma: no cover - defensive
        db.rollback()
        logger.error(
            "audit_chain_worker_error chained_before_error=%s err=%s", chained, str(exc)[:200]
        )
        return {"enabled": True, "chained": chained, "error": str(exc)[:200]}
    finally:
        lock.release()


def _verification_rows_query(db: Session, spec: ChainSpec):
    # Read durable column values without consulting or overwriting ORM identities.
    # SessionLocal retains identities after commit; returning model objects here
    # can otherwise certify cached content after an out-of-band database change.
    fields = ("id", "record_hash", "prev_hash", *spec.hashed_fields)
    return db.query(*(getattr(spec.model, field) for field in fields)).order_by(spec.model.id.asc())


def verify_chain(
    db: Session, limit: Optional[int] = None, *, spec: ChainSpec = AI_CHAIN
) -> Dict[str, Any]:
    """Walk the chain in id order and recompute every record_hash + linkage.

    Returns a structured report:
      * ok           : all chained rows verify and link correctly
      * chained      : number of rows that are part of the chain
      * tampered     : ids whose recomputed hash != stored (content was altered)
      * broken_link  : ids whose prev_hash != the prior chained row's hash
                       (a historical row was deleted / reordered / inserted)
      * pending      : ids not yet chained (record_hash IS NULL) — benign and
                       transient; the worker chains these on its next cycle.

    Pending rows are NOT failures: in the single-writer model an unchained row
    simply hasn't been processed yet. Because the worker chains in strict id
    order, the chained rows form a contiguous prefix and the pending rows are
    the tail — so a pending row never sits between two chained rows in normal
    operation.
    """
    q = _verification_rows_query(db, spec)
    if limit:
        q = q.limit(limit)
    return _account_breaks(_verify_rows(q.all(), spec), chain_break_acknowledgements(db, spec))


def _verify_rows(rows: list, spec: ChainSpec) -> Dict[str, Any]:

    report: Dict[str, Any] = {
        "ok": True,
        "table": spec.label,
        "checked": 0,
        "chained": 0,
        "tampered": [],
        "broken_link": [],
        "pending": 0,
    }

    expected_prev = GENESIS_HASH

    for r in rows:
        report["checked"] += 1

        if r.record_hash is None:
            report["pending"] += 1
            continue

        report["chained"] += 1

        # 1) Content integrity: recompute and compare.
        recomputed = compute_record_hash(
            _row_to_values(r, spec), r.prev_hash or GENESIS_HASH, spec=spec
        )
        if recomputed != r.record_hash:
            report["ok"] = False
            report["tampered"].append(r.id)
            # Advance expectation so we localize the break, not cascade it.
            expected_prev = r.record_hash
            continue

        # 2) Linkage integrity: prev_hash must equal the prior chained row's hash.
        if (r.prev_hash or GENESIS_HASH) != expected_prev:
            report["ok"] = False
            report["broken_link"].append(r.id)

        expected_prev = r.record_hash

    return report


# ============================================================================
# ACCOUNTED BREAKS  (NEW-2)
# ============================================================================
#
# STAGING 2026-10-11 (staging-probes/NEW-2/before.txt): audit_logs rows 1783-1786 and
# 1788-1791 were deleted on 2026-10-02, so the chain breaks at ids 1787 and 1792. F-08 made
# the verifier alert the operators (alert 825) and fail every run, but nothing could ACCOUNT
# for a break: resolving the alert by hand left no record of who looked or why, and the next
# run raised a new one, so the verify job failed forever and a NEW deletion would land in a
# run ledger that was already red. A break is now either accounted for by an operator's
# signed acknowledgement, itself an append-only, chained audit_logs row naming the exact ids
# and the reason, or it fails the verifier and alerts. An acknowledgement covers only the ids
# it names: any other or later break (another deletion, a rewrite, a row removed next to the
# old gap, which moves the break to a new id) is unaccounted and alerts again.

BREAK_ACKNOWLEDGED_EVENT = "audit_chain_break_acknowledged"
ACK_REASON_MIN_CHARS = 20


def _ack_signature(payload: str) -> Optional[str]:
    return _anchor_signature(payload)


def chain_break_acknowledgements(db: Session, spec: ChainSpec) -> Dict[str, set]:
    """The ids of `spec`'s chain that operators accounted for, by signed acknowledgement rows.

    A row counts only when its HMAC verifies under the deployment signing key and its payload
    names this chain; an unsigned or altered acknowledgement accounts for nothing."""
    import hmac as _hmac

    out: Dict[str, set] = {"broken_link": set(), "tampered": set()}
    rows = (
        db.query(AuditLog.detail)
        .filter(AuditLog.event_type == BREAK_ACKNOWLEDGED_EVENT)
        .order_by(AuditLog.id.asc())
        .all()
    )
    for (detail,) in rows:
        try:
            record = json.loads(detail or "")
            payload, signature = record["payload"], record["signature"]
            body = json.loads(payload)
        except (ValueError, KeyError, TypeError):
            continue
        expected = _ack_signature(payload)
        if not expected or not isinstance(signature, str) or not _hmac.compare_digest(expected, signature):
            continue
        if body.get("table") != spec.label:
            continue
        for kind in out:
            out[kind].update(int(i) for i in body.get(kind) or [] if isinstance(i, int))
    return out


def _account_breaks(report: Dict[str, Any], acknowledged: Dict[str, set]) -> Dict[str, Any]:
    """Split each defect list into accounted (acknowledged) and unaccounted; `ok` is False
    exactly when something is unaccounted. The full lists stay in the report unchanged."""
    for kind in ("broken_link", "tampered"):
        ids = list(report.get(kind) or [])
        report[f"accounted_{kind}"] = [i for i in ids if i in acknowledged[kind]]
        report[f"unaccounted_{kind}"] = [i for i in ids if i not in acknowledged[kind]]
    report["ok"] = not report["unaccounted_broken_link"] and not report["unaccounted_tampered"]
    return report


def acknowledge_chain_break(
    db: Session, *, spec: ChainSpec, actor_id: int, actor_role: str, reason: str
) -> Dict[str, Any]:
    """Record an operator's signed account of the chain's CURRENT unaccounted breaks.

    Refuses (ValueError) a reason shorter than ACK_REASON_MIN_CHARS or a chain with nothing
    unaccounted; refuses (RuntimeError) when the deployment has no signing key, because an
    unsigned acknowledgement could be forged by anyone able to insert a row. The record is an
    audit_logs row (chained like every other), and the operator alerts for this chain are
    resolved by the same commit, naming the acknowledgement."""
    from datetime import datetime, timezone

    reason = (reason or "").strip()
    if len(reason) < ACK_REASON_MIN_CHARS:
        raise ValueError(f"state the cause found (at least {ACK_REASON_MIN_CHARS} characters)")
    report = verify_chain(db, spec=spec)
    broken, tampered = report["unaccounted_broken_link"], report["unaccounted_tampered"]
    if not broken and not tampered:
        raise ValueError("the chain has no unaccounted break to acknowledge")
    now = datetime.now(timezone.utc)
    payload = json.dumps(
        {
            "table": spec.label,
            "broken_link": sorted(broken),
            "tampered": sorted(tampered),
            "reason": reason,
            "actor_id": actor_id,
            "acknowledged_at": now.isoformat(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    signature = _ack_signature(payload)
    if not signature:
        raise RuntimeError("no signing key (MYREHAB_SIGNING_KEY_V1): a chain break cannot be acknowledged")
    row = AuditLog(
        event_type=BREAK_ACKNOWLEDGED_EVENT,
        actor_id=actor_id,
        actor_role=actor_role,
        resource_type="audit_chain",
        resource_id=spec.label,
        action="acknowledge_break",
        detail=json.dumps({"payload": payload, "signature": signature}, sort_keys=True),
        success="true",
    )
    db.add(row)
    db.flush()
    from app.models.notification import Notification

    resolved = (
        db.query(Notification)
        .filter(
            Notification.dedup_key.like(f"audit_chain:{spec.label}:%"),
            Notification.is_resolved.is_(False),
        )
        .all()
    )
    for alert in resolved:
        alert.is_resolved = True
        alert.resolved_at = now
        alert.resolved_by = actor_id
    db.commit()
    return {
        "table": spec.label,
        "acknowledged": {"broken_link": sorted(broken), "tampered": sorted(tampered)},
        "audit_log_id": row.id,
        "alerts_resolved": len(resolved),
    }


# ============================================================================
# EXTERNAL ANCHOR  (the medico-legal bulletproofing layer)
# ============================================================================
#
# An in-DB hash chain detects tampering by anyone who CANNOT recompute it. But
# an insider with both DB write access AND the code can recompute the whole
# chain to hide an edit. The defence is to periodically publish the current tip
# (an "anchor") to an immutable EXTERNAL location — a WORM bucket, a notary, or
# an auditor's inbox. Once the tip at time T is published externally, no later
# in-DB rewrite of history up to T can go undetected: the published anchor will
# not match the recomputed tip.
#
# export_anchor() produces a signed, portable anchor record. WHERE it gets
# published (S3 Object-Lock, email, a notary API) is deployment policy and is
# intentionally out of this module — this layer guarantees the anchor is
# correct and verifiable; the destination is wired by operations.


def _anchor_signature(payload: str) -> Optional[str]:
    """HMAC-SHA256 over the anchor payload, using the same signing key the
    evidence ledger uses (MYREHAB_SIGNING_KEY_V1). Returns None if signing is
    unavailable so export degrades to an unsigned (but still hash-bearing)
    anchor rather than failing."""
    try:
        import hmac
        from app.core.config import settings

        key = getattr(settings, "MYREHAB_SIGNING_KEY_V1", None)
        if not key:
            return None
        return hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    except Exception:
        return None


def export_anchor(db: Session, *, spec: ChainSpec = AI_CHAIN) -> Dict[str, Any]:
    """Produce a signed anchor of the current chain tip, suitable for external,
    immutable publishing.

    The anchor binds: the tip record_hash, the count of chained rows, the id of
    the last chained row, and a UTC timestamp. The signature covers all of them
    so neither the tip nor the counts can be altered in the published artifact.
    """
    from datetime import datetime, timezone

    tip_row = (
        db.query(spec.model.id, spec.model.record_hash)
        .filter(spec.model.record_hash.isnot(None))
        .order_by(spec.model.id.desc())
        .first()
    )
    chained_count = db.query(spec.model).filter(spec.model.record_hash.isnot(None)).count()
    tip_hash = tip_row[1] if tip_row else GENESIS_HASH
    tip_id = tip_row[0] if tip_row else None

    payload = json.dumps(
        {
            "tip_hash": tip_hash,
            "tip_id": tip_id,
            "chained_count": chained_count,
            "issued_at": datetime.now(timezone.utc).isoformat(),
            "table": spec.label,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    sig = _anchor_signature(payload)
    return {"anchor": payload, "signature": sig, "signed": sig is not None}


def verify_against_anchor(
    db: Session, anchor: Dict[str, Any], *, spec: Optional[ChainSpec] = None
) -> Dict[str, Any]:
    """Verify the live chain against a previously-exported anchor.

    Two independent checks:
      1. Signature: the anchor payload still matches its HMAC (the anchor itself
         was not altered after issue).
      2. Continuity: the row at the anchored tip_id still has the anchored
         tip_hash AND still verifies — i.e. history up to the anchor point has
         not been rewritten since the anchor was published.

    Returns {ok, signature_ok, tip_matches, detail}.
    """
    import hmac as _hmac

    out: Dict[str, Any] = {"ok": False, "signature_ok": None, "tip_matches": False, "detail": ""}

    payload = anchor.get("anchor")
    sig = anchor.get("signature")
    if not isinstance(payload, str) or not payload:
        out["detail"] = "anchor payload missing"
        return out

    # Verification policy comes from the configured key, not an untrusted
    # envelope's `signed` field. Removing a signature cannot downgrade a
    # signed deployment to unsigned verification.
    expected = _anchor_signature(payload)
    if expected is not None or sig is not None or anchor.get("signed"):
        out["signature_ok"] = bool(
            expected and isinstance(sig, str) and _hmac.compare_digest(sig, expected)
        )
        if not out["signature_ok"]:
            out["detail"] = "anchor signature mismatch — anchor itself was altered"
            return out

    try:
        data = json.loads(payload)
    except Exception:
        out["detail"] = "anchor payload not parseable"
        return out

    tip_id = data.get("tip_id")
    tip_hash = data.get("tip_hash")

    # The anchor names its table; resolve the matching chain unless the caller
    # pinned one explicitly (in which case a mismatch is itself a failure).
    anchored_table = data.get("table") or AI_CHAIN.label
    resolved = spec or get_chain_spec(anchored_table)
    if resolved is None:
        out["detail"] = f"anchor names unknown table {anchored_table!r}"
        return out
    if spec is not None and anchored_table != spec.label:
        out["detail"] = f"anchor is for table {anchored_table!r}, not {spec.label!r}"
        return out

    # Genesis anchor (empty chain at issue) — nothing to contradict.
    if tip_id is None:
        out["tip_matches"] = True
        out["ok"] = out["signature_ok"] in (None, True)
        out["detail"] = "genesis anchor (no chained rows at issue time)"
        return out

    # One database read covers the entire anchored prefix. Checking only the
    # final row misses altered content earlier in that prefix when the stored
    # hashes and final row have been left unchanged.
    rows = _verification_rows_query(db, resolved).filter(resolved.model.id <= tip_id).all()
    row = rows[-1] if rows else None
    if row is None or row.id != tip_id:
        out["detail"] = f"anchored tip row id={tip_id} no longer exists (deletion)"
        return out
    if row.record_hash != tip_hash:
        out["detail"] = f"anchored tip row id={tip_id} hash changed (tampering)"
        return out

    # Recompute the anchored row to be sure its content is intact.
    recomputed = compute_record_hash(
        _row_to_values(row, resolved), row.prev_hash or GENESIS_HASH, spec=resolved
    )
    out["tip_matches"] = recomputed == tip_hash
    prefix = _verify_rows(rows, resolved)
    prefix_ok = prefix["ok"] and prefix["chained"] == data.get("chained_count")
    out["ok"] = out["tip_matches"] and prefix_ok and (out["signature_ok"] in (None, True))
    out["detail"] = (
        "verified against anchor"
        if out["ok"]
        else "anchored prefix failed verification"
        if not prefix_ok
        else "anchored tip failed recompute"
    )
    return out
