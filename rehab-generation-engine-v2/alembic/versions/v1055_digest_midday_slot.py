"""v1055: a third daily digest slot.

Doctors received two digests a day (09:00 and 18:00). The requirement is three,
so a midday slot needs a per-doctor time like the other two — the dispatcher
reads `digest_<slot>_time` to decide whether a given cron firing belongs to
that doctor, and with no column the midday run would deliver to everyone at
once regardless of preference.

    notification_preferences  + digest_midday_time TIME NOT NULL DEFAULT 13:00

13:00 matches the patient education engine's existing midday slot, so the two
sides of the product agree on when "midday" is.

NOT NULL WITH A SERVER DEFAULT, deliberately: the sibling columns
(digest_morning_time, digest_evening_time) are NOT NULL, and a nullable third
would make the dispatcher's `if target_time:` branch silently skip midday for
every existing row. Backfilling via the server default keeps all three columns
behaving identically.

Revision ID: v1055_digest_midday_slot
Revises: v1054_localise_clinical_cases
"""

import sqlalchemy as sa
from alembic import op

revision = "v1055_digest_midday_slot"
down_revision = "v1054_localise_clinical_cases"
branch_labels = None
depends_on = None

_TABLE = "notification_preferences"
_COLUMN = "digest_midday_time"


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
    op.add_column(
        _TABLE,
        sa.Column(
            _COLUMN,
            sa.Time(),
            nullable=False,
            server_default=sa.text("'13:00:00'"),
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _COLUMN in _columns(bind):
        op.drop_column(_TABLE, _COLUMN)
