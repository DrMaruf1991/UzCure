"""Make the SMS outbox state its own condition.

WHY THIS EXISTS
---------------
SMS delivery failed for ELEVEN DAYS and nothing reported it. Read off the
production database on 2026-08-07:

    sms_jobs by status : dead_letter 148, sent 8      (95% failure)
    93 jobs            : "template validation failed(1): message does not match
                          template pattern. Expected pattern: UzCure saytiga
                          kirish uchun tasdiqlash kodingiz %w+ ..."
    oldest failure     : 2026-07-27

`/health` already reports on PHI at rest, doctor-assignment guarding, the
prompt sanitiser, RLS and the LLM preflight. It said nothing about the outbox,
so a queue in which 95% of messages died was indistinguishable from a healthy
one. The defect was found only because someone happened to query the table.

Account-setup links are how a clinician or patient first gets into the platform.
Silently failing them is not a background inconvenience: those people simply
never arrive, and no one is told.

WHAT IT REPORTS
    dead_letter_rate over a RECENT window, not all time. A lifetime ratio is
    dominated by history and would stay red long after a fix, which trains
    people to ignore it — the same reason `assignment_guard` deliberately does
    not flag status-less queries.

    `ok` is False when the recent failure rate crosses the threshold AND enough
    messages were attempted for the rate to mean anything. Two failures out of
    two is not evidence of an outage; 93 out of 98 is.

    `last_error` is included because "the outbox is failing" without the reason
    costs the next person the same database session this cost.

DELIBERATELY READ-ONLY and best-effort: a health probe must never fail on its
own instrumentation, and must never be the reason a request errors.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Look at recent traffic only. Long enough to survive a quiet weekend, short
# enough that a fixed outbox goes green without waiting out its own history.
WINDOW_DAYS = 7

# Below this many attempts in the window, a rate is noise and `ok` stays True.
MIN_ATTEMPTS = 5

# 30% of recent sends dead-lettering is not a bad phone number, it is a fault.
DEAD_LETTER_THRESHOLD = 0.30


def audit(db: Any) -> dict[str, Any]:
    """Condition of the SMS outbox over the recent window."""
    try:
        from sqlalchemy import text

        row = db.execute(
            text(
                f"""
                SELECT
                  count(*)                                              AS attempted,
                  count(*) FILTER (WHERE status = 'dead_letter')        AS dead,
                  count(*) FILTER (WHERE status = 'sent')               AS sent,
                  count(*) FILTER (WHERE status IN ('queued','sending')) AS pending
                FROM sms_jobs
                WHERE created_at > now() - interval '{WINDOW_DAYS} days'
                """
            )
        ).first()
    except Exception:  # pragma: no cover - table missing or DB unavailable
        logger.exception("sms_outbox_audit_failed")
        return {"ok": None, "error": "unavailable"}

    attempted = int(row.attempted or 0)
    dead = int(row.dead or 0)
    sent = int(row.sent or 0)
    pending = int(row.pending or 0)

    # Only completed attempts can express a failure rate; a queued message has
    # not failed yet and counting it as success would hide a growing backlog.
    completed = dead + sent
    rate = (dead / completed) if completed else 0.0

    out: dict[str, Any] = {
        "window_days": WINDOW_DAYS,
        "attempted": attempted,
        "sent": sent,
        "dead_letter": dead,
        "pending": pending,
        "dead_letter_rate": round(rate, 3),
        # Enough traffic to judge, and too much of it failing.
        "ok": not (completed >= MIN_ATTEMPTS and rate >= DEAD_LETTER_THRESHOLD),
    }

    # The reason, not just the count — otherwise diagnosing it costs a database
    # session, which is exactly what this exists to save.
    if dead:
        try:
            from sqlalchemy import text as _t

            err = db.execute(
                _t(
                    f"""
                    SELECT left(coalesce(last_error,''), 160) AS e, count(*) AS n
                    FROM sms_jobs
                    WHERE status = 'dead_letter'
                      AND created_at > now() - interval '{WINDOW_DAYS} days'
                    GROUP BY 1 ORDER BY 2 DESC LIMIT 1
                    """
                )
            ).first()
            if err and err.e:
                out["top_error"] = err.e
                out["top_error_count"] = int(err.n)
        except Exception:  # pragma: no cover
            pass

    return out
