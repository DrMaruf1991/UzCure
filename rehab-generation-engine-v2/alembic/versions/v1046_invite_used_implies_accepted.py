"""Enforce "a consumed invite is ACCEPTED" (used_at IS NULL OR status = 'ACCEPTED').

InviteToken.mark_used() and .atomic_claim() set status=ACCEPTED + used_at +
patient_id together, but is_valid()/atomic_claim gate a claim on status ALONE.
A row with used_at set yet status still PENDING would pass is_valid() and be
re-claimed — linking a SECOND patient account to one invite. Same class as the
one-live-assignment invariant, on the patient-onboarding path.

Reconcile HONESTLY: a row that has been consumed (used_at IS NOT NULL) but is not
ACCEPTED is set to ACCEPTED — that is the truthful status for a used token and it
fabricates nothing (used_at already exists). Mirrors the model CheckConstraint.
Postgres-only ALTER, logged, idempotent.

Revision ID: v1046_invite_used_implies_accepted
Revises: v1045_certification_verified_invariant
"""
from alembic import op
import sqlalchemy as sa

revision = "v1046_invite_used_implies_accepted"
down_revision = "v1045_certification_verified_invariant"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_invite_tokens_used_implies_accepted"
_CHECK = "used_at IS NULL OR status = 'ACCEPTED'"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    stale = bind.execute(sa.text(
        "SELECT count(*) FROM invite_tokens WHERE used_at IS NOT NULL AND status <> 'ACCEPTED'"
    )).scalar() or 0
    print(f"[v1046] marking {stale} consumed invite(s) with a non-ACCEPTED status as ACCEPTED")
    if stale:
        bind.execute(sa.text(
            "UPDATE invite_tokens SET status = 'ACCEPTED' "
            "WHERE used_at IS NOT NULL AND status <> 'ACCEPTED'"
        ))
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": _CONSTRAINT}
    ).scalar()
    if not already:
        op.create_check_constraint(_CONSTRAINT, "invite_tokens", _CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_constraint(_CONSTRAINT, "invite_tokens", type_="check")
