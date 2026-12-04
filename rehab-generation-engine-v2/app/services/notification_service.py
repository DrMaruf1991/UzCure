"""
Notification Service - Push (FCM v1 + APNS) with an explicit delivery state machine.
Out-of-band SMS / Telegram channels removed; OTP/auth SMS handled separately.

DELIVERY STATE (v1096, spec §9)
-------------------------------
`Notification.status` tracks the READ lifecycle. `Notification.delivery_state`
tracks the DELIVERY ATTEMPT, and they are deliberately separate axes:

    queued -> sent      provider accepted the payload
           -> delivered provider confirmed handset receipt
           -> retrying  attempt failed, another is due
           -> failed    attempt failed, retries exhausted or non-retryable
           -> skipped   deliberately not pushed (in-app only, quiet hours,
                        daily cap, dedup, preference off, no token)

Before v1096 a failed push left the row at `pending` — identical to one that
had never been attempted — so a provider outage was invisible in PostgreSQL.
`skipped` is what keeps a deliberately-suppressed push from ever being counted
as an outage, and `failed` is what makes a real one queryable.
"""

from datetime import datetime, timedelta, timezone
import json
import logging
import re
import threading
from types import SimpleNamespace
from typing import Any, Mapping, NamedTuple, Optional
from sqlalchemy.orm import Session
import httpx

from app.core.config import settings
from app.core.db_thread import db_in_thread, db_in_thread_released
from app.services.notification_identity import PatientNames, stored_params, structural
from app.services.notification_templates import lock_screen_preview, render, resolve_user_lang

logger = logging.getLogger(__name__)

# The handset build declares exactly one notification channel,
# `uzcure_default`. Mobile FCM spec §11 traces the classic "push arrives while
# the app is open, nothing once it is closed" symptom to a channel_id the app
# does not know — when the app is closed it is Android, not the app, that draws
# the notification, and it looks this channel up by name. `ic_notification` is
# the white silhouette the build ships; Android renders a coloured icon in the
# status bar as a black square.
_ANDROID_NOTIFICATION = {
    "channel_id": "uzcure_default",
    "icon": "ic_notification",
    "color": "#155EEF",
}

# Tap targets the patient handset understands (mobile FCM spec §6). It accepts
# ONLY these six values and ignores anything else, so this deliberately maps
# patient event types alone: a doctor-app event finds no entry, sends no
# `route`, and opens normally. Adding a key here is how a new event type gets
# a tap target — there is no default on purpose.
_MOBILE_ROUTES = {
    # Emergencies — the safety check screen.
    "escalation_suggestion": "/safety-check",
    "drug_interaction_warning": "/safety-check",
    "abnormal_vital_alert": "/safety-check",
    "severe_symptom_alert": "/safety-check",
    # The plan itself changed.
    "plan_delivered": "/tab-second",
    "plan_revised": "/tab-second",
    "plan_update": "/tab-second",
    "plan_expiring": "/tab-second",
    # Anything a human sent, or a scheduled human encounter.
    "doctor_message_to_patient": "/tab-inbox",
    "teleconsult_booking_response": "/tab-inbox",
    "teleconsult_reminder_patient": "/tab-inbox",
    "doctor_assigned": "/tab-inbox",
    "doctor_unassigned": "/tab-inbox",
    # Today: what the patient is meant to do now.
    "checkin_reminder": "/",
    "task_reminder": "/",
    "medication_reminder": "/",
    "medication_missed": "/",
    "medication_added": "/",
    "medication_changed": "/",
    "medication_deactivated": "/",
    "adherence_nudge": "/",
    "tomorrow_preview": "/",
    # Progress.
    "progress_achievement": "/tab-third",
}


# A push is retried at most this many times in total (initial attempt
# included) before the row is parked at `failed`. Kept small: a clinical
# notification that is three attempts stale is better escalated by the
# §18.9 sweeper than re-pushed indefinitely.
MAX_DELIVERY_ATTEMPTS = 3


class PushOutcome(NamedTuple):
    """Result of ONE delivery attempt against ONE provider.

    `retryable` distinguishes a transient provider fault (429/5xx/network,
    worth another attempt) from a permanent one (unregistered token, bad
    payload, missing credentials) where retrying only burns quota.
    """

    ok: bool
    channel: Optional[str]
    error: Optional[str] = None
    retryable: bool = False
    # The PROVIDER says this token will never work again (FCM UNREGISTERED /
    # SENDER_ID_MISMATCH, APNS 410 Gone / BadDeviceToken). Distinct from
    # `retryable=False`, which also covers our own misconfiguration: a missing
    # credential must NOT wipe every user's token. Only this flag clears one.
    token_dead: bool = False


# APNS provider JWTs stay valid for an hour and Apple rejects clients that
# mint them more often than ~once per 20 minutes. Cached process-wide.
_APNS_TOKEN_LOCK = threading.Lock()
_apns_token_cache: dict[str, Any] = {"token": None, "issued_at": None}

# Google service-account credentials for FCM v1, cached process-wide for the
# same reason. `creds.refresh()` is a full OAuth round trip and used to run on
# EVERY push, doubling the latency and the failure surface of every
# notification. The token is good for an hour; google-auth tracks its own
# expiry, so we refresh only when it says so.
_FCM_CREDS_LOCK = threading.Lock()
_fcm_creds_cache: dict[str, Any] = {"creds": None}


class NotificationService:
    def __init__(self, db: Session):
        self.db = db
        self.fcm_key = settings.FCM_SERVER_KEY or None

    async def send_notification(
        self,
        user_id: int,
        title: str = "",
        body: str = "",
        notification_type: str = "general",
        priority: str = "normal",
        reference_type: Optional[str] = None,
        reference_id: Optional[int] = None,
        template_key: Optional[str] = None,
        template_params: Optional[Mapping[str, Any]] = None,
        push: bool = True,
        patient_id: Optional[int] = None,
        # ── Canonical record fields (v1096, spec §13) ──────────────────
        category: Optional[str] = None,
        actionability: Optional[str] = None,
        reason: Optional[str] = None,
        deep_link: Optional[str] = None,
        source_event_type: Optional[str] = None,
        source_event_id: Optional[int] = None,
        plan_version_ref: Optional[str] = None,
        dedup_key: Optional[str] = None,
        dedup_minutes: Optional[int] = None,
        skip_reason: Optional[str] = None,
        # ── §18.9 escalation arm (v1097) ───────────────────────────────
        # Absolute deadline for acknowledgement, resolved by the ROUTER from
        # the per-event `ack_timeout_minutes`. Passed in rather than derived
        # here because this method does not know the routing rule, and §18.9
        # forbids a single universal timeout — so there is no correct default
        # for this layer to invent. None means "not an escalation candidate".
        escalation_deadline_at: Optional[datetime] = None,
    ) -> dict:
        """Persist notification row + dispatch push.

        Two emission modes:
        - **Template-driven (preferred)**: caller passes `template_key`
          (+ optional `template_params`). DB stores both the key/params and
          a rendered EN fallback so legacy clients still surface text.
        - **Literal (legacy)**: caller passes `title`/`body`. Stored as-is;
          patient endpoint will not translate.

        Push payload renders in the recipient's `preferred_language` so the
        FCM/APNS string matches the in-app language.

        `push=False` keeps the durable in-app row and records the attempt as
        `skipped` with `skip_reason`, so a suppressed push is auditable and
        can never be mistaken for a delivery failure.

        The database work runs in the threadpool on this service's session:
        the scheduler's tier-2 and digest jobs await this on the event loop.
        Each of its two transactions commits before the next step, so none is
        open across the provider call (P2-T18).
        """
        from app.services.notification_delivery_scope import recipient_delivery_scope

        def stage():
            """The durable row, committed. Returns `(notif, prefs, skip reason,
            _deliver arguments)`; the arguments are plain values."""
            with recipient_delivery_scope(self.db, user_id):
                from app.models.notification import Notification, NotificationPreference

                prefs = (
                    self.db.query(NotificationPreference)
                    .filter(NotificationPreference.user_id == user_id)
                    .first()
                )

                # W6-3: the row never holds the patient's name; it keeps the
                # patient by id and every reader resolves the name at render time.
                params_dict, row_patient_id = structural(template_params, patient_id)

                # Stored title/body use EN as the durable fallback. Patient endpoint
                # re-renders to the user's lang at read time.
                if template_key:
                    stored_title, stored_body = render(
                        template_key,
                        "en",
                        stored_params(params_dict),
                        fallback_title=title,
                        fallback_body=body,
                    )
                else:
                    stored_title, stored_body = title, body

                # Resolve once — used for the push render AND persisted on the row so
                # the audit can see what the recipient would have read.
                push_lang = resolve_user_lang(self.db, user_id)
                tz_name = self._resolve_user_timezone(user_id)

                now = datetime.now(timezone.utc)
                notif = Notification(
                    user_id=user_id,
                    patient_id=row_patient_id,
                    title=(stored_title or "")[:200],
                    body=stored_body or "",
                    template_key=template_key,
                    template_params=params_dict,
                    notification_type=notification_type,
                    priority=priority,
                    reference_type=reference_type,
                    reference_id=reference_id,
                    status="pending",
                    # Canonical record (§13). `category` falls back to the routing
                    # table so the surface is authoritative even for callers that
                    # have not been migrated to pass it explicitly.
                    category=category or _category_for(notification_type),
                    actionability=actionability or _actionability_for(notification_type),
                    reason=reason,
                    deep_link=deep_link or _deep_link_for(reference_type, reference_id, patient_id),
                    locale=push_lang,
                    timezone_name=tz_name,
                    eligible_at=now,
                    source_event_type=source_event_type,
                    source_event_id=source_event_id,
                    plan_version_ref=plan_version_ref,
                    dedup_key=dedup_key,
                    delivery_state="queued",
                    delivery_attempts=0,
                    escalation_deadline_at=escalation_deadline_at,
                    escalation_level=0,
                )
                self.db.add(notif)
                from app.services.patient_education_authority import notification_is_authorized, REVIEW_REQUIRED
                if not notification_is_authorized(self.db, notif):
                    self.db.commit()
                    return notif, prefs, REVIEW_REQUIRED, None
                if dedup_minutes and dedup_key:
                    from app.services.notification_dedup import record_delivery_receipt

                    record_delivery_receipt(
                        self.db,
                        user_id=user_id,
                        event_type=notification_type,
                        ref_key=dedup_key,
                        minutes=dedup_minutes,
                    )
                # Commit BEFORE any provider call: §22.1 requires the clinical event to
                # survive a provider failure. This ordering is the whole guarantee.
                self.db.commit()

                if template_key:
                    push_title, push_body = render(
                        template_key,
                        push_lang,
                        PatientNames(self.db).params(params_dict, row_patient_id, push_lang),
                        fallback_title=stored_title,
                        fallback_body=stored_body,
                    )
                else:
                    push_title, push_body = stored_title, stored_body

                if not push:
                    return notif, prefs, skip_reason or "in_app_only", None
                if not prefs or not prefs.push_enabled:
                    return notif, prefs, "push_disabled" if prefs else "no_preferences", None
                if not prefs.push_token:
                    return notif, prefs, "no_push_token", None
                target = SimpleNamespace(
                    user_id=prefs.user_id,
                    push_token=prefs.push_token,
                    push_platform=prefs.push_platform,
                )
                return notif, prefs, None, (
                    target,
                    push_title,
                    push_body,
                    self._push_data(notif),
                    lock_screen_preview(template_key, push_lang, push_title, push_body),
                )

        notif, prefs, skipped, message = await db_in_thread(stage)
        outcome = None if skipped else await self._deliver(*message)

        def record() -> dict:
            with recipient_delivery_scope(self.db, user_id):
                channels_sent: list[str] = []
                if skipped:
                    self._mark_skipped(notif, skipped)
                else:
                    self._apply_outcome(notif, outcome)
                    if outcome.token_dead:  # _deliver blanked only the snapshot's
                        prefs.push_token = None
                        prefs.push_platform = None
                    if outcome.ok and outcome.channel:
                        channels_sent.append(
                            "push" if outcome.channel == "fcm" else outcome.channel
                        )

                self.db.commit()

                return {
                    "notification_id": notif.id,
                    "channels": channels_sent,
                    "delivery_state": notif.delivery_state,
                }

        return await db_in_thread(record)

    # ─── Delivery bookkeeping ───────────────────────────────────────────

    def _resolve_user_timezone(self, user_id: int) -> str:
        """Recipient IANA zone, falling back to the clinic default (§7)."""
        from app.services.time_policy import user_timezone_name

        return user_timezone_name(self.db, user_id)

    def _mark_skipped(self, notif, reason: str) -> None:
        """Record a deliberate non-send. NOT a failure — see module docstring."""
        notif.delivery_state = "skipped"
        notif.delivery_channel = "in_app"
        notif.delivery_error = reason

    def _apply_outcome(self, notif, outcome: PushOutcome) -> None:
        notif.delivery_attempts = (notif.delivery_attempts or 0) + 1
        self._record_outcome(notif, outcome)

    def _record_outcome(self, notif, outcome: PushOutcome) -> None:
        """Write one attempt's result onto a row that has already counted it."""
        notif.last_attempt_at = datetime.now(timezone.utc)
        notif.delivery_channel = outcome.channel

        if outcome.ok:
            notif.delivery_state = "sent"
            if notif.status in (None, "pending"):  # not if it was read while in flight
                notif.status = "sent"
            notif.sent_at = notif.last_attempt_at
            notif.delivery_error = None
            return

        notif.delivery_error = (outcome.error or "unknown")[:500]
        if outcome.retryable and notif.delivery_attempts < MAX_DELIVERY_ATTEMPTS:
            notif.delivery_state = "retrying"
        else:
            notif.delivery_state = "failed"
        logger.warning(
            "[Push] %s attempt %s -> %s (%s)",
            outcome.channel,
            notif.delivery_attempts,
            notif.delivery_state,
            notif.delivery_error,
        )

    async def _deliver(
        self,
        prefs,
        title: str,
        body: str,
        data: Optional[dict] = None,
        preview: Optional[tuple] = None,
    ) -> PushOutcome:
        """Dispatch to the platform the recipient's token belongs to.

        Every push — first attempt and sweeper retry alike — routes through
        here, which is why the dead-token cleanup lives here and not at the
        call sites: one guard covers both paths. A prepared push passes a
        snapshot from `prepare_retry` and no session; its record transaction
        persists the clearing (notification_push_delivery._record).
        """
        # The provider's "notification" block is the LOCK SCREEN PREVIEW, shown by
        # the OS on a locked device to whoever is holding it. `preview` is the
        # redacted pair; the caller computes it because only the caller knows which
        # template this is. Failing closed matters more here than a nice preview:
        # no preview means we cannot vouch for the text, so it does not go out.
        # The full title/body are unaffected in the app, which fetches them by the
        # notification_id in `data`.
        if preview is None:
            from app.services.notification_templates import lock_screen_preview

            preview = lock_screen_preview(None, None, title, body)
        preview_title, preview_body = preview

        platform = (getattr(prefs, "push_platform", None) or "fcm").lower()
        if platform == "apns":
            outcome = await self._send_apns(prefs.push_token, preview_title, preview_body, data)
        else:
            outcome = await self._send_fcm(prefs.push_token, preview_title, preview_body, data)

        if outcome.token_dead:
            # The app was uninstalled or the token was reissued. Left in place
            # it would fail identically forever, and every one of those
            # failures would land in `delivery_state='failed'` — the metric
            # that is supposed to mean "the provider is down". Clearing it
            # turns the next send into an honest `skipped/no_push_token`.
            logger.info(
                "[Push] clearing dead %s token for user %s (%s)",
                outcome.channel,
                prefs.user_id,
                outcome.error,
            )
            prefs.push_token = None
            prefs.push_platform = None

        return outcome

    @staticmethod
    def _push_data(notif) -> dict:
        """Handset payload for the notification tap target.

        `deep_link` is already resolved server-side on the row (§22.17); until
        now it was never actually SENT, so a tapped push could only ever open
        the app's home screen. FCM requires every `data` value be a string.

        `deep_link` and `route` are not duplicates. `deep_link` is a clinician
        WEB route (`/patients/12`, `/notifications/45`) built by
        `build_deep_link`; the handset navigates by `route` and knows only the
        tab targets in `_MOBILE_ROUTES`. Both ride along — each app reads its
        own key.
        """
        route = _MOBILE_ROUTES.get(notif.notification_type or "")
        return {
            "notification_id": str(notif.id),
            "deep_link": notif.deep_link or "",
            "type": notif.notification_type or "",
            "category": notif.category or "",
            "priority": notif.priority or "normal",
            # Omitted rather than defaulted when unmapped: the app ignores a
            # route it does not recognise and opens on its last screen, which
            # is the documented fallback and better than forcing a wrong tab.
            **({"route": route} if route else {}),
        }

    def prepare_retry(self, notif) -> Optional[tuple]:
        """The database half of a prepared push, run inside the claim
        transaction: `(target, title, body, data)` as plain values for
        `_deliver`, or None with the row parked when there is nothing to send to.
        """
        from app.models.notification import NotificationPreference
        from app.services.patient_education_authority import notification_is_authorized, REVIEW_REQUIRED

        if not notification_is_authorized(self.db, notif):
            self._mark_skipped(notif, REVIEW_REQUIRED)
            return None

        prefs = (
            self.db.query(NotificationPreference)
            .filter(NotificationPreference.user_id == notif.user_id)
            .first()
        )
        if not prefs or not prefs.push_enabled or not prefs.push_token:
            # The recipient turned push off (or the token was revoked) between
            # attempts. Park it — nothing to retry against.
            self._mark_skipped(notif, "no_push_token_on_retry")
            return None

        lang = resolve_user_lang(self.db, notif.user_id)
        if notif.template_key:
            title, body = render(
                notif.template_key,
                lang,
                PatientNames(self.db).params(notif.template_params, notif.patient_id, lang),
                fallback_title=notif.title,
                fallback_body=notif.body,
            )
        else:
            title, body = notif.title, notif.body

        # A snapshot, not the row: the send runs after this session is gone.
        target = SimpleNamespace(
            user_id=prefs.user_id, push_token=prefs.push_token, push_platform=prefs.push_platform
        )
        return (
            target,
            title,
            body,
            self._push_data(notif),
            lock_screen_preview(notif.template_key, lang, title, body),
        )

    # ─── FCM ────────────────────────────────────────────────────────────

    async def _send_fcm(
        self, token: str, title: str, body: str, data: Optional[dict] = None
    ) -> PushOutcome:
        """FCM v1 API (preferred) with legacy fallback."""
        _fcm_project = settings.FCM_PROJECT_ID or None
        _gcp_creds = settings.FCM_CREDENTIALS_JSON or settings.GOOGLE_APPLICATION_CREDENTIALS
        if _gcp_creds and _fcm_project:
            return await self._send_fcm_v1(token, title, body, _fcm_project, data)
        if not self.fcm_key:
            return PushOutcome(False, "fcm", "fcm_not_configured", retryable=False)
        logger.warning(
            "[FCM] Using deprecated legacy API. Set GOOGLE_APPLICATION_CREDENTIALS + FCM_PROJECT_ID."
        )
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://fcm.googleapis.com/fcm/send",
                    headers={
                        "Authorization": f"key={self.fcm_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "to": token,
                        "notification": {"title": title, "body": body},
                        **({"data": data} if data else {}),
                    },
                )
                if resp.status_code == 200:
                    # The legacy endpoint reports a dead token in the BODY of a
                    # 200, not via the status code.
                    if _LEGACY_DEAD_TOKEN_RE.search(resp.text or ""):
                        return PushOutcome(
                            False, "fcm", "unregistered", retryable=False, token_dead=True
                        )
                    return PushOutcome(True, "fcm")
                return PushOutcome(
                    False,
                    "fcm",
                    f"http_{resp.status_code}",
                    retryable=_is_retryable_status(resp.status_code),
                )
        except Exception as exc:
            return PushOutcome(False, "fcm", f"transport: {exc}", retryable=True)

    async def _send_fcm_v1(
        self,
        token: str,
        title: str,
        body: str,
        project_id: str,
        data: Optional[dict] = None,
    ) -> PushOutcome:
        """FCM HTTP v1 API using Google service account OAuth2."""
        try:
            creds = _fcm_credentials()
        except ImportError:
            return PushOutcome(False, "fcm", "google_auth_missing", retryable=False)
        except Exception as exc:  # noqa: BLE001 - bad key material, not transport
            # A malformed key is OUR misconfiguration, not a transient fault:
            # retrying cannot fix it and would only burn the sweeper's budget.
            return PushOutcome(False, "fcm", f"fcm_credentials_invalid: {exc}", retryable=False)

        android: dict[str, Any] = {"notification": dict(_ANDROID_NOTIFICATION)}
        message: dict[str, Any] = {
            "token": token,
            "notification": {"title": title, "body": body},
            "android": android,
        }
        if data:
            message["data"] = data
            if data.get("priority") == "critical":
                # Safety alerts must survive Doze / App Standby; normal
                # priority lets Android defer them to the next maintenance
                # window, which for a clinical escalation is unusable.
                android["priority"] = "high"
                message["apns"] = {"headers": {"apns-priority": "10"}}

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send",
                    headers={
                        "Authorization": f"Bearer {creds.token}",
                        "Content-Type": "application/json",
                    },
                    json={"message": message},
                )
                if resp.status_code == 200:
                    return PushOutcome(True, "fcm")
                detail = resp.text[:200]
                return PushOutcome(
                    False,
                    "fcm",
                    f"http_{resp.status_code}: {detail}",
                    retryable=_is_retryable_status(resp.status_code),
                    token_dead=_is_dead_token_response(resp.status_code, resp.text or ""),
                )
        except Exception as exc:
            return PushOutcome(False, "fcm", f"transport: {exc}", retryable=True)

    # ─── APNS ───────────────────────────────────────────────────────────

    async def _send_apns(
        self, device_token: str, title: str, body: str, data: Optional[dict] = None
    ) -> PushOutcome:
        """APNS over HTTP/2 with an ES256 provider JWT (v1096).

        Previously a stub that logged and returned False, so every iOS
        recipient silently received nothing while the row read `pending` —
        the §9 finding this replaces. When APNS is not configured the attempt
        now fails EXPLICITLY and non-retryably, which surfaces in
        `delivery_state='failed'` with reason `apns_not_configured`.
        """
        jwt_token = _apns_provider_token()
        if jwt_token is None:
            return PushOutcome(False, "apns", "apns_not_configured", retryable=False)

        host = "api.sandbox.push.apple.com" if settings.APNS_USE_SANDBOX else "api.push.apple.com"
        try:
            async with httpx.AsyncClient(http2=True, timeout=10.0) as client:
                resp = await client.post(
                    f"https://{host}/3/device/{device_token}",
                    headers={
                        "authorization": f"bearer {jwt_token}",
                        "apns-topic": settings.APNS_BUNDLE_ID,
                        "apns-push-type": "alert",
                        "apns-priority": "10",
                    },
                    json={
                        "aps": {
                            "alert": {"title": title, "body": body},
                            "sound": "default",
                        },
                        # Custom keys ride alongside `aps` at the top level —
                        # APNS has no separate data envelope the way FCM does.
                        **(data or {}),
                    },
                )
                if resp.status_code == 200:
                    return PushOutcome(True, "apns")
                # 410 Gone / 400 BadDeviceToken are permanent AND mean the
                # token itself is dead, not that Apple is unwell.
                detail = resp.text or ""
                return PushOutcome(
                    False,
                    "apns",
                    f"http_{resp.status_code}: {detail[:200]}",
                    retryable=_is_retryable_status(resp.status_code),
                    token_dead=(resp.status_code == 410 or "BadDeviceToken" in detail),
                )
        except ImportError:
            # httpx raises this when the `h2` extra is absent.
            return PushOutcome(False, "apns", "http2_support_missing", retryable=False)
        except Exception as exc:
            return PushOutcome(False, "apns", f"transport: {exc}", retryable=True)

    # ─── Convenience emitters ───────────────────────────────────────────

    async def send_task_reminder(self, patient_id: int) -> dict:
        from app.models.patient import Patient

        patient = await db_in_thread_released(
            self.db, lambda: self.db.query(Patient).filter(Patient.id == patient_id).first()
        )
        if not patient or not patient.user_id:
            return {"error": "Patient not found"}
        return await self.send_notification(
            user_id=patient.user_id,
            notification_type="task_reminder",
            priority="normal",
            template_key="task_reminder",
            template_params={},
        )

    async def send_alert_notification(
        self, doctor_user_id: int, patient_id: int, alert_type: str
    ) -> dict:
        # W6-3: by patient id; the name is resolved whenever the notice is shown.
        return await self.send_notification(
            user_id=doctor_user_id,
            notification_type="alert",
            priority="high",
            template_key="patient_alert_doctor",
            template_params={"patient_id": patient_id, "alert_type": alert_type},
            patient_id=patient_id,
        )


# ─── Module helpers ─────────────────────────────────────────────────────


# FCM's legacy endpoint reports a dead token inside a 200 response body.
_LEGACY_DEAD_TOKEN_RE = re.compile(r"NotRegistered|InvalidRegistration")

# FCM v1 error statuses that mean THIS TOKEN is finished. SENDER_ID_MISMATCH is
# included deliberately: it means the token belongs to a different Firebase
# project, so it will never be deliverable by us no matter how often we retry.
_FCM_DEAD_TOKEN_RE = re.compile(r"UNREGISTERED|SENDER_ID_MISMATCH")


def _is_dead_token_response(status_code: int, text: str) -> bool:
    """Distinguish 'this token is dead' from 'this request was bad'.

    A 400 INVALID_ARGUMENT is NOT treated as a dead token: it is far more often
    a malformed payload on our side, and wiping the user's token because we
    sent a bad message would turn one bug into silent, permanent push loss.
    """
    return status_code == 404 or bool(_FCM_DEAD_TOKEN_RE.search(text))


def _fcm_credentials():
    """Cached Google service-account credentials for FCM HTTP v1.

    Prefers `FCM_CREDENTIALS_JSON` (the JSON itself, delivered as a Key Vault
    reference) over `GOOGLE_APPLICATION_CREDENTIALS` (a filesystem path). App
    Service containers have an ephemeral filesystem and both services run the
    same image, so the path form would mean writing a private key to disk from
    two different start scripts.
    """
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request as AuthRequest

    scopes = ["https://www.googleapis.com/auth/firebase.messaging"]
    with _FCM_CREDS_LOCK:
        creds = _fcm_creds_cache.get("creds")
        if creds is None:
            if settings.FCM_CREDENTIALS_JSON:
                creds = service_account.Credentials.from_service_account_info(
                    json.loads(settings.FCM_CREDENTIALS_JSON), scopes=scopes
                )
            else:
                creds = service_account.Credentials.from_service_account_file(
                    settings.GOOGLE_APPLICATION_CREDENTIALS, scopes=scopes
                )
            _fcm_creds_cache["creds"] = creds
        if not creds.valid:
            creds.refresh(AuthRequest())
        return creds


def _is_retryable_status(status_code: int) -> bool:
    """429 and 5xx are transient; 4xx otherwise means the request was wrong."""
    return status_code == 429 or status_code >= 500


def _apns_provider_token() -> Optional[str]:
    """Signed ES256 provider JWT, cached for 50 minutes.

    Returns None when APNS is not fully configured — the caller turns that
    into an explicit non-retryable failure rather than a silent no-op.
    """
    if not (
        settings.APNS_AUTH_KEY_PATH
        and settings.APNS_KEY_ID
        and settings.APNS_TEAM_ID
        and settings.APNS_BUNDLE_ID
    ):
        return None

    with _APNS_TOKEN_LOCK:
        issued = _apns_token_cache.get("issued_at")
        now = datetime.now(timezone.utc)
        if _apns_token_cache.get("token") and issued and now - issued < timedelta(minutes=50):
            return _apns_token_cache["token"]

        try:
            import jwt as pyjwt

            with open(settings.APNS_AUTH_KEY_PATH, "r", encoding="utf-8") as fh:
                private_key = fh.read()

            token = pyjwt.encode(
                {"iss": settings.APNS_TEAM_ID, "iat": int(now.timestamp())},
                private_key,
                algorithm="ES256",
                headers={"kid": settings.APNS_KEY_ID},
            )
            _apns_token_cache["token"] = token
            _apns_token_cache["issued_at"] = now
            return token
        except Exception as exc:
            logger.error("[APNS] provider token mint failed: %s", exc)
            return None


def _category_for(notification_type: str) -> Optional[str]:
    """Map an event type onto its §18.2 surface via the routing table."""
    try:
        from app.services.notification_surfaces import surface_for_event

        return surface_for_event(notification_type)
    except Exception:
        return None


def _actionability_for(notification_type: str) -> Optional[str]:
    try:
        from app.services.notification_surfaces import actionability_for_event

        return actionability_for_event(notification_type)
    except Exception:
        return None


def _deep_link_for(
    reference_type: Optional[str],
    reference_id: Optional[int],
    patient_id: Optional[int],
) -> Optional[str]:
    try:
        from app.services.notification_surfaces import build_deep_link

        return build_deep_link(reference_type, reference_id, patient_id)
    except Exception:
        return None
