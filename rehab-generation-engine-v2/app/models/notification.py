"""
Notification Models — push + in-app only (SMS/Telegram removed).
"""

from datetime import time

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import event
from sqlalchemy.sql import func

from app.db.database import Base


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    push_enabled = Column(Boolean, default=True, nullable=False)

    task_reminders = Column(Boolean, default=True, nullable=False)
    doctor_messages = Column(Boolean, default=True, nullable=False)
    # Dose nudges get their own switch (v1103). Folding them into
    # `task_reminders` would mean silencing exercise reminders also silenced
    # medication ones — the settings screen presents them as two rows because
    # they are two decisions.
    medication_reminders = Column(Boolean, default=True, nullable=False)

    quiet_hours_start = Column(Time, nullable=True)
    quiet_hours_end = Column(Time, nullable=True)

    # On call (v1113). A doctor holding the bleep needs the quiet window OFF
    # tonight without losing the times they want back tomorrow — the only
    # other way to do that was to clear the window and retype it in the
    # morning, which is a setting people forget to restore.
    on_call = Column(Boolean, default=False, nullable=False)

    # Patient exercise reminders — up to two daily nudge times (patient-local).
    # NULL = that slot is off. Exercises have no take-window; these only decide
    # WHEN the grouped "you have N exercises" nudge fires.
    exercise_reminder_time_1 = Column(Time, nullable=True)
    exercise_reminder_time_2 = Column(Time, nullable=True)

    # Morning check-in nudge (v1103), same idiom as the two above: NULL = off,
    # so the toggle and the clock cannot disagree. Fires only while the patient
    # has NOT logged today — see exercise_reminder_job.
    checkin_reminder_time = Column(Time, nullable=True)

    # Push token (FCM or APNS device token); push_platform disambiguates
    push_token = Column(String(500), nullable=True)
    push_platform = Column(String(8), nullable=True)  # 'fcm' | 'apns'

    # Doctor 4-tier toggles
    tier1_enabled = Column(Boolean, default=True, nullable=False)  # critical clinical alerts
    tier2_enabled = Column(Boolean, default=True, nullable=False)  # important actionable
    tier3_enabled = Column(Boolean, default=True, nullable=False)  # info digest
    tier4_enabled = Column(Boolean, default=True, nullable=False)  # content digest

    # Per-category mutes (within tier 3/4)
    mute_news = Column(Boolean, default=False, nullable=False)
    mute_clinical_cases = Column(Boolean, default=False, nullable=False)
    mute_eb_digest = Column(Boolean, default=False, nullable=False)
    mute_documentation = Column(Boolean, default=False, nullable=False)
    mute_expiration = Column(Boolean, default=False, nullable=False)
    # §16 / §18.11: money events are an optional category like news or CME.
    # Without a mute of their own the only lever would be tier3_enabled, which
    # would also silence clinical digests — exactly the coupling §18.11 warns
    # against ("critical safety configuration must be explicitly distinguished
    # from optional engagement preferences").
    mute_financial = Column(Boolean, default=False, nullable=False)

    # Digest slot times (doctor-local)
    digest_morning_time = Column(Time, default=time(9, 0), nullable=False)
    digest_midday_time = Column(Time, default=time(13, 0), nullable=False)  # v1055
    digest_evening_time = Column(Time, default=time(18, 0), nullable=False)

    # Channel toggles + bundling + daily cap (v977). Critical events bypass
    # daily_push_cap; the doctor inbox enforces it for tier 2-4 only.
    push_web = Column(Boolean, default=True, nullable=False)
    push_mobile = Column(Boolean, default=True, nullable=False)
    bundle_per_patient = Column(Boolean, default=True, nullable=False)
    daily_push_cap = Column(Integer, default=15, nullable=False)

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_status_created", "user_id", "status", "created_at"),
        Index("ix_notifications_template_key", "template_key"),
        Index(
            "ix_notifications_patient_id",
            "patient_id",
            postgresql_where="patient_id IS NOT NULL",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True)

    # Legacy fallback strings — populated for rows emitted before the template
    # registry existed, and for paths that have not yet been migrated. New
    # paths should set `template_key`+`template_params` so the dashboard can
    # render in the patient's language at read time.
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    template_key = Column(String(80), nullable=True)
    template_params = Column(
        JSONB().with_variant(JSON(), "sqlite"),
        nullable=False,
        default=dict,
        server_default="{}",
    )

    notification_type = Column(String(50), nullable=False)
    priority = Column(String(20), default="normal")

    reference_type = Column(String(50), nullable=True)
    reference_id = Column(Integer, nullable=True)

    status = Column(String(20), default="pending", index=True)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # ── Canonical record fields (v1096, spec §13) ──────────────────────
    # `category` is the §18.2 doctor/patient surface this row belongs to
    # (critical / needs_action / review / messages / mdt / myhub /
    # financial / system). It is written from the routing table at emission
    # so the SURFACE is backend-authoritative rather than inferred by the
    # frontend from colour or priority. NULL on rows written before v1096 —
    # readers fall back to deriving it from `notification_type`.
    category = Column(String(32), nullable=True)
    # 'action_required' | 'review' | 'informational' — orthogonal to
    # priority: a P1 can be informational (FYI escalation already handled)
    # and a P3 can require action (reconciliation).
    actionability = Column(String(24), nullable=True)
    # Human-readable WHY this row exists, for the §18.3 notification anatomy.
    reason = Column(Text, nullable=True)
    # Where the CTA lands. Backend-authoritative so §22.17 ("deep links
    # always open the correct patient/task/context") is testable server-side
    # instead of depending on a frontend reference_type->route mapping.
    deep_link = Column(String(255), nullable=True)

    # Locale/timezone AS RESOLVED AT EMISSION. Kept even though the body is
    # re-rendered at read time: it records what the recipient would have
    # seen on the lock screen, which a later preference change must not
    # rewrite.
    locale = Column(String(8), nullable=True)
    timezone_name = Column(String(64), nullable=True)
    # When the row became eligible to send (quiet hours / digest slot).
    eligible_at = Column(DateTime(timezone=True), nullable=True)

    # Provenance — which persisted clinical event produced this row.
    source_event_type = Column(String(50), nullable=True)
    source_event_id = Column(Integer, nullable=True)
    plan_version_ref = Column(String(64), nullable=True)
    # The dedup identity, mirrored onto the row. NotificationDedupKey holds
    # the enforcing window; this makes "why was this suppressed / not
    # suppressed" answerable from the notification itself during an audit.
    dedup_key = Column(String(160), nullable=True)

    # ── Delivery state machine (v1096, spec §9) ────────────────────────
    # SEPARATE AXIS from `status`. `status` tracks the READ lifecycle
    # (pending/sent/read); `delivery_state` tracks the DELIVERY ATTEMPT:
    #   queued    -> created, not yet attempted
    #   sent      -> provider accepted it
    #   delivered -> provider confirmed handset receipt (not all support it)
    #   failed    -> attempted, provider rejected/errored, retries exhausted
    #   retrying  -> attempted, failed, eligible for another attempt
    #   skipped   -> deliberately not pushed (in-app only, quiet hours,
    #                daily cap, dedup, preference off)
    # 'skipped' is why a push-suppressed row can never be mistaken for an
    # outage, which was the core §9 defect.
    delivery_state = Column(String(16), default="queued", nullable=True, index=True)
    delivery_channel = Column(String(16), nullable=True)  # 'fcm' | 'apns' | 'in_app'
    delivery_attempts = Column(Integer, default=0, nullable=True)
    last_attempt_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    delivery_error = Column(Text, nullable=True)

    # Alert-style acknowledgement / resolution workflow (v978).
    # Replaces the legacy `alerts` table — `is_resolved=True` corresponds
    # to a doctor closing the clinical event, and `acknowledged_at` to a
    # doctor opening it. Both stay NULL for routine notifications.
    is_resolved = Column(Boolean, default=False, nullable=False)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)

    # ── §18.9 escalation timeout arm (v1097) ───────────────────────────
    # The spec's closed loop is "delivered -> acknowledged -> clinical action
    # -> resolved / escalated". `acknowledged_at` above recorded the happy
    # path; nothing recorded its ABSENCE, so an unacknowledged critical alert
    # had no consequence. These four give it one.
    #
    # `escalation_deadline_at` is stamped AT EMISSION from the per-event
    # timeout in ROUTING_RULES — never from a single global constant, which
    # §18.9 forbids by name. Storing it on the row (rather than recomputing
    # it at sweep time) also means a later policy change cannot retroactively
    # re-arm or disarm alerts that are already in flight.
    escalation_deadline_at = Column(DateTime(timezone=True), nullable=True)
    # Stamped when the sweeper re-routed this row, and the idempotency guard
    # that stops an overlapping sweeper run paging a second clinician twice.
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    escalated_to_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # 0 = still with the original recipient; 1 = escalated once. An integer
    # rather than a flag so a third rung (on-call, clinic admin) needs no
    # further migration.
    escalation_level = Column(Integer, default=0, nullable=True)


@event.listens_for(Notification, "before_insert")
def _stamp_surface_and_deep_link(mapper, connection, target) -> None:
    """Every row gets its surface, actionability and deep link when it is created.

    These were assigned by some writers only: the sync router stamped them inside
    push preparation (skipped on the sync `notify()` path), and direct writers
    (mdt_coordination, alert_compat) never did. A patient's "doctor sent you a message"
    row therefore could not open the message or be filed under Messages
    (backend-o1-patient-notification-no-deeplink). Stamping at insert covers every
    creation path, present and future. A value a writer set explicitly is kept.
    """
    from app.services.notification_surfaces import (
        actionability_for_event,
        build_deep_link,
        surface_for_event,
    )

    if target.category is None:
        target.category = surface_for_event(target.notification_type)
    if target.actionability is None:
        target.actionability = actionability_for_event(target.notification_type)
    if target.deep_link is None:
        target.deep_link = build_deep_link(
            target.reference_type, target.reference_id, target.patient_id
        )


class NotificationCoalesceQueue(Base):
    """Tier 2 doctor events buffered for 15 min then coalesced into one push."""

    __tablename__ = "notification_coalesce_queue"
    __table_args__ = (Index("ix_coalesce_user_created", "user_id", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(50), nullable=False)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    reference_type = Column(String(50), nullable=True)
    reference_id = Column(Integer, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    delivered_at = Column(DateTime(timezone=True), nullable=True, index=True)


class NotificationDigestQueue(Base):
    """Tier 3+4 doctor events buffered until next digest slot (09:00 / 18:00)."""

    __tablename__ = "notification_digest_queue"
    __table_args__ = (Index("ix_digest_user_tier_created", "user_id", "tier", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tier = Column(Integer, nullable=False)  # 3 or 4
    category = Column(String(50), nullable=True)  # 'news' | 'eb_digest' | 'clinical_cases' | etc.
    event_type = Column(String(50), nullable=False)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    reference_type = Column(String(50), nullable=True)
    reference_id = Column(Integer, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    delivered_at = Column(DateTime(timezone=True), nullable=True, index=True)


class NotificationDedupKey(Base):
    """Dedup window guard — `(user_id, event_type, ref_key)` blocked until window expires."""

    __tablename__ = "notification_dedup_keys"
    __table_args__ = (
        UniqueConstraint("user_id", "event_type", "ref_key", name="uq_dedup_user_event_ref"),
        Index("ix_dedup_expires", "expires_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_type = Column(String(50), nullable=False)
    ref_key = Column(String(120), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # §18.12 "duplicates suppressed". The dedup guard used to drop its hits
    # silently, so notification BURDEN — the thing the spec asks us to keep
    # low — was unmeasurable: we could count what we sent but never what we
    # spared the user. Counts from v1097 onward; pre-existing keys start at 0.
    suppressed_count = Column(Integer, default=0, nullable=True)
