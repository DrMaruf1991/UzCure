"""Retention/cleanup for ``plan_generation_jobs``.

Each row stores the full generated plan in ``result_json`` (EncryptedJSON) plus
``request_payload``; nothing in any live path reads a job after it reaches a
terminal state (an approved job's plan is COPIED into ``rehab_plans`` by
``plan_writer.write_approved_plan`` — the durable row is self-contained), so
old terminal rows accumulate unboundedly. This module deletes them by age with
a STATUS-AWARE policy:

  * approved / rejected / failed / cancelled
        Terminal history. Deleted once older than ``terminal_days``.
  * succeeded (generated but never approved/rejected)
        A *resumable draft* (the pending-plans inbox reads these). Deleted only
        when ABANDONED — older than ``abandoned_draft_days`` (>> terminal_days).
  * queued / running / approving
        In-flight work. NEVER deleted.

The age is measured from the most recent terminal timestamp for the row
(``approved_at`` / ``rejected_at`` / ``completed_at``), falling back to
``created_at`` so a NULL timestamp can never hide an old row from cleanup.
Published confirmed media retains its job parent because the authenticated
content endpoint uses that exact publication binding. Other aged job rows are
deleted with their dependent draft media and import leases.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, literal
from sqlalchemy.orm import Session

from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan

logger = logging.getLogger(__name__)

# Terminal states whose rows are pure history once aged out.
_TERMINAL_STATES = ("approved", "rejected", "failed", "cancelled")
# A generated-but-unresolved draft. Kept far longer (resume feature reads it).
_DRAFT_STATE = "succeeded"
# In-flight states (queued / running / approving) are never targeted.


def cleanup_plan_generation_jobs(
    db: Session,
    *,
    terminal_days: int,
    abandoned_draft_days: int,
    batch_limit: int = 5000,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Delete aged plan-generation jobs. Returns a per-bucket count summary.

    Args:
        db: active session.
        terminal_days: age (days) after which approved/rejected/failed/cancelled
            rows are deleted, measured from their terminal timestamp.
        abandoned_draft_days: age (days) after which a ``succeeded``-but-never-
            resolved draft is deleted. Must be >= ``terminal_days``.
        batch_limit: max rows deleted per call (keeps the transaction bounded).
        now: injectable clock for testing; defaults to ``datetime.now(utc)``.
    """
    if terminal_days < 1:
        raise ValueError("terminal_days must be >= 1")
    if abandoned_draft_days < terminal_days:
        raise ValueError("abandoned_draft_days must be >= terminal_days")

    now = now or datetime.now(timezone.utc)
    terminal_cutoff = now - timedelta(days=terminal_days)
    draft_cutoff = now - timedelta(days=abandoned_draft_days)
    # Published demonstrations are durable patient content, and their content
    # endpoint still uses the job's exact publication binding. Job deletion
    # cascades media bytes, so retain this parent while any published plan uses
    # one of its confirmed asset identities (independent of old hostname).
    published_media_jobs = (
        db.query(PlanGenerationMedia.job_id)
        .join(
            PlanExercise,
            PlanExercise.video_url.endswith(
                literal("/api/plans/jobs/")
                + PlanGenerationMedia.job_id
                + literal("/media/")
                + PlanGenerationMedia.id
                + literal("/content")
            ),
        )
        .join(RehabPlan, RehabPlan.id == PlanExercise.plan_id)
        .filter(
            PlanGenerationMedia.confirmed_at.isnot(None),
            RehabPlan.is_approved.is_(True),
            RehabPlan.patient_id == PlanGenerationMedia.patient_id,
            RehabPlan.clinic_id == PlanGenerationMedia.clinic_id,
        )
    )

    # Effective terminal timestamp for a row: prefer the state-specific stamp,
    # fall back through completed_at -> created_at so a NULL never hides an old
    # row from cleanup.
    eff_ts = func.coalesce(
        PlanGenerationJob.approved_at,
        PlanGenerationJob.rejected_at,
        PlanGenerationJob.completed_at,
        PlanGenerationJob.created_at,
    )

    # ── 1) Terminal rows older than terminal_cutoff ──
    terminal_ids = [
        row.id
        for row in db.query(PlanGenerationJob.id)
        .filter(
            PlanGenerationJob.status.in_(_TERMINAL_STATES),
            ~PlanGenerationJob.id.in_(published_media_jobs),
            eff_ts < terminal_cutoff,
        )
        .limit(batch_limit)
        .all()
    ]

    # ── 2) Abandoned succeeded drafts older than draft_cutoff ──
    remaining = max(0, batch_limit - len(terminal_ids))
    draft_ids: list[str] = []
    if remaining > 0:
        draft_eff_ts = func.coalesce(
            PlanGenerationJob.completed_at,
            PlanGenerationJob.created_at,
        )
        draft_ids = [
            row.id
            for row in db.query(PlanGenerationJob.id)
            .filter(
                PlanGenerationJob.status == _DRAFT_STATE,
                ~PlanGenerationJob.id.in_(published_media_jobs),
                draft_eff_ts < draft_cutoff,
            )
            .limit(remaining)
            .all()
        ]

    all_ids = terminal_ids + draft_ids
    if not all_ids:
        return {
            "deleted_total": 0,
            "deleted_terminal": 0,
            "deleted_abandoned_drafts": 0,
            "terminal_days": terminal_days,
            "abandoned_draft_days": abandoned_draft_days,
        }

    deleted = (
        db.query(PlanGenerationJob)
        .filter(PlanGenerationJob.id.in_(all_ids))
        .filter(~PlanGenerationJob.id.in_(published_media_jobs))
        .delete(synchronize_session=False)
    )
    db.commit()

    summary = {
        "deleted_total": int(deleted),
        "deleted_terminal": len(terminal_ids),
        "deleted_abandoned_drafts": len(draft_ids),
        "terminal_days": terminal_days,
        "abandoned_draft_days": abandoned_draft_days,
    }
    logger.info(
        "[CRON] plan-job retention: deleted %d (terminal=%d, abandoned_drafts=%d)",
        summary["deleted_total"],
        summary["deleted_terminal"],
        summary["deleted_abandoned_drafts"],
    )
    return summary
