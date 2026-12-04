"""Notification delivery state + canonical record fields + per-user timezone.

Revision ID: v1096_notification_delivery
Revises: v1095_plan_generation_events

Closes the five "partial" findings of the 2026-08-29 dashboard-specification
audit that need schema before they can need code:

  §9  Delivery semantics. `notifications.status` only ever moved
      pending -> sent -> read. A push that FAILED left the row at `pending`
      forever, indistinguishable from one still queued, so a provider outage
      was invisible in PostgreSQL. `delivery_*` below give the attempt its own
      state machine (queued/sent/delivered/failed/retrying/skipped) next to the
      READ state, which is a different axis and stays on `status`.

  §13 Canonical record. category / actionability / reason / deep_link /
      locale / timezone_name / source_event_* / plan_version_ref / dedup_key /
      eligible_at were all absent, so the row could not say WHY it exists,
      WHERE it lands, or WHAT produced it.

  §7  Per-user timezone. Quiet hours were evaluated against a module-level
      Asia/Tashkent constant. `users.timezone_name` makes the recipient's zone
      data rather than a hardcode; every existing row is backfilled to
      Asia/Tashkent so behaviour is byte-identical on deploy.

All adds are nullable or carry a server_default, so on PostgreSQL 11+ none of
them rewrites the table -- safe against a live `notifications` heap.

Deliberately NOT a separate `notification_deliveries` table: a user holds one
push token and one platform at a time (NotificationPreference.push_token /
push_platform), so per-channel rows would model a fan-out that cannot occur.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1096_notification_delivery"
down_revision = "v1095_plan_generation_events"
branch_labels = None
depends_on = None


# (column, type, server_default) for the canonical-record + delivery adds.
_NOTIFICATION_COLUMNS = [
    # ── §18.2 surface routing ──────────────────────────────────────────
    ("category", sa.String(length=32), None),
    ("actionability", sa.String(length=24), None),
    ("reason", sa.Text(), None),
    ("deep_link", sa.String(length=255), None),
    # ── §10 / §13 render + schedule context ────────────────────────────
    ("locale", sa.String(length=8), None),
    ("timezone_name", sa.String(length=64), None),
    ("eligible_at", sa.DateTime(timezone=True), None),
    # ── §13 provenance ─────────────────────────────────────────────────
    ("source_event_type", sa.String(length=50), None),
    ("source_event_id", sa.Integer(), None),
    ("plan_version_ref", sa.String(length=64), None),
    ("dedup_key", sa.String(length=160), None),
    # ── §9 delivery state machine ──────────────────────────────────────
    ("delivery_state", sa.String(length=16), "queued"),
    ("delivery_channel", sa.String(length=16), None),
    ("delivery_attempts", sa.Integer(), "0"),
    ("last_attempt_at", sa.DateTime(timezone=True), None),
    ("delivered_at", sa.DateTime(timezone=True), None),
    ("delivery_error", sa.Text(), None),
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

    # Rows written before this revision were all delivered-or-dropped under the
    # old two-state model. Map them onto the new axis rather than leaving a
    # NULL that the retry sweeper would have to special-case:
    #   status='sent'/'read' -> the push provider accepted it  -> 'sent'
    #   anything else        -> never attempted / in-app only  -> 'skipped'
    # 'skipped' (not 'failed') because a legacy `pending` row is NOT evidence
    # of a delivery failure -- it is evidence that we never recorded one, and
    # marking it failed would invent an outage that may never have happened.
    op.execute(
        """
        UPDATE notifications
           SET delivery_state = CASE
                 WHEN status IN ('sent', 'read') THEN 'sent'
                 ELSE 'skipped'
               END
        """
    )

    # The retry sweeper scans only the live tail. Partial index keeps it off
    # the full history, which is the overwhelming majority of the table.
    op.create_index(
        "ix_notifications_delivery_retry",
        "notifications",
        ["delivery_state", "last_attempt_at"],
        postgresql_where=sa.text("delivery_state IN ('failed', 'retrying')"),
    )
    # §18.2 surface filter.
    op.create_index(
        "ix_notifications_user_category",
        "notifications",
        ["user_id", "category"],
        postgresql_where=sa.text("category IS NOT NULL"),
    )

    # ── §7 per-user timezone ───────────────────────────────────────────
    op.add_column("users", sa.Column("timezone_name", sa.String(length=64), nullable=True))
    # Every existing user was implicitly Asia/Tashkent (the constant the router
    # hardcoded). Backfilling it explicitly means the switch to per-user zones
    # is a no-op for current users instead of a silent schedule shift.
    op.execute("UPDATE users SET timezone_name = 'Asia/Tashkent' WHERE timezone_name IS NULL")


def downgrade() -> None:
    op.drop_column("users", "timezone_name")
    op.drop_index("ix_notifications_user_category", table_name="notifications")
    op.drop_index("ix_notifications_delivery_retry", table_name="notifications")
    for name, _type, _default in reversed(_NOTIFICATION_COLUMNS):
        op.drop_column("notifications", name)
