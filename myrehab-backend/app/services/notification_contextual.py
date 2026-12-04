"""Keep scheduler compatibility without calendar-driven clinical prescriptions."""
import logging

logger = logging.getLogger(__name__)


async def smart_contextual_notification_job():
    """Patient advice belongs to the evidence-grounded, reviewed plan delivery."""
    logger.info("[CRON-NOTIF] Contextual advice skipped: reviewed patient evidence required")
    return {"sent": 0, "reason": "patient_evidence_review_required"}
