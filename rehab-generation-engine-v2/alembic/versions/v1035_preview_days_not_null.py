"""v1035: backfill NULL plan_visibility_rules.preview_days and make it NOT NULL.

``preview_days`` was ``Column(Integer, default=7)`` -- a Python-side default that
SQLAlchemy applies on ORM insert only. With no ``server_default`` and no
``nullable=False``, any row written outside the ORM (raw SQL, a migration
backfill, a seed script) stored NULL.

That NULL reached ``min(days, max_days, PATIENT_MAX_VISIBLE_DAYS)`` in
``PlanSlicer`` and raised ``TypeError: '<' not supported between instances of
'NoneType' and 'int'``, returning 500 from ``/api/dashboard/window`` and
``/api/dashboard/preview`` -- the patient dashboard's primary plan view. Observed
in production 2026-07-18.

The code fix (382c182) already tolerates NULL at read time via ``or 7``, so this
migration is defence-in-depth: it removes the bad data and makes the state
unrepresentable, rather than relying on every future reader to remember the guard.

Order matters: backfill BEFORE the NOT NULL constraint, or the ALTER fails on
existing rows.

Postgres-only (SQLite test DBs build the schema from the model via create_all).

Revision ID: v1035_preview_days_not_null
Revises: v1034_encrypt_patient_dob
Create Date: 2026-07-18
"""

from __future__ import annotations

from alembic import op

revision = "v1035_preview_days_not_null"
down_revision = "v1034_encrypt_patient_dob"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # 1. Backfill existing NULLs to the intended default. Must precede the
    #    constraint, which would otherwise fail on these rows.
    op.execute("UPDATE plan_visibility_rules SET preview_days = 7 WHERE preview_days IS NULL")

    # 2. A server-side default so inserts that bypass the ORM cannot reintroduce NULL.
    op.execute("ALTER TABLE plan_visibility_rules ALTER COLUMN preview_days SET DEFAULT 7")

    # 3. Make the bad state unrepresentable.
    op.execute("ALTER TABLE plan_visibility_rules ALTER COLUMN preview_days SET NOT NULL")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Drop the constraint and the server default. The backfilled 7s are left in
    # place: they are the value the application would have used anyway, and there
    # is no record of which rows were previously NULL.
    op.execute("ALTER TABLE plan_visibility_rules ALTER COLUMN preview_days DROP NOT NULL")
    op.execute("ALTER TABLE plan_visibility_rules ALTER COLUMN preview_days DROP DEFAULT")
