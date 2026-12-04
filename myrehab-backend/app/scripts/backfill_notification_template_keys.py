"""Backfill template_key + template_params for legacy notification rows.

Notifications emitted before v972 (template registry) stored only literal
title + body strings, mostly in English. Patient endpoint now renders
template_key → trilingual but legacy rows fall through that path.

This script inspects every notification without template_key and assigns
one heuristically based on (notification_type, title regex). Where the
title carries a placeholder we can parse (count, ISO timestamp, plan id),
we lift it into template_params; otherwise the template renders with
generic copy. Rows we cannot classify stay untouched — the endpoint
keeps showing their legacy literal.

Idempotent: rows with template_key already set are skipped. Safe to
re-run.

Usage:
  python -m app.scripts.backfill_notification_template_keys --apply
  python -m app.scripts.backfill_notification_template_keys           # dry-run
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Optional, Tuple

from sqlalchemy.orm.attributes import flag_modified

from app.db.database import SessionLocal
from app.models.notification import Notification


# (template_key, parse_fn) by notification_type. Title regex pulls
# placeholders out of the legacy English literal where possible.
_COUNT_RE = re.compile(r"You have (\d+) exercise", re.IGNORECASE)
_ISO_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}[:.]?\d*[+\-Z]?\d*[:]?\d*)")
_PLAN_ID_RE = re.compile(r"Plan #(\d+)", re.IGNORECASE)
_PATIENT_ID_RE = re.compile(r"Patient #(\d+)", re.IGNORECASE)
_DAYS_RE = re.compile(r"(\d+)\s*day", re.IGNORECASE)


def _classify(n: Notification) -> Optional[Tuple[str, dict]]:
    """Return (template_key, params) inferred from row, or None."""
    nt = (n.notification_type or "").lower()
    title = n.title or ""
    body = n.body or ""

    # Teleconsult
    if nt == "teleconsult_booking_response":
        iso_match = _ISO_RE.search(body)
        params = {"appointment_time": iso_match.group(1) if iso_match else ""}
        if "accept" in body.lower() or "accept" in title.lower():
            return "teleconsult_booking_accepted", params
        if "reject" in body.lower() or "declin" in body.lower():
            return "teleconsult_booking_declined", params
        return "teleconsult_booking_accepted", params
    if nt == "teleconsult_invitation":
        iso_match = _ISO_RE.search(body)
        return "teleconsult_booking_request", {
            "patient_name": "",
            "appointment_time": iso_match.group(1) if iso_match else "",
        }
    if nt == "teleconsult_patient_cancelled":
        iso_match = _ISO_RE.search(body)
        return "teleconsult_cancelled_by_patient", {
            "appointment_time": iso_match.group(1) if iso_match else "",
        }

    # Task reminders
    if nt == "task_reminder":
        count_match = _COUNT_RE.search(body)
        if count_match:
            return "task_reminder_with_count", {"count": int(count_match.group(1))}
        return "task_reminder", {}

    # Adherence / resume
    if nt == "adherence_nudge":
        return "resume_reminder", {}
    if nt == "adherence_critical":
        return "adherence_alert_doctor", {"patient_name": ""}

    # Plan
    if nt == "plan_expiring":
        days_match = _DAYS_RE.search(body)
        return "plan_expiring_patient", {
            "days_left": int(days_match.group(1)) if days_match else 0,
        }
    if nt == "plan_update":
        return "plan_reviewed", {}
    if nt == "plan_pending_approval":
        return "plan_pending_ai_approval", {"job_id": ""}

    # Doctor — follow up
    if nt == "follow_up_reminder":
        pid_match = _PATIENT_ID_RE.search(title) or _PATIENT_ID_RE.search(body)
        days_match = _DAYS_RE.search(body)
        if "expired" in title.lower() or "expired" in body.lower():
            return "plan_expired_doctor", {
                "patient_id": int(pid_match.group(1)) if pid_match else 0,
            }
        if "expiring" in title.lower() or "expir" in title.lower():
            return "plan_expiring_doctor", {
                "patient_id": int(pid_match.group(1)) if pid_match else 0,
                "days_left": int(days_match.group(1)) if days_match else 0,
            }
        # generic symptom / vitals submission
        if "symptom" in title.lower():
            return "symptom_submitted", {
                "patient_name": "",
                "severity": "",
                "symptom_type": "",
                "pain_score": "—",
            }
        if "vital" in title.lower():
            return "vitals_submitted", {
                "patient_name": "",
                "hr": "—",
                "sbp": "—",
                "dbp": "—",
                "spo2": "—",
                "temp": "—",
            }
        return None

    if nt == "outcome_no_improvement":
        return "outcome_no_improvement", {
            "patient_name": "",
            "avg_first": "—",
            "avg_second": "—",
        }
    if nt == "documentation_incomplete":
        plan_match = _PLAN_ID_RE.search(title)
        return "documentation_incomplete", {
            "plan_id": int(plan_match.group(1)) if plan_match else 0,
            "issues": "",
        }

    # Vitals / labs alerts
    if nt == "vital_sign_alert":
        if "lab" in title.lower():
            return "critical_lab_alert", {
                "patient_name": "",
                "test_name": "",
                "value": "",
                "unit": "",
                "direction": "",
            }
        return "critical_vitals_alert", {
            "patient_id": 0,
            "alerts": "",
        }
    if nt == "clinical_stagnation":
        return "abnormal_lab_result", {
            "patient_name": "",
            "test_name": "",
            "value": "",
            "unit": "",
            "direction": "",
        }

    # Emergency / escalation
    if nt == "patient_emergency":
        return "emergency_alert", {"emergency_type": ""}
    if nt == "escalation_suggestion":
        return "escalation_needed", {}

    # Adverse events
    if nt == "adverse_event":
        return "adverse_event_doctor", {
            "patient_name": "",
            "event_type": "",
            "severity": "",
        }

    # MDT
    if nt == "mdt_meeting_created":
        return "mdt_meeting_created", {"team_name": "", "meeting_time": ""}
    if nt == "mdt_meeting_updated":
        return "mdt_meeting_updated", {"team_name": "", "meeting_time": ""}
    if nt == "mdt_meeting_cancelled":
        return "mdt_meeting_cancelled", {"team_name": ""}
    if nt == "mdt_meeting_starting":
        return "mdt_meeting_starting_reminder", {"start_time": ""}
    if nt == "mdt_invitation":
        return "mdt_team_invitation", {"team_name": ""}
    if nt == "mdt_note_added":
        return "mdt_note_added", {"snippet": body[:80]}
    if nt == "mdt_chat_message":
        return "mdt_chat_new_message", {"snippet": body[:80]}

    # Legacy unified mdt_meeting bucket — pick subtype from title
    if nt == "mdt_meeting":
        iso_match = _ISO_RE.search(body)
        team_name = ""
        # title looks like "MDT meeting cancelled: Regular" / "MDT meeting invite: Regular"
        if ":" in title:
            team_name = title.split(":", 1)[1].strip()
        if "cancel" in title.lower():
            return "mdt_meeting_cancelled", {"team_name": team_name}
        if "invite" in title.lower() or "created" in title.lower():
            return "mdt_meeting_created", {
                "team_name": team_name,
                "meeting_time": iso_match.group(1) if iso_match else "",
            }
        if "update" in title.lower():
            return "mdt_meeting_updated", {
                "team_name": team_name,
                "meeting_time": iso_match.group(1) if iso_match else "",
            }
        return None

    # Tier digests
    if nt == "tier2_digest":
        return "tier2_digest_summary", {"count": 0}
    if nt == "digest_morning":
        return "digest_morning_summary", {"count": 0}
    if nt == "digest_evening":
        return "digest_evening_summary", {"count": 0}

    # Medication reminder — only path-2 legacy without dose info
    if nt == "medication_reminder":
        return "medication_reminder", {
            "drug_name": title.replace("💊 ", "").split(" — ", 1)[-1].split()[0] if title else "",
            "dose": "",
            "slot": title.split("💊")[-1].split("—")[0].strip() if "—" in title else "",
        }

    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist changes (default: dry-run)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Process at most N rows",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        q = db.query(Notification).filter(Notification.template_key.is_(None))
        if args.limit:
            q = q.limit(args.limit)
        rows = q.all()

        by_type: dict[str, int] = {}
        classified = 0
        unclassified = 0
        for row in rows:
            outcome = _classify(row)
            if outcome is None:
                unclassified += 1
                continue
            tkey, params = outcome
            by_type[tkey] = by_type.get(tkey, 0) + 1
            classified += 1
            if args.apply:
                row.template_key = tkey
                row.template_params = params
                flag_modified(row, "template_params")

        if args.apply:
            db.commit()

        print(f"Inspected: {len(rows)}")
        print(f"Classified: {classified}")
        print(f"Unclassified: {unclassified}")
        print("By template_key:")
        for k in sorted(by_type, key=lambda x: -by_type[x]):
            print(f"  {by_type[k]:>5}  {k}")
        if not args.apply:
            print("\nDRY-RUN — no changes persisted. Re-run with --apply.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
