"""Admin endpoints for the tamper-evident audit hash chains.

Operators need to be able to *check* the chains — a tamper-evidence feature
that nobody can verify is theater. All routes are system-admin only.

Two independent chains exist (`?table=` selects one; default ai_audit_logs):
  * ai_audit_logs — the clinical AI ledger
  * audit_logs    — security events (admin mutations, auth, PHI reads)

  GET  /api/admin/audit-chain/verify       -> integrity report (tamper/broken/pending)
  GET  /api/admin/audit-chain/anchor       -> signed anchor of the current tip
  POST /api/admin/audit-chain/anchor/verify-> verify a previously-issued anchor
  POST /api/admin/audit-chain/run          -> trigger the chainer once (ops/backfill)
  POST /api/admin/audit-chain/acknowledge-break -> account for the current breaks (NEW-2)
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.database import get_db
from app.models.user import User
from app.services import audit_chain

router = APIRouter()


def _spec(table: str) -> audit_chain.ChainSpec:
    spec = audit_chain.get_chain_spec(table)
    if spec is None:
        known = ", ".join(s.label for s in audit_chain.ALL_CHAINS)
        raise HTTPException(status_code=422, detail=f"unknown chain table; use one of: {known}")
    return spec


_TABLE_PARAM = Query(default=audit_chain.AI_CHAIN.label, description="Which chain to operate on")


@router.get("/verify")
def verify_audit_chain(
    table: str = _TABLE_PARAM,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
) -> Dict[str, Any]:
    """Recompute and verify one audit hash chain. Read-only."""
    return audit_chain.verify_chain(db, spec=_spec(table))


@router.get("/anchor")
def get_audit_chain_anchor(
    table: str = _TABLE_PARAM,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
) -> Dict[str, Any]:
    """Return a signed anchor of the chain's current tip, for external publishing
    (WORM store / notary / auditor). Persisting it externally is ops policy."""
    return audit_chain.export_anchor(db, spec=_spec(table))


@router.post("/anchor/verify")
def verify_audit_chain_anchor(
    anchor: Dict[str, Any],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
) -> Dict[str, Any]:
    """Verify the live chain against a previously-issued anchor (proves history
    up to the anchor point has not been rewritten since it was published).
    The anchor payload names its table; the matching chain is resolved from it."""
    return audit_chain.verify_against_anchor(db, anchor)


@router.post("/run")
def run_audit_chainer(
    table: str = _TABLE_PARAM,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
) -> Dict[str, Any]:
    """Trigger one chainer pass on demand (e.g. immediate backfill). Safe to
    call repeatedly; the cross-container advisory lock serializes it."""
    return audit_chain.chain_pending_rows(db, spec=_spec(table))


class ChainBreakAcknowledgement(BaseModel):
    table: str
    reason: str = Field(..., min_length=audit_chain.ACK_REASON_MIN_CHARS, max_length=2000)


@router.post("/acknowledge-break")
def acknowledge_audit_chain_break(
    body: ChainBreakAcknowledgement,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
) -> Dict[str, Any]:
    """Account for the chain's current unaccounted breaks with the cause found (NEW-2).

    Writes one signed, chained audit_logs row naming the exact ids and the reason, and
    resolves this chain's open operator alerts. It never edits or re-hashes a row; a break
    it does not name (any later deletion or rewrite) keeps failing the verifier."""
    try:
        return audit_chain.acknowledge_chain_break(
            db,
            spec=_spec(body.table),
            actor_id=current_user.id,
            actor_role=current_user.role,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

