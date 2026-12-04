"""Enforce "a verified certification has a verification timestamp"
(NOT is_verified OR verified_at IS NOT NULL).

The verify endpoint sets is_verified + verified_at together. A "verified" record
with no timestamp is unauditable — we cannot say when or that it was verified.
Reconcile HONESTLY: un-verify such legacy rows (do not fabricate a time), so the
record stops claiming a verification it cannot evidence. Mirrors the model
CheckConstraint. Postgres-only ALTER, logged, idempotent.

Revision ID: v1045_certification_verified_invariant
Revises: v1044_membership_active_invariant
"""
from alembic import op
import sqlalchemy as sa

revision = "v1045_certification_verified_invariant"
down_revision = "v1044_membership_active_invariant"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_certification_verified_has_timestamp"
_CHECK = "NOT is_verified OR verified_at IS NOT NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    stale = bind.execute(sa.text(
        "SELECT count(*) FROM certifications WHERE is_verified AND verified_at IS NULL"
    )).scalar() or 0
    print(f"[v1045] un-verifying {stale} certification row(s) with no verified_at")
    if stale:
        bind.execute(sa.text(
            "UPDATE certifications SET is_verified = false "
            "WHERE is_verified AND verified_at IS NULL"
        ))
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": _CONSTRAINT}
    ).scalar()
    if not already:
        op.create_check_constraint(_CONSTRAINT, "certifications", _CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_constraint(_CONSTRAINT, "certifications", type_="check")
