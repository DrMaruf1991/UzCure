"""v1037: persisted in-progress rehabilitation sessions.

`sessions.py` could only record a COMPLETED session. There was no server-side
notion of one in progress, so a patient who paused partway — or whose phone rang,
or whose browser was killed — had nothing to resume from.

Holding that state in localStorage was the alternative, and it is the wrong
answer for a clinical product: if the tab dies the work disappears with no error
while the interface had implied it was tracked. Same class of failure as
reporting "saved" for data that only exists on the device.

Distinct from `exercise_session_results`, which stores an OUTCOME once the work
is done. This table stores the LIFECYCLE, so the outcome has somewhere to come
from.

`stopped` and `completed` are both terminal and deliberately separate: stopped is
abandonment (possibly because something hurt), completed is the work finishing.
Collapsing them would erase a distinction a clinician needs.

The CHECK constraint is defence in depth. The API owns the state machine, but a
bad migration, a manual UPDATE, or a future writer that forgets should not be
able to leave a row in a state nothing can interpret.

Postgres-only (SQLite test DBs build the schema from the model via create_all).

Revision ID: v1037_rehab_sessions
Revises: v1036_llm_api_key_varchar
Create Date: 2026-07-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


revision = "v1037_rehab_sessions"
down_revision = "v1036_llm_api_key_varchar"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.create_table(
        "rehab_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id"),
            nullable=False,
        ),
        # SET NULL, not CASCADE: deleting a plan must not erase the record that
        # the patient did the work.
        sa.Column(
            "plan_id",
            sa.Integer(),
            sa.ForeignKey("rehab_plans.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # Tenancy denormalisation, matching plan_exercises and the v947 batch.
        sa.Column("clinic_id", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("started_at", sa.DateTime(), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("paused_at", sa.DateTime(), nullable=True),
        sa.Column("paused_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint(
            "state IN ('active', 'paused', 'completed', 'stopped')",
            name="ck_rehab_sessions_state",
        ),
        sa.CheckConstraint("paused_seconds >= 0", name="ck_rehab_sessions_paused_seconds"),
    )

    op.create_index("ix_rehab_sessions_patient_id", "rehab_sessions", ["patient_id"])
    op.create_index("ix_rehab_sessions_plan_id", "rehab_sessions", ["plan_id"])
    op.create_index("ix_rehab_sessions_clinic_id", "rehab_sessions", ["clinic_id"])
    op.create_index("ix_rehab_sessions_state", "rehab_sessions", ["state"])
    # The hot query is "does this patient have a session open right now".
    op.create_index("ix_rehab_sessions_patient_state", "rehab_sessions", ["patient_id", "state"])

    # AT MOST ONE OPEN SESSION PER PATIENT, enforced by the database rather than
    # by a check-then-insert in the API. Two rapid taps on "start" — or two
    # devices — would otherwise race past an application-level guard and leave a
    # patient with two live sessions, and no way to say which one their work
    # belongs to. A partial unique index is the only way to express "unique among
    # non-terminal rows" without blocking the many completed ones.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_rehab_sessions_one_open_per_patient
        ON rehab_sessions (patient_id)
        WHERE state IN ('active', 'paused')
        """
    )

    # TENANT ISOLATION, APPLIED IN THE SAME MIGRATION THAT CREATES THE TABLE.
    #
    # rehab_sessions carries a denormalised clinic_id, which under RLS makes it
    # part of the tenant-isolation surface. CI's rls-audit gate caught this
    # omission: "Tenant-isolation surface grew ... Under RLS they would be
    # cross-clinic-readable."
    #
    # Doing it here rather than in a follow-up migration is deliberate: a table
    # created in v1037 and policed in v1038 is cross-clinic-readable for the
    # window between them, and that window is however long it takes someone to
    # notice.
    #
    # PATIENT-scoped, not direct clinic_id: the denormalised column is nullable,
    # so a `clinic_id = current_setting(...)` policy would behave differently for
    # NULL rows. Deriving the clinic from the patients row keeps one
    # authoritative answer. Idempotent and Postgres-only.
    _frozen_module = _frozen("rls_20261005")
    apply_patient_scoped_rls_policies = _frozen_module.apply_patient_scoped_rls_policies

    apply_patient_scoped_rls_policies(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS uq_rehab_sessions_one_open_per_patient")
    for ix in (
        "ix_rehab_sessions_patient_state",
        "ix_rehab_sessions_state",
        "ix_rehab_sessions_clinic_id",
        "ix_rehab_sessions_plan_id",
        "ix_rehab_sessions_patient_id",
    ):
        op.drop_index(ix, table_name="rehab_sessions")
    op.drop_table("rehab_sessions")
