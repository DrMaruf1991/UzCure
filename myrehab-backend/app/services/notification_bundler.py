"""Per-patient notification bundling.

A doctor managing 30+ patients receives noisy notification streams when the
same patient triggers several events in quick succession (vitals → adverse
event → adherence drop). The bundler collapses multiple unread doctor
notifications about the same patient within a rolling window into a single
"bundle" row so the bell shows one line per patient rather than ten.

The bundle is built at read time (read-only join) rather than written at
event time. That way no event is lost — every Notification row stays in the
database for audit + history. The doctor endpoint queries the bundle view
when the request opts in (`group_by=patient`).

Hardcoded thresholds for the MVP — promote to NotificationPreference when
telemetry justifies per-doctor tuning.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

# Bundle a patient's notifications when ≥ 3 unread events arrive within the
# window. Smaller streams pass through as individual rows.
BUNDLE_THRESHOLD = 3
# 24h window so historical stale events (e.g. the v979/v980 legacy backfill
# where every alert lands in the same minute) collapse cleanly. Live event
# streams already fan-out across hours, so 24h still bundles "today" rather
# than dragging in week-old rows.
BUNDLE_WINDOW = timedelta(hours=24)


@dataclass
class BundledNotification:
    """Either a single notification or a bundle of N notifications.

    Bundle rows are synthetic: `id` is None, `members` lists the underlying
    Notification ids so the frontend can issue a batch mark-read for all
    members when the bundle is opened.
    """

    is_bundle: bool
    patient_id: Optional[int]
    title: str
    body: str
    priority: str
    created_at: datetime
    members: List[int]
    # Underlying single row (when is_bundle=False)
    single_id: Optional[int] = None
    template_key: Optional[str] = None
    template_params: Optional[Dict[str, Any]] = None
    notification_type: Optional[str] = None
    is_read: bool = False


def _patient_id_from_params(params: Optional[Dict[str, Any]]) -> Optional[int]:
    if not params:
        return None
    pid = params.get("patient_id")
    if isinstance(pid, int):
        return pid
    if isinstance(pid, str) and pid.isdigit():
        return int(pid)
    return None


def bundle_by_patient(
    notifications: Iterable[Any],
    bundle_summary_fn,
    now: Optional[datetime] = None,
) -> List[BundledNotification]:
    """Group a chronologically-sorted notification stream into bundle rows.

    `bundle_summary_fn(items, lang)` is supplied by the endpoint so the
    summary string respects the recipient's language — the bundler stays
    i18n-agnostic.

    Notifications without a recognised patient_id (admin/system events) pass
    through unbundled.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - BUNDLE_WINDOW

    # Stable bucket by patient_id. Newer events go to the front of the
    # bucket so the rendered title shows the most recent severity.
    buckets: Dict[int, List[Any]] = defaultdict(list)
    unbundled: List[Any] = []

    for n in notifications:
        pid = _patient_id_from_params(n.template_params)
        if pid is None or n.created_at < cutoff:
            unbundled.append(n)
            continue
        buckets[pid].append(n)

    out: List[BundledNotification] = []
    for pid, items in buckets.items():
        if len(items) < BUNDLE_THRESHOLD:
            unbundled.extend(items)
            continue
        items.sort(key=lambda x: x.created_at, reverse=True)
        head = items[0]
        out.append(
            BundledNotification(
                is_bundle=True,
                patient_id=pid,
                title="",  # endpoint renders from per_patient_bundle template
                body=bundle_summary_fn(items),
                priority=_highest_priority(items),
                created_at=head.created_at,
                members=[i.id for i in items],
                template_key="per_patient_bundle",
                template_params={
                    "patient_id": pid,
                    "count": len(items),
                },
                notification_type="bundle",
                is_read=all(getattr(i, "read_at", None) for i in items),
            )
        )

    for n in unbundled:
        out.append(
            BundledNotification(
                is_bundle=False,
                patient_id=_patient_id_from_params(n.template_params),
                title=n.title,
                body=n.body,
                priority=n.priority or "normal",
                created_at=n.created_at,
                members=[n.id],
                single_id=n.id,
                template_key=n.template_key,
                template_params=n.template_params,
                notification_type=n.notification_type,
                is_read=bool(getattr(n, "read_at", None)),
            )
        )

    out.sort(key=lambda x: x.created_at, reverse=True)
    return out


_PRIORITY_ORDER = {"critical": 3, "high": 2, "normal": 1}


def _highest_priority(items: Iterable[Any]) -> str:
    best = "normal"
    best_rank = 0
    for n in items:
        p = (n.priority or "normal").lower()
        rank = _PRIORITY_ORDER.get(p, 0)
        if rank > best_rank:
            best_rank = rank
            best = p
    return best
