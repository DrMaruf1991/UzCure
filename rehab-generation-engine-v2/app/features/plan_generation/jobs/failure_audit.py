"""Failure auditing for the V2 plan-generation worker.

The worker records *successful* generations in the evidence ledger
(`write_ledger_entry`, which needs a `GenerationOutcome`). Its failure paths,
however, previously wrote nothing to the medico-legal ``ai_audit_logs`` ledger —
a failed AI generation existed only as a row in the operational job table. That
left a forensic gap: "did the engine ever attempt a plan for this patient, and
why did it fail?" was not answerable from the tamper-evident clinical ledger.

This module closes that gap. It writes a single ``status="failed"`` row to
``ai_audit_logs`` via the canonical ``audit_service.log`` writer (so the row is
picked up by the existing hash-chainer like every other clinical-ledger entry).

Two hard constraints:

* **PHI-safe.** ``ai_audit_logs`` JSON columns are not encrypted at rest, so the
  raw payload (which carries case history) is *never* stored. Only the job id
  and the failure code go into ``input_data``. The ``error_message`` is the same
  short code/message already persisted on the job row — no new PHI surface.
* **Best-effort / non-fatal.** A failure-audit write must never crash the worker
  or mask the original error. The async entrypoint swallows and logs any
  exception; the job has already been marked failed (the operational record), so
  a missing audit row degrades gracefully.

It lives in its own module (rather than inline in ``worker.py``) so it can be
unit-tested without importing the worker's LLM-provider import chain.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread

logger = logging.getLogger(__name__)

# action_type pairs with the existing "generation_started" event (see
# audit_service.log_generation_start). String(50) column — keep it short.
GENERATION_FAILED_ACTION = "generation_failed"

# error_message is Text, but cap it so a pathological message can't bloat the row.
_MAX_ERROR_MESSAGE = 1000


def write_failure_audit(
    db: Session,
    *,
    payload: dict[str, Any],
    job_id: str,
    code: str,
    message: str,
) -> None:
    """Write one failed-generation row to ``ai_audit_logs`` (sync; runs in a thread).

    PHI-free by construction: ``input_data`` carries only the job id, the failure
    code and the LLM contract version; the raw ``payload`` (case history) is
    intentionally not persisted.
    """
    # Imported lazily: keep module import light and avoid any import-time cost in
    # the worker's hot path / in tests that only exercise the wrapper.
    from app.features.plan_generation.engine_identity import CONTRACT_VERSION, ENGINE_VERSION
    from app.services.audit_service import audit_service

    # The original exception may have left the session in a failed transaction.
    # Roll back first so audit_service.log's own commit can succeed.
    try:
        db.rollback()
    except Exception as exc:
        logger.error(
            "failure_audit_rollback_failed job_id=%s error_type=%s", job_id, type(exc).__name__
        )

    audit_service.log(
        db=db,
        action_type=GENERATION_FAILED_ACTION,
        patient_id=payload.get("patient_id"),
        doctor_id=payload.get("doctor_id"),
        # The generation's tenant: without it the row took the column default (clinic 1).
        clinic_id=payload.get("clinic_id"),
        status="failed",
        error_message=f"{code}: {message}"[:_MAX_ERROR_MESSAGE],
        input_data={"job_id": job_id, "failure_code": code, "contract_version": CONTRACT_VERSION},
        # The same engine identity its plans carry, not the host API's version (ledger E2-9).
        engine_version=ENGINE_VERSION,
    )


async def audit_failure(
    db: Session,
    *,
    payload: dict[str, Any],
    job_id: str,
    code: str,
    message: str,
) -> None:
    """Defensive async entrypoint for the worker's except blocks.

    Runs the sync writer in a worker thread (same bridge the success path uses)
    and never propagates: a failed audit write must not crash the worker or mask
    the original generation failure.
    """
    try:
        await db_in_thread(
            lambda: write_failure_audit(
                db, payload=payload, job_id=job_id, code=code, message=message
            )
        )
    except Exception as exc:
        logger.error(
            "plan_v2_failure_audit_write_failed job_id=%s error_type=%s", job_id, type(exc).__name__
        )
