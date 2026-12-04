"""Every notification type a writer stores has a surface, so its row gets category and link.

Rows are stamped at insert (app/models/notification.py before_insert) from
app/services/notification_surfaces.py. test_notification_surfaces.py already requires a
surface for every ROUTING_RULES key; writers that construct rows themselves
(mdt_coordination, notification_jobs digests) bypass the routing table, so their literal
types are enumerated from source here (backend-o1-patient-notification-no-deeplink).
"""

import re
from pathlib import Path

from app.services.notification_surfaces import surface_for_event

_BACKEND = Path(__file__).resolve().parents[2]
_LITERAL = re.compile(r'notification_type="([a-z0-9_]+)"')
_DIGEST_SLOT = re.compile(r'_doctor_digest_dispatch\(slot="([a-z]+)"\)')


def _stored_types() -> set[str]:
    found: set[str] = set()
    for path in (_BACKEND / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        found.update(_LITERAL.findall(text))
        found.update(f"digest_{slot}" for slot in _DIGEST_SLOT.findall(text))
    # "bundle" is an in-memory BundledNotification (notification_bundler.py), never a row.
    found.discard("bundle")
    return found


def test_the_scan_sees_the_direct_writers():
    types = _stored_types()
    assert {"mdt_case_session", "mdt_access_request", "tier2_digest", "digest_morning"} <= types


def test_every_stored_notification_type_has_a_surface():
    unmapped = sorted(t for t in _stored_types() if surface_for_event(t) is None)
    assert unmapped == [], unmapped
