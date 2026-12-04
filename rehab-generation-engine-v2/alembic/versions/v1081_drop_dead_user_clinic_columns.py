"""Drop the dead clinic columns on users/doctors that no code has ever read.

Revision ID: v1081_drop_dead_user_clinic_columns
Revises: v1080_reset_assignment_guard_after_mdt_fix

WHAT IS WRONG

A migrated database has three columns the ORM does not declare:

    doctors | clinic_id
    users   | clinic_id, active_clinic_id

`v712_clinic_domain_and_doctor_identity` added them for "user clinic context".
That design was later replaced: clinic context is resolved from the request
(domain or X-Clinic-Slug) and from DoctorClinicMembership. The replacement is
stated in the code itself --

    doctor_profiles.switch_active_clinic:
      "Clinic context is domain-resolved. Use the clinic domain or
       X-Clinic-Slug header instead of persisting active_clinic_id."
    invites.py:
      "not via columns on User (User has no clinic_id/active_clinic_id)."

-- but the columns were never removed. `active_clinic_id` survives only as a JWT
CLAIM (`payload.get("active_clinic_id")`); nothing reads or writes the column.
A repository-wide search finds no ORM attribute, no raw SQL, and no script
touching any of the three.

WHY DEAD COLUMNS ARE NOT MERELY UNTIDY

/health decides what is a tenant table by asking the DATABASE for a `clinic_id`
or `patient_id` column. These three make `users` and `doctors` look
tenant-scoped, so both must be carried as documented RLS exceptions -- exceptions
that claim a cross-clinic access pattern neither table actually has. The
tenant-isolation surface is therefore reported larger and vaguer than it is, and
every future reader has to rediscover that two of the entries are vestigial.

It also splits the schema from the models. The drift gate compares the ORM
against the migrations; here BOTH agree with each other and neither matches a
migrated database, so nothing catches it.

WHY THIS CANNOT DESTROY DATA OR BLOCK A DEPLOY

Each column is dropped ONLY after proving it holds no value at all. If any row
has a non-NULL entry the column is LEFT IN PLACE and the reason is logged: the
premise ("nothing ever wrote this") would be false, and a migration must not
delete information on an assumption that just failed.

Equally, it never raises. `start.sh` runs `alembic upgrade heads` before the app
serves traffic, so a migration that can abort is a migration that can take the
platform down for a hygiene problem. Skipping is always safe here, because the
documented exceptions stay in place either way and /health stays correct whether
the drop happened or not.

Revision ID: v1081_drop_dead_user_clinic_columns
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "v1081_drop_dead_user_clinic_columns"
down_revision = "v1080_reset_assignment_guard_after_mdt_fix"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

# (table, column) — every one verified unused across app/, scripts/ and alembic/.
_DEAD_COLUMNS = (
    ("users", "clinic_id"),
    ("users", "active_clinic_id"),
    ("doctors", "clinic_id"),
)


def _column_exists(inspector, table: str, column: str) -> bool:
    if table not in inspector.get_table_names():
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for table, column in _DEAD_COLUMNS:
        if not _column_exists(inspector, table, column):
            # Already gone, or a schema built from the ORM rather than from
            # migrations (the RLS suite does exactly that). Nothing to do.
            continue

        populated = bind.execute(
            sa.text(f'SELECT count(*) FROM "{table}" WHERE "{column}" IS NOT NULL')  # noqa: S608
        ).scalar()

        if populated:
            logger.warning(
                "[v1081] KEEPING %s.%s: %s row(s) hold a value, so the "
                "'never written' premise is false. Not dropping data on a "
                "failed assumption; investigate before removing it.",
                table,
                column,
                populated,
            )
            continue

        op.drop_column(table, column)
        logger.info("[v1081] dropped dead column %s.%s (no non-NULL rows)", table, column)


# The three columns with their default, foreign key and indexes as `alembic upgrade
# v1080_reset_assignment_guard_after_mdt_fix` leaves them on PostgreSQL 16 (frozen
# 2026-10-05). The downgrade used to re-add bare INTEGER columns, without
# users.clinic_id's DEFAULT 1, its foreign key or any of the three indexes, so
# v106's downgrade then dropped what v1081 should have restored (E5 audit).
_FROZEN_COLUMNS = (
    ('users', 'clinic_id', 'ALTER TABLE users ADD COLUMN IF NOT EXISTS clinic_id integer DEFAULT 1'),
    ('users', 'active_clinic_id', 'ALTER TABLE users ADD COLUMN IF NOT EXISTS active_clinic_id integer'),
    ('doctors', 'clinic_id', 'ALTER TABLE doctors ADD COLUMN IF NOT EXISTS clinic_id integer'),
    ('users', 'clinic_id', 'ALTER TABLE users ADD CONSTRAINT users_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id)'),
    ('users', 'clinic_id', 'CREATE INDEX ix_users_clinic_id ON users USING btree (clinic_id)'),
    ('users', 'active_clinic_id', 'CREATE INDEX ix_users_active_clinic_id ON users USING btree (active_clinic_id)'),
    ('doctors', 'clinic_id', 'CREATE INDEX ix_doctors_clinic_id ON doctors USING btree (clinic_id)'),
)


def downgrade() -> None:
    # Re-create the columns EMPTY. The values cannot be restored -- but there
    # were none: upgrade() refuses to drop a column that holds any.
    bind = op.get_bind()
    restored = set()
    for table, column, statement in _FROZEN_COLUMNS:
        if " ADD COLUMN " in statement:
            if _column_exists(sa.inspect(bind), table, column):
                continue
            op.execute(statement)
            restored.add((table, column))
        elif (table, column) in restored:
            op.execute(statement)
