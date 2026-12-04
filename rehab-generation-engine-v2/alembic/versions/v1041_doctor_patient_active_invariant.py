"""Make the doctor-patient "active only while episode open" invariant self-enforcing.

v1040 reconciled the DATA (rows left status='active' with a set episode_ended_at).
This adds a CHECK constraint so the invariant can never silently recur: the
database rejects any write — from any code path, present or future — that would
recreate the "assigned but ended" state that hid a patient from
/doctor-patient/my while blocking re-assignment. Mirrors the CheckConstraint now
declared on the DoctorPatient model, so fresh DBs (create_all) and existing ones
(this migration) agree.

Postgres-only ALTER (SQLite create_all already carries the model constraint). A
defensive reconcile runs first so ADD CONSTRAINT cannot fail on a lingering
violator, and it is idempotent (skips if the constraint already exists).

Revision ID: v1041_doctor_patient_active_invariant
Revises: v1040_reconcile_assignment_status
Create Date: 2026-07-23
"""
from alembic import op
import sqlalchemy as sa

revision = "v1041_doctor_patient_active_invariant"
down_revision = "v1040_reconcile_assignment_status"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_doctor_patient_active_episode_open"
_CHECK = "status <> 'active' OR episode_ended_at IS NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Defensive reconcile (v1040 already did this; a no-op when clean).
    bind.execute(
        sa.text(
            "UPDATE doctor_patient SET status = 'inactive', "
            "ended_reason = COALESCE(ended_reason, 'reconciled_stale_status') "
            "WHERE status = 'active' AND episode_ended_at IS NOT NULL"
        )
    )
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": _CONSTRAINT}
    ).scalar()
    if not already:
        op.create_check_constraint(_CONSTRAINT, "doctor_patient", _CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_constraint(_CONSTRAINT, "doctor_patient", type_="check")
