"""Escalation timeout arm, dedup suppression counter, financial mute.

Revision ID: v1097_escalation_and_financial
Revises: v1096_notification_delivery

Schema for three of the seven "absent" findings of the 2026-08-29 dashboard
audit:

  §18.9 Escalation. The closed loop the spec requires ends
        "...delivered -> acknowledged -> clinical action -> resolved /
        escalated", and *nothing watched for the absence of an
        acknowledgement*. `Notification.acknowledged_at` existed but no code
        path in the repository ever wrote it, so a tier-1 red flag delivered
        to an off-duty doctor stayed unacknowledged forever. The four
        `escalation_*` columns below give each critical row a DEADLINE and a
        record of where it went when that deadline passed.

        The deadline is stored PER ROW rather than derived at sweep time from
        the routing table, because §18.9 is explicit: "Do not hardcode one
        universal acknowledgement timeout for all conditions." A stored
        per-row deadline also means changing the policy tomorrow cannot
        retroactively re-arm or disarm notifications already in flight.

  §18.12 Notification effectiveness. "duplicates suppressed" is on the
        required metric list, and the dedup guard dropped its hits silently —
        the suppression left no trace anywhere, so notification burden could
        not be shown to be low. `suppressed_count` turns each dedup key into
        its own counter.

  §16 / §18.11 Financial notifications. Doctor preferences "may include
        financial alerts"; every other optional category already has a
        `mute_*` column. Without one, the only way to silence money events
        would be tier3_enabled, which would also silence clinical digests.

All adds are nullable or carry a server_default, so on PostgreSQL 11+ none
rewrites its table.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1097_escalation_and_financial"
down_revision = "v1096_notification_delivery"
branch_labels = None
depends_on = None


# (column, type, server_default)
_NOTIFICATION_COLUMNS = [
    # When acknowledgement must have happened by. NULL for every row that is
    # not a timed escalation candidate — which is most of them, and is what
    # keeps the sweeper's partial index small.
    ("escalation_deadline_at", sa.DateTime(timezone=True), None),
    # Stamped when the sweeper re-routed this row. Also the idempotency guard:
    # a row is escalated at most once per level, so a sweeper that runs twice
    # (or overlaps itself) cannot page a second clinician twice.
    ("escalated_at", sa.DateTime(timezone=True), None),
    ("escalated_to_user_id", sa.Integer(), None),
    # 0 = original recipient. 1 = escalated once. Left as an integer rather
    # than a boolean so a future third rung (on-call pathway, clinic admin)
    # does not need another migration.
    ("escalation_level", sa.Integer(), "0"),
]


def upgrade() -> None:
    for name, type_, default in _NOTIFICATION_COLUMNS:
        op.add_column(
            "notifications",
            sa.Column(
                name,
                type_,
                nullable=True,
                server_default=sa.text(f"'{default}'") if default is not None else None,
            ),
        )

    op.create_foreign_key(
        "fk_notifications_escalated_to_user",
        "notifications",
        "users",
        ["escalated_to_user_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # The sweeper asks exactly one question every few minutes: "which armed
    # rows are past their deadline and still unacknowledged?" The partial
    # predicate keeps that scan off the entire notification history, which is
    # several orders of magnitude larger than the set of live escalations.
    op.create_index(
        "ix_notifications_escalation_due",
        "notifications",
        ["escalation_deadline_at"],
        postgresql_where=sa.text("escalation_deadline_at IS NOT NULL AND escalated_at IS NULL"),
    )

    # Existing rows are deliberately NOT back-armed. Arming history would fire
    # the sweeper at every critical notification ever written the first time it
    # runs, paging clinicians about events that are days old and very likely
    # long since handled off-platform. The loop closes from this deploy forward.

    # ── §18.12 duplicates suppressed ───────────────────────────────────
    op.add_column(
        "notification_dedup_keys",
        sa.Column("suppressed_count", sa.Integer(), nullable=True, server_default=sa.text("0")),
    )
    # A pre-existing key has suppressed an unknown number of duplicates; 0 is
    # the honest floor, and the metric is documented as counting from v1097.
    op.execute(
        "UPDATE notification_dedup_keys SET suppressed_count = 0 WHERE suppressed_count IS NULL"
    )

    # ── §16 / §18.11 financial mute ────────────────────────────────────
    op.add_column(
        "notification_preferences",
        sa.Column(
            "mute_financial",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("notification_preferences", "mute_financial")
    op.drop_column("notification_dedup_keys", "suppressed_count")
    op.drop_index("ix_notifications_escalation_due", table_name="notifications")
    op.drop_constraint("fk_notifications_escalated_to_user", "notifications", type_="foreignkey")
    for name, _type, _default in reversed(_NOTIFICATION_COLUMNS):
        op.drop_column("notifications", name)
