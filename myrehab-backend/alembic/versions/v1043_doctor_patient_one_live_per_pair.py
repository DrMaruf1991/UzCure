"""Enforce "at most one live assignment per (doctor, patient, clinic)".

/assign refuses to create a second live assignment in code; this makes it
impossible at the database via a partial UNIQUE index over live rows only
(status='active' AND episode_ended_at IS NULL). Closed episodes are unconstrained,
so a fresh assignment after an episode ends is still allowed.

Mirrors the partial unique Index on the DoctorPatient model. Postgres-only DDL
(SQLite create_all carries it). Any pre-existing duplicate-live rows are
reconciled first — the most recent (max id) per pair stays live, the rest are
closed — so the unique index cannot fail to build. Logged and idempotent.

Revision ID: v1043_doctor_patient_one_live_per_pair
Revises: v1042_patient_enrollment_invariant
Create Date: 2026-07-23
"""
from alembic import op
import sqlalchemy as sa

revision = "v1043_doctor_patient_one_live_per_pair"
down_revision = "v1042_patient_enrollment_invariant"
branch_labels = None
depends_on = None

_INDEX = "ux_doctor_patient_one_live_per_pair"
_LIVE = "status = 'active' AND episode_ended_at IS NULL"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Reconcile duplicate-live rows: keep the newest (max id) per pair, close the
    # rest (status='inactive' + episode_ended_at also satisfies v1041's CHECK).
    dupes = (
        bind.execute(
            sa.text(
                f"SELECT count(*) FROM doctor_patient WHERE {_LIVE} AND id NOT IN ("
                f"  SELECT max(id) FROM doctor_patient WHERE {_LIVE} "
                f"  GROUP BY doctor_id, patient_id, clinic_id)"
            )
        ).scalar()
        or 0
    )
    print(f"[v1043] closing {dupes} duplicate-live doctor_patient row(s)")
    if dupes:
        bind.execute(
            sa.text(
                "UPDATE doctor_patient SET status = 'inactive', "
                "episode_ended_at = now(), "
                "ended_reason = COALESCE(ended_reason, 'reconciled_duplicate_live') "
                f"WHERE {_LIVE} AND id NOT IN ("
                f"  SELECT max(id) FROM doctor_patient WHERE {_LIVE} "
                f"  GROUP BY doctor_id, patient_id, clinic_id)"
            )
        )
    already = bind.execute(
        sa.text("SELECT 1 FROM pg_class WHERE relname = :n AND relkind = 'i'"),
        {"n": _INDEX},
    ).scalar()
    if not already:
        op.create_index(
            _INDEX,
            "doctor_patient",
            ["doctor_id", "patient_id", "clinic_id"],
            unique=True,
            postgresql_where=sa.text(_LIVE),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.drop_index(_INDEX, table_name="doctor_patient")
