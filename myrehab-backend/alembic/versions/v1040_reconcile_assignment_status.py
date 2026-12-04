"""Reconcile stale DoctorPatient.status against ended episodes.

An assignment whose episode has ended (episode_ended_at IS NOT NULL) must not
remain status='active'. Historical code paths could set episode_ended_at without
flipping status, leaving rows in an inconsistent state: the ~78 endpoints that
check `status == 'active'` alone treated them as live, while /doctor-patient/my
(which also requires episode_ended_at IS NULL) hid them — so a patient could be
assigned-but-invisible and un-re-assignable. This makes `status` authoritative
by closing those rows, which corrects every status-only check at once.

SAFE — no legitimately-active assignment is touched: episode_ended_at is only
ever set when an episode ends (every runtime writer also sets a terminal status;
v713/v805 ADDED the column without backfilling any value). An active assignment
therefore has episode_ended_at IS NULL and is excluded by the WHERE clause.

Idempotent (re-running matches 0 rows) and logged. Reversible via the
'reconciled_stale_status' sentinel written into ended_reason where it was empty.

Revision ID: v1040_reconcile_assignment_status
Revises: v1039_qa_clinic_isolation
Create Date: 2026-07-23
"""
from alembic import op
import sqlalchemy as sa

revision = "v1040_reconcile_assignment_status"
down_revision = "v1039_qa_clinic_isolation"
branch_labels = None
depends_on = None

_SENTINEL = "reconciled_stale_status"


def _has_columns() -> bool:
    bind = op.get_bind()
    try:
        cols = {c["name"] for c in sa.inspect(bind).get_columns("doctor_patient")}
    except Exception:
        return False
    return {"status", "episode_ended_at", "ended_reason"} <= cols


def upgrade() -> None:
    if not _has_columns():
        return
    bind = op.get_bind()
    stale = (
        bind.execute(
            sa.text(
                "SELECT count(*) FROM doctor_patient "
                "WHERE status = 'active' AND episode_ended_at IS NOT NULL"
            )
        ).scalar()
        or 0
    )
    print(
        f"[v1040] reconciling {stale} doctor_patient row(s) with "
        f"status='active' but a set episode_ended_at"
    )
    if stale:
        bind.execute(
            sa.text(
                "UPDATE doctor_patient "
                "SET status = 'inactive', "
                "    ended_reason = COALESCE(ended_reason, :sentinel) "
                "WHERE status = 'active' AND episode_ended_at IS NOT NULL"
            ).bindparams(sentinel=_SENTINEL)
        )


def downgrade() -> None:
    if not _has_columns():
        return
    bind = op.get_bind()
    # Best-effort inverse: only rows this migration itself closed (identified by
    # the sentinel it wrote) are restored to 'active'.
    bind.execute(
        sa.text(
            "UPDATE doctor_patient "
            "SET status = 'active', ended_reason = NULL "
            "WHERE status = 'inactive' AND ended_reason = :sentinel "
            "  AND episode_ended_at IS NOT NULL"
        ).bindparams(sentinel=_SENTINEL)
    )
