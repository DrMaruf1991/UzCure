"""What a patient may be told about a notice to their care team: only what happened.

ROOT (2026-10-08). ``notify()`` / ``route_sync`` report a failed or suppressed
notice inside the returned result (``errors``, ``channels_attempted``) and never
raise for it, so a caller that ignores the result cannot tell a delivered notice
from a dropped one. The symptom endpoint ignored the ``symptom_submitted`` result
and always sent the patient "Your doctor was notified"; daily feedback told the
patient "your care team has been notified" before anything was dispatched. Same
class as RC-029 (a check-in review reported as sent without a durable outcome).

This module is the ONE place a patient-facing claim about a care-team notice is
derived, from the router's own outcome:

* ``delivered``   -- a delivery channel (push, ...) succeeded after commit;
* ``inbox``       -- the notice is persisted / queued in the care team's inbox
                     (or an identical notice already is: router dedup);
* ``failed``      -- nothing reached the care team (write error, muted tier,
                     no recipient, not dispatched); logged at ERROR;
* ``unconfirmed`` -- the router raised, so whether the commit landed is unknown;
                     logged at ERROR. Never reported as sent, never as failed.

Each state has its own four-locale template (notification_templates):
``care_team_notice_<state>``. No clinical content, no emergency instruction.
tests/unit/test_patient_notice_claims_are_derived.py refuses any other
patient-facing "notified" claim.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from app.services.notification_router import notify

logger = logging.getLogger(__name__)

DELIVERED = "delivered"
INBOX = "inbox"
FAILED = "failed"
UNCONFIRMED = "unconfirmed"
STATES = (DELIVERED, INBOX, FAILED, UNCONFIRMED)

# Router channel names that are durable rows (inbox), not a delivery to a person.
_INBOX_CHANNELS = frozenset({"db_notification", "coalesce_queued", "digest_queued"})
# Channels about someone other than the care team.
_NOT_CARE_TEAM = frozenset({"caregiver"})


@dataclass(frozen=True)
class CareTeamNotice:
    state: str
    reason: Optional[str] = None

    @property
    def reached_care_team(self) -> bool:
        return self.state in (DELIVERED, INBOX)

    @property
    def template_key(self) -> str:
        return f"care_team_notice_{self.state}"


def classify(result: Any) -> CareTeamNotice:
    """The outcome a router result states. Only committed channels count."""
    if not isinstance(result, dict):
        return CareTeamNotice(FAILED, "no_router_result")
    succeeded = [str(c) for c in result.get("channels_succeeded") or []]
    attempted = [str(c) for c in result.get("channels_attempted") or []]
    errors = [str(e) for e in result.get("errors") or [] if not str(e).startswith("caregiver:")]
    delivered = [c for c in succeeded if c not in _INBOX_CHANNELS | _NOT_CARE_TEAM]
    if delivered:
        return CareTeamNotice(DELIVERED, delivered[0])
    if any(c in _INBOX_CHANNELS for c in succeeded):
        return CareTeamNotice(INBOX, "persisted")
    if "dedup_suppressed" in attempted:
        return CareTeamNotice(INBOX, "already_in_inbox")
    if errors:
        return CareTeamNotice(FAILED, errors[0].split(":", 1)[0])
    if "tier_disabled" in attempted:
        return CareTeamNotice(FAILED, "muted")
    if attempted:
        return CareTeamNotice(FAILED, attempted[0])
    return CareTeamNotice(FAILED, "not_dispatched")


def notify_care_team(db, event_type: str, **kwargs) -> CareTeamNotice:
    """Send a care-team notice in its own transaction and return what happened.

    The caller's pending business changes are committed with it (``notify``'s
    existing commit boundary). A failed or unconfirmed notice is logged at ERROR.
    """
    try:
        result = notify(db, event_type, own_transaction=True, **kwargs)
    except Exception as exc:
        # The commit raised: whether the notice landed is unknown.
        try:
            db.rollback()
        except Exception:  # pragma: no cover - a broken connection stays broken
            pass
        # ERROR with the stack: a notice whose fate is unknown is a clinician who may not
        # have been told, and the cause must be visible (never-swallow invariant, 7bb553e3).
        logger.error("care-team notice UNCONFIRMED event_type=%s reason=%s", event_type,
                     type(exc).__name__, exc_info=True)
        return CareTeamNotice(UNCONFIRMED, type(exc).__name__)
    outcome = classify(result)
    if not outcome.reached_care_team:
        logger.error(
            "care-team notice NOT SENT event_type=%s reason=%s patient_id=%s",
            event_type, outcome.reason, kwargs.get("patient_id"),
        )
    return outcome


def patient_message(notice: CareTeamNotice, lang: Optional[str]) -> str:
    """The patient's sentence for this outcome in ``lang`` (template body, four locales)."""
    from app.services.notification_templates import render

    _, body = render(notice.template_key, lang or "en", {})
    return body
