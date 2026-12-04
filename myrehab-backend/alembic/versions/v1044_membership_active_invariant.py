"""Enforce "an active clinic membership has not left" (status='active' => left_at IS NULL).

get_active_doctor_membership authorizes clinic actions on status='active' alone,
so a stale 'active' row with a set left_at would let a departed/suspended doctor
keep acting. The code sets the two together (reactivation clears left_at); this
makes the inconsistency impossible. Mirrors the CheckConstraint on the model.

Postgres-only ALTER; defensive reconcile first (clear the stale left_at on
'active' rows — the likely cause is a reactivation that forgot to clear it),
logged and idempotent.

Revision ID: v1044_membership_active_invariant
Revises: v1043_doctor_patient_one_live_per_pair
"""
from alembic import op
import sqlalchemy as sa

revision = "v1044_membership_active_invariant"
down_revision = "v1043_doctor_patient_one_live_per_pair"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_membership_active_not_left"
_CHECK = "status <> 'active' OR left_at IS NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    stale = bind.execute(sa.text(
        "SELECT count(*) FROM doctor_clinic_memberships "
        "WHERE status = 'active' AND left_at IS NOT NULL"
    )).scalar() or 0
    print(f"[v1044] clearing left_at on {stale} 'active' membership row(s)")
    if stale:
        bind.execute(sa.text(
            "UPDATE doctor_clinic_memberships SET left_at = NULL "
            "WHERE status = 'active' AND left_at IS NOT NULL"
        ))
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": _CONSTRAINT}
    ).scalar()
    if not already:
        op.create_check_constraint(_CONSTRAINT, "doctor_clinic_memberships", _CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_constraint(_CONSTRAINT, "doctor_clinic_memberships", type_="check")
