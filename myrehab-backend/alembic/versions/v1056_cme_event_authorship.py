"""v1056: record who entered a CME event.

Doctors can now submit CME events and conferences themselves. `cme_events` had
no authorship column at all, which is fine for a table only a cron populates
and wrong the moment a human can write to it:

  * an entry cannot be attributed, corrected or withdrawn by its author
  * a bad entry cannot be traced to whoever added it
  * "my submissions" cannot be shown, so a doctor cannot see what they added

    cme_events  + created_by_user_id INTEGER NULL  -> users.id  (indexed)

NULLABLE ON PURPOSE. Every existing row was created by the ingestion cron and
genuinely has no human author; backfilling a user id would be a lie. NULL
means "system", a value means "this doctor typed it".

ondelete=SET NULL, not CASCADE: deleting a user must not delete the conference
they told everyone about. The event outlives the account.

Revision ID: v1056_cme_event_authorship
Revises: v1055_digest_midday_slot
"""

import sqlalchemy as sa
from alembic import op

revision = "v1056_cme_event_authorship"
down_revision = "v1055_digest_midday_slot"
branch_labels = None
depends_on = None

_TABLE = "cme_events"
_COLUMN = "created_by_user_id"
_INDEX = "ix_cme_events_created_by_user_id"


def _columns(bind) -> set[str]:
    inspector = sa.inspect(bind)
    if _TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = _columns(bind)
    if not existing or _COLUMN in existing:
        return
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=True))
    op.create_index(_INDEX, _TABLE, [_COLUMN])
    # SQLite cannot add a constraint to an existing table; the FK is enforced
    # on Postgres, which is what production runs.
    if bind.dialect.name == "postgresql":
        op.create_foreign_key(
            "fk_cme_events_created_by_user_id",
            _TABLE,
            "users",
            [_COLUMN],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _COLUMN not in _columns(bind):
        return
    if bind.dialect.name == "postgresql":
        op.drop_constraint("fk_cme_events_created_by_user_id", _TABLE, type_="foreignkey")
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_column(_TABLE, _COLUMN)
