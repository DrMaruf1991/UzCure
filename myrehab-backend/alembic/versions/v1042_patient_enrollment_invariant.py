"""Make the patient "active enrollment => not discharged" invariant self-enforcing.

enrollment_status='active' must imply discharged_at IS NULL. The code sets the
two together, so this holds by construction; the CHECK constraint stops any
stale/legacy row — or a future code path that flips status without clearing the
timestamp — from leaving an 'active' patient carrying a discharge date, which
every enrollment_status='active' query would still treat as enrolled.

Mirrors the CheckConstraint on the Patient model. Postgres-only ALTER (SQLite
create_all carries it). Defensive reconcile first (a live/enrolled patient wins:
clear the stray discharge timestamp), logged, and idempotent.

Revision ID: v1042_patient_enrollment_invariant
Revises: v1041_doctor_patient_active_invariant
Create Date: 2026-07-23
"""
from alembic import op
import sqlalchemy as sa

revision = "v1042_patient_enrollment_invariant"
down_revision = "v1041_doctor_patient_active_invariant"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_patients_active_not_discharged"
_CHECK = "enrollment_status <> 'active' OR discharged_at IS NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    stale = (
        bind.execute(
            sa.text(
                "SELECT count(*) FROM patients "
                "WHERE enrollment_status = 'active' AND discharged_at IS NOT NULL"
            )
        ).scalar()
        or 0
    )
    print(f"[v1042] clearing discharged_at on {stale} 'active' patient row(s)")
    if stale:
        # An 'active' enrollment is authoritative here (every query keys on it);
        # clear the contradictory discharge timestamp rather than discharge them.
        bind.execute(
            sa.text(
                "UPDATE patients SET discharged_at = NULL "
                "WHERE enrollment_status = 'active' AND discharged_at IS NOT NULL"
            )
        )
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": _CONSTRAINT}
    ).scalar()
    if not already:
        op.create_check_constraint(_CONSTRAINT, "patients", _CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_constraint(_CONSTRAINT, "patients", type_="check")
