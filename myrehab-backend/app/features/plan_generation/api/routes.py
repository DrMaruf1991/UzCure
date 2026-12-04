"""Plan generation endpoints — job-queue pattern.

POST /api/plans/jobs        — enqueue: 202 + job_id, or 200 joined (C6)
GET  /api/plans/jobs/{id}   — poll status / result (C3)
DELETE /api/plans/jobs/{id} — cancel queued/running

Router stays thin: validate DTO, build command, persist job, schedule worker.
All clinical logic lives in the three-layer pipeline (application/candidate_*).

NOTE: deliberately no `from __future__ import annotations` — FastAPI relies
on resolved type hints for Body / Header inference, and stringified hints
trigger a Pydantic v2 ForwardRef rebuild error on the body parameter.
"""

import hashlib
import base64
import binascii
import json
import logging
from datetime import datetime, timedelta, timezone
from collections.abc import Awaitable, Callable
from typing import Any, Literal, NamedTuple, Optional, TypeVar

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exception_handler import AppException
from app.core.messages import MessageKey
from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.core.config import get_settings
from app.core.db_thread import db_in_thread
from app.db.database import get_db
from app.features.plan_generation.domain.progress_steps import phases_for
from app.features.plan_generation.domain.patient_label_ambiguity import PatientLabelAmbiguous
from app.features.plan_generation.domain.errors import (
    ClinicalDocumentUnavailable,
    PlanLimitExceeded,
)
from app.features.plan_generation.domain.dose_applicability import annotate_dose_applicability
from app.features.plan_generation.domain.retired_plan_fields import (
    is_retired_path,
    without_retired_edit_changes,
    without_retired_plan_fields,
)
from app.features.plan_generation.domain.findings import annotate_findings
from app.features.plan_generation.api.schemas import (
    ApproveActivateRequestDTO,
    ApproveActivateResponse,
    ApproveRequestDTO,
    ApproveResponse,
    DeliverResponse,
    EditRequestDTO,
    EditResponse,
    GeneratePlanRequestDTO,
    JobEnqueuedResponse,
    JobListItemDTO,
    JobListResponse,
    JobStatusResponse,
    RejectRequestDTO,
    RejectResponse,
)
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    DeliverPlanUseCase,
    EditPlanUseCase,
    RejectPlanUseCase,
)
from app.features.plan_generation.infrastructure.stage_timeline import (
    stage_timeline_from_rows,
    stage_timeline_rows,
)
from app.features.plan_generation.application.usage_completeness import usage_completeness
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    DeliveryRequest,
    PlanLanguage,
    Verdict,
)
from app.api.deps.patient_access import assert_patient_access
from app.services.plan_limit_service import count_active_plans_for_patient
from app.schemas.common import ErrorResponse
from app.services import generation_episode
from app.models.clinical_document import ClinicalDocument
from app.features.plan_generation.application.activate_use_case import ApproveActivatePlanUseCase
from app.features.plan_generation.infrastructure.activation_transaction import (
    SqlActivationTransaction,
)
from app.features.plan_generation.infrastructure.job_repo import (
    SqlJobRepo,
    action_receipt,
    record_action_receipt,
)
from app.features.plan_generation.infrastructure.patient_context_snapshot import (
    assemble_patient360_snapshot,
)
from app.features.plan_generation.infrastructure.admission import (
    GenerationAdmissionError, capacity_configuration,
)



from app.features.plan_generation.infrastructure.request_receipts import (
    InvalidSubmissionKey,
    PatientGenerationInFlight,
    DispatchUnresolved,
    SubmissionIntentConflict,
    enqueue_submission,
)
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.features.plan_generation.jobs.worker import schedule_job

logger = logging.getLogger(__name__)
router = APIRouter()

from app.features.plan_generation.api.media_routes import router as media_router

router.include_router(media_router)


def _admission_http_error(exc: GenerationAdmissionError) -> AppException:
    retry_after = capacity_configuration()["retry_after_seconds"]
    headers = {"Retry-After": str(retry_after)} if type(retry_after) is int and retry_after > 0 else None
    return AppException(status_code=503, message_key=MessageKey[exc.code], headers=headers)


# Every verdict the current domain vocabulary can emit, including the fail-closed
# abstentions. These pass through the job status response UNCHANGED.
_VALID_JOB_VERDICTS = frozenset(v.value for v in Verdict)

JobStatusFilter = Literal[
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "approving",
    "approved",
    "rejected",
    "needs_clinician_input",
]
JobVerdictFilter = Literal[
    "proceed",
    "caution",
    "insufficient_information",
    "contraindicated",
    "evidence_unavailable",
]


def _job_list_filter_fingerprint(
    *, status_filter: str | None, patient_id: int | None, verdict: str | None
) -> str:
    canonical = json.dumps(
        {"patient_id": patient_id, "status": status_filter, "verdict": verdict},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _encode_job_cursor(
    created_at: datetime,
    job_id: str,
    *,
    status_filter: str | None,
    patient_id: int | None,
    verdict: str | None,
) -> str:
    payload = {
        "v": 1,
        "at": created_at.isoformat(),
        "id": job_id,
        "filters": _job_list_filter_fingerprint(
            status_filter=status_filter, patient_id=patient_id, verdict=verdict
        ),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_job_cursor(
    cursor: str,
    *,
    status_filter: str | None,
    patient_id: int | None,
    verdict: str | None,
) -> tuple[datetime, str]:
    """Decode and bind a continuation to the filters that created it.

    The cursor is opaque rather than secret: changing it can only move within
    the already-authorized doctor/clinic scope. Filter binding prevents clients
    from accidentally reusing a page boundary after changing a filter, which
    otherwise looks like missing clinical-review work.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.b64decode(padded, altchars=b"-_", validate=True))
        created_at = datetime.fromisoformat(payload["at"])
        job_id = payload["id"]
        expected = _job_list_filter_fingerprint(
            status_filter=status_filter, patient_id=patient_id, verdict=verdict
        )
        if (
            payload.get("v") != 1
            or not isinstance(job_id, str)
            or not job_id
            or len(job_id) > 64
            or payload.get("filters") != expected
        ):
            raise ValueError("cursor contract mismatch")
    except (
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        binascii.Error,
    ) as exc:
        raise HTTPException(status_code=422, detail="Invalid or filter-mismatched cursor") from exc
    return created_at, job_id


def _normalize_job_verdict(raw: str | None) -> str | None:
    """Map a stored verdict onto the job status response vocabulary.

    Every current verdict — including the fail-closed abstentions
    (``contraindicated`` / ``insufficient_information`` / ``evidence_unavailable``)
    — passes through UNCHANGED, so an emergency abstention is never downgraded to
    ``caution`` in the job status or the inbox verdict badge. Only genuinely
    unknown legacy strings (e.g. ``escalate`` / ``monitoring_only`` from
    pre-vocabulary rows) fall back to ``caution`` so the response model never
    500s when a doctor opens an old job from the inbox.
    """
    if raw is None or raw in _VALID_JOB_VERDICTS:
        return raw
    return "caution"


class LanguageResolution(NamedTuple):
    """What language was chosen, and WHERE it came from.

    The source is not telemetry decoration — it is the only way to tell a plan
    that is Uzbek-Latin *because the doctor asked for it* from one that is
    Uzbek-Latin *because the patient's recorded Cyrillic preference was silently
    dropped somewhere upstream*. Those two states are indistinguishable from the
    resolved language alone, which is precisely how the uz-cyrl defects stayed
    invisible. Carried into the job payload and echoed in `__meta.language`.
    """

    language: PlanLanguage
    source: str  # "request" | "patient" | "default"


def _resolve_output_language(
    db: Session, requested: Optional[str], patient_id: Optional[int], clinic_id: int
) -> LanguageResolution:
    """Language the plan is generated in, plus the origin of that decision.

    The plan is written FOR the patient, so when the request doesn't pin a
    language we default to the patient's own `primary_language` — not a fixed
    house default and not the doctor's UI language. An explicit request value
    always wins (the doctor can still override per generation in the composer).
    Falls back to `from_str(None)` (UZ) only when there is no patient or the
    patient has no recorded language.
    """
    if requested is not None:
        return LanguageResolution(PlanLanguage.from_str(requested), "request")
    if patient_id is not None:
        from app.models.patient import Patient

        patient = (
            db.query(Patient)
            .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
            .first()
        )
        if patient is not None and getattr(patient, "primary_language", None):
            return LanguageResolution(PlanLanguage.from_str(patient.primary_language), "patient")
    return LanguageResolution(PlanLanguage.from_str(requested), "default")


def require_job_access(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> None:
    """The caller's CURRENT assignment authorizes every job route (A-ISO-1).

    A job records who generated it; it cannot say whether that doctor still
    treats the patient. A plain def: FastAPI runs it in the threadpool.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    row = (
        db.query(PlanGenerationJob.patient_id)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == current_user.id,
            PlanGenerationJob.clinic_id == clinic_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if row.patient_id is not None:
        assert_patient_access(db, current_user, row.patient_id, clinic_id)


def require_plan_access(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> None:
    """Delivery re-checks the assignment to the plan's patient (A-ISO-1). A
    plan missing from the clinic is left to the use case's PLAN_NOT_FOUND."""
    from app.models.rehab_plan import RehabPlan

    row = (
        db.query(RehabPlan.patient_id)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if row is not None and row.patient_id is not None:
        assert_patient_access(db, current_user, row.patient_id, clinic_id)


def _assert_within_plan_limit(db: Session, patient_id: int) -> None:
    """Refuse a generation the patient has no free plan slot for.

    Raised as the domain error rather than the service's own HTTPException so
    it lands in this feature's envelope: `PlanLimitExceeded` is already mapped
    to 409 with code PLAN_LIMIT_EXCEEDED, the same code the worker reported
    from `guards`, so a client keyed on it keeps working.
    """
    if not patient_id:
        return
    count = count_active_plans_for_patient(db, patient_id)
    if count >= get_settings().MAX_PLANS_PER_PATIENT:
        raise PlanLimitExceeded("Patient already has the maximum number of plans")


def _key_sha(idempotency_key: Optional[str]) -> Optional[str]:
    """sha256 of a bounded Idempotency-Key, or None when the client sent none."""
    from app.features.plan_generation.infrastructure.request_receipts import key_digest

    try:
        return key_digest(idempotency_key)
    except InvalidSubmissionKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _body_digest(body: Any) -> str:
    return hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _scoped_receipt(
    db: Session,
    *,
    job_id: str,
    doctor_id: int,
    clinic_id: int,
    action: str,
    key_sha256: str,
    request_digest: str,
    status_now: Optional[str],
) -> Optional[dict]:
    """The stored answer for this key, if this caller's job still stands where
    that answer left it. A different decision under the same key is refused:
    a repeated key cannot stand for a different review decision."""
    from app.models.plan_generation_job import PlanGenerationJob

    job = (
        db.query(PlanGenerationJob.status)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
        )
        .first()
    )
    if job is None or (status_now is not None and job.status != status_now):
        return None
    receipt = action_receipt(
        db, job_id=job_id, action=action, key_sha256=key_sha256, doctor_id=doctor_id
    )
    if receipt is None:
        return None
    if receipt.get("request_digest") != request_digest:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "IDEMPOTENCY_KEY_REUSED",
                "message": "This Idempotency-Key was already used for a different decision on this job.",
            },
        )
    return receipt


_Answer = TypeVar("_Answer", bound=BaseModel)


async def _decide_once(
    db: Session,
    *,
    action: str,
    job_id: str,
    doctor_id: int,
    clinic_id: int,
    body: Any,
    idempotency_key: Optional[str],
    recorded_status: str,
    replays_while: Optional[str],
    answer: type[_Answer],
    decide: Callable[[], Awaitable[_Answer]],
    from_request: Optional[dict] = None,
) -> _Answer:
    """Run one review decision (approve, reject, edit) once per Idempotency-Key.

    The receipt is an event on the job's own ledger, committed with the
    decision, so a retry after a lost reply is answered from PostgreSQL. It
    was a Redis cache, production has no Redis, and 6 of 9 approvals answered
    409 (spec §2.3). The digest binds the key to the complete request.
    `replays_while` is the job status a stored answer still holds for (None:
    any). `from_request` holds answer fields rebuilt from the request and never
    written to the ledger: the doctor's own words, which the digest matched.
    """
    extra = from_request or {}
    request_digest = _body_digest(body)
    key_sha = _key_sha(idempotency_key)

    async def replayed() -> Optional[_Answer]:
        if key_sha is None:
            return None
        receipt = await db_in_thread(
            lambda: _scoped_receipt(
                db,
                job_id=job_id,
                doctor_id=doctor_id,
                clinic_id=clinic_id,
                action=action,
                key_sha256=key_sha,
                request_digest=request_digest,
                status_now=replays_while,
            )
        )
        return None if receipt is None else answer(**receipt["response"], **extra)

    stored = await replayed()
    if stored is not None:
        return stored
    try:
        response = await decide()
        if key_sha is not None:
            await db_in_thread(
                lambda: record_action_receipt(
                    db,
                    job_id=job_id,
                    action=action,
                    status=recorded_status,
                    key_sha256=key_sha,
                    doctor_id=doctor_id,
                    request_digest=request_digest,
                    response=response.model_dump(exclude=set(extra)),
                )
            )
        await db_in_thread(db.commit)
    except Exception as exc:
        # Includes failures after the writer succeeded: accepted findings/media,
        # the saved plan, the final job marker and the receipt commit together.
        await db_in_thread(db.rollback)
        # A retry with the same key that ran while the first request was still
        # running waited on the job row, and P2-T4's guard refused it once the
        # first committed. The first's receipt, committed with its decision, is
        # the answer to both (the web client retries with a stable key).
        stored = await replayed()
        if stored is None:
            raise
        # The class only: a message can carry the doctor's words or plan text.
        logger.info(
            "decision_replayed_after_failure action=%s error=%s", action, type(exc).__name__
        )
        return stored
    except BaseException:
        # Cancellation: undo and stop, never read the database again.
        await db_in_thread(db.rollback)
        raise
    return response


@router.post(
    "/jobs",
    response_model=JobEnqueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        200: {
            "model": JobEnqueuedResponse,
            "description": "Joined (C6): this doctor's generation for the patient is already "
            'queued or running, and its job answers with "joined": true.',
        },
        409: {
            "model": ErrorResponse,
            "description": "error.code PATIENT_GENERATION_IN_PROGRESS: another doctor's "
            "generation for this patient is queued or running. error.code CONFLICT with "
            "SUBMISSION_INTENT_CONFLICT in the message: this Idempotency-Key already names "
            "different content. error.code CONFLICT with CANDIDATE_DISPATCH_UNRESOLVED in the "
            "message: this doctor's ended generation for the patient has a provider request "
            "that may still be in flight (Retry-After: seconds until it cannot be), or a "
            "confirmed answer awaiting its Retry. An ended job is never joined.",
        },
    },
)
# Deliberately NOT rate limited. A clinician generating rehabilitation plans
# is doing their job, not abusing the API; a 10/hour cap blocked real clinical
# work on the eleventh patient of a shift. Abuse control belongs at auth, and
# provider capacity is handled by RateLimitRetryLLMProvider, not by refusing
# the doctor.
async def enqueue_plan_job(
    request: Request,  # required by SlowAPI rate limiter
    body: GeneratePlanRequestDTO,
    response: Response,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JobEnqueuedResponse:
    # Replay authority comes from current patient assignment, never from a key.
    await db_in_thread(lambda: assert_patient_access(db, current_user, body.patient_id, clinic_id))
    from app.features.plan_generation.domain.source_documents import attached_document_ids

    document_ids = attached_document_ids(body.document_id, body.document_ids)
    submitted = body.model_dump(mode="json")
    if not body.document_ids:
        # Preserve already durable legacy request hashes across this additive
        # contract deployment, including lost-response retries.
        submitted.pop("document_ids", None)
    for decision in ("withhold_ambiguous_label_lines", "release_ambiguous_label_lines"):
        if not getattr(body, decision):
            submitted.pop(decision, None)
    client_request_hash = _hash_payload(
        {
            "doctor_id": current_user.id,
            "clinic_id": clinic_id,
            "submitted": submitted,
        }
    )

    async def prepare_payload():
        # Called only for a fresh intent. Replaying a lost response retains the
        # original episode snapshot even when the chart has changed since then.
        from app.features.plan_generation.infrastructure.configured_policy import (
            require_generation_policy,
        )

        try:
            require_generation_policy()
        except (ValueError, RuntimeError) as exc:
            from app.core.exception_handler import AppException
            from app.core.messages import MessageKey

            logger.error("plan_generation_policy_not_approved error_type=%s", type(exc).__name__)
            raise AppException(
                status_code=503,
                message_key=MessageKey.CLINICAL_POLICY_NOT_APPROVED,
            ) from exc

        # The plan limit used to be a generation guard: at 32188c53 the use
        # case raised PlanLimitExceeded at the `guards` step. The candidate
        # pipeline replaced that file and nothing inherited the check --
        # `can_add_new_plan` still sits on the patient port with no caller.
        # Left unguarded the limit is first met at `plan_save`, AFTER a full
        # authoring call is paid for: the cheapest answer at the dearest
        # moment. Production enqueued patient 194 four times in one day that
        # way, each attempt reaching the doctor as a generic failed job.
        #
        # It belongs HERE, not beside the patient-access check, because this
        # runs only for a fresh intent. A C6 join is the same generation
        # holding one slot, and a replayed lost response must still answer
        # with its original job -- refusing either on the limit would break
        # single flight and idempotency to re-report a full queue.
        #
        # `plan_save` keeps its own check: the limit can still be reached
        # between enqueue and save, so this is the cheap gate, not the only one.
        await db_in_thread(lambda: _assert_within_plan_limit(db, body.patient_id))

        def _language_and_documents() -> LanguageResolution:
            resolution = _resolve_output_language(
                db, body.output_language, body.patient_id, clinic_id
            )
            for document_id in document_ids:
                attached_document = (
                    db.query(ClinicalDocument.id)
                    .filter(
                        ClinicalDocument.id == document_id,
                        ClinicalDocument.patient_id == body.patient_id,
                        ClinicalDocument.clinic_id == clinic_id,
                    )
                    .first()
                )
                if attached_document is None:
                    raise HTTPException(
                        status_code=422,
                        detail="Attached clinical document does not belong to this patient and clinic",
                    )
            return resolution

        resolution = await db_in_thread(_language_and_documents)
        lang = resolution.language
        payload = {
            "doctor_id": current_user.id,
            "clinic_id": clinic_id,
            "patient_id": body.patient_id,
            "patient_gender": body.patient_gender,
            "is_pregnant": body.is_pregnant,
            "case_history_text": body.case_history_text,
            "document_id": body.document_id,
            "output_language": lang.value,
            "output_language_requested": body.output_language,
            "output_language_source": resolution.source,
            "clinician_language": body.clinician_language,
            "clinician_override": body.clinician_override,
        }
        if document_ids and document_ids != [body.document_id]:
            payload["document_ids"] = document_ids
        payload["patient_context_snapshot"] = await assemble_patient360_snapshot(
            db,
            patient_id=body.patient_id,
            clinic_id=clinic_id,
            doctor_id=current_user.id,
            document_id=body.document_id,
            document_ids=document_ids,
        )
        # A PATIENT-LABEL LINE THE DE-IDENTIFIER CANNOT SPLIT IS RESOLVED HERE,
        # before a job exists and before anything is dispatched: the request is
        # refused naming each line by source until the doctor restates it or
        # accepts generating without exactly those lines. The same keys are
        # those the worker passes as `source_texts`, and it re-checks them.
        from app.features.plan_generation.domain.patient_label_ambiguity import (
            admission_sources,
            require_resolved,
        )

        withheld, released = require_resolved(
            admission_sources(body.case_history_text, payload["patient_context_snapshot"]),
            body.withhold_ambiguous_label_lines,
            body.release_ambiguous_label_lines,
        )
        if withheld:
            payload["withhold_ambiguous_label_lines"] = withheld
        if released:
            payload["release_ambiguous_label_lines"] = released
        from app.core.telemetry import inject_trace_context

        payload = inject_trace_context(payload)
        return payload, _hash_payload(payload)

    try:
        submission = await enqueue_submission(
            db,
            doctor_id=current_user.id,
            clinic_id=clinic_id,
            idempotency_key=idempotency_key,
            client_request_hash=client_request_hash,
            prepare_payload=prepare_payload,
        )
    except GenerationAdmissionError as exc:
        raise _admission_http_error(exc) from exc
    except SubmissionIntentConflict as exc:
        raise HTTPException(
            status_code=409, detail={"code": "SUBMISSION_INTENT_CONFLICT", "message": str(exc)}
        ) from exc
    except DispatchUnresolved as exc:
        # This doctor's ended generation still holds the patient. Never joined;
        # when its provider work can no longer be in flight the patient is
        # released, and Retry-After says when.
        headers = None
        if exc.in_flight_until is not None:
            from datetime import datetime, timezone

            wait = (exc.in_flight_until - datetime.now(timezone.utc)).total_seconds()
            headers = {"Retry-After": str(max(1, int(wait) + 1))}
        raise HTTPException(status_code=409, detail={
            "code": exc.code, "message": str(exc),
        }, headers=headers) from exc
    except PatientGenerationInFlight as exc:
        from app.core.exception_handler import AppException
        from app.core.messages import MessageKey

        # error.code = PATIENT_GENERATION_IN_PROGRESS in the envelope (P3-T8 maps it).
        raise AppException.conflict(MessageKey.PATIENT_GENERATION_IN_PROGRESS) from exc
    except InvalidSubmissionKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ClinicalDocumentUnavailable as exc:
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": exc.message}
        ) from exc
    except PatientLabelAmbiguous as exc:
        # Source ids and line numbers only; nothing of a line leaves the server.
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc), "details": exc.locations()},
        ) from exc
    except IntegrityError as exc:
        logger.error(
            "plan_job_create_integrity_error_not_idempotency doctor=%s clinic=%s",
            current_user.id,
            clinic_id,
        )
        raise HTTPException(
            status_code=422,
            detail="The generation request could not be recorded because a referenced record is missing or invalid. This is not a duplicate submission.",
        ) from exc

    if submission.created:
        schedule_job(submission.job_id, submission.payload)
    if submission.joined:
        # C6: the patient's generation already in flight answers this request.
        response.status_code = status.HTTP_200_OK
    return JobEnqueuedResponse(
        job_id=submission.job_id,
        status=submission.status,
        replayed=not submission.created and not submission.joined,
        joined=submission.joined,
    )


@router.get("/job-receipts/{patient_id}", response_model=JobEnqueuedResponse)
async def get_submission_receipt(
    patient_id: int,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JobEnqueuedResponse:
    """Recover a lost submission acknowledgement with no generation side effect."""
    from app.features.plan_generation.infrastructure.request_receipts import read_submission_receipt

    await db_in_thread(lambda: assert_patient_access(db, current_user, patient_id, clinic_id))
    try:
        receipt = await db_in_thread(
            lambda: read_submission_receipt(
                db,
                doctor_id=current_user.id,
                clinic_id=clinic_id,
                patient_id=patient_id,
                idempotency_key=idempotency_key,
            )
        )
    except InvalidSubmissionKey as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if receipt is None:
        raise HTTPException(status_code=404, detail="Submission receipt not found")
    # The same answer POST /jobs gives when it replays this key.
    return JobEnqueuedResponse(
        job_id=receipt.job_id,
        status=receipt.status,
        replayed=not receipt.joined,
        joined=receipt.joined,
    )


# The readiness endpoint (POST /plans/readiness) is gone. It ran the incumbent
# sixteen-stage interpreter as a paid, separate LLM call from the input screen,
# a fourth call outside the three the generation contract allows
# (docs/mandates/2026-09-05-three-call-universal-platform-mandate.md). The
# case's safety judgement is layer 1's, made once, on Generate; a held run
# returns the doctor to the case input with the reason.


# The reconciliation endpoint (POST /jobs/{job_id}/resolve-context) is gone.
# It created an immutable successor job from a fourth Doctor screen, and the
# owner's live tests of 2026-09-05 (jobs cedd73ec -> 80cd759c) paid for a
# second full three-call generation through it. The Doctor's workflow is three
# screens - case input, progression, generated plan - and a held run returns to
# the case input, where the revised case is submitted through POST /jobs like
# any other. No other route may launch a generation.


@router.get("/episodes/patient/{patient_id}")
def get_generation_episodes(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """The generation episodes for a patient, and what the current one has learned.

    v7 section 20 requires a third generation request to start a "CLEARLY
    IDENTIFIED refreshed" episode. Clearly identified to whom? The doctor --
    which means it has to be visible somewhere, or the requirement is satisfied
    only inside the database.

    `diagnosis` carries the other half of section 20: if two attempts failed the
    same non-transient way, the answer is what to fix, not another attempt.
    """
    assert_patient_access(db, current_user, patient_id, clinic_id)

    episodes = generation_episode.history(db, patient_id=patient_id)
    current = generation_episode.current_episode(db, patient_id=patient_id)
    return {
        "patient_id": patient_id,
        "episodes": episodes,
        "current": (
            generation_episode.diagnosis(db, episode=current) if current is not None else None
        ),
    }


@router.get("/jobs", response_model=JobListResponse)
async def list_plan_jobs(
    status_filter: Optional[JobStatusFilter] = Query(default=None, alias="status"),
    patient_id: Optional[int] = Query(default=None, ge=1),
    verdict: Optional[JobVerdictFilter] = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    cursor: Optional[str] = Query(default=None, min_length=1, max_length=512),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JobListResponse:
    """Doctor's stable, bounded clinical-review queue.

    ``status=succeeded`` selects generated drafts awaiting review; reviewed jobs
    have already transitioned to ``approved`` or ``rejected`` and are excluded.
    Continuations are keyset-based (created_at DESC, job_id DESC), eliminating
    offset drift when new work arrives while a doctor pages through the queue.
    ``offset`` remains for older clients but cannot be mixed with ``cursor``.
    """
    if cursor is not None and offset:
        raise HTTPException(status_code=422, detail="cursor and offset cannot be combined")

    before_created_at: datetime | None = None
    before_job_id: str | None = None
    if cursor is not None:
        before_created_at, before_job_id = _decode_job_cursor(
            cursor,
            status_filter=status_filter,
            patient_id=patient_id,
            verdict=verdict,
        )

    job_repo = SqlJobRepo(db)
    items, total, next_key = await job_repo.list_for_doctor(
        doctor_id=current_user.id,
        clinic_id=clinic_id,
        status=status_filter,
        patient_id=patient_id,
        verdict=verdict,
        limit=limit,
        offset=offset,
        before_created_at=before_created_at,
        before_job_id=before_job_id,
    )
    return JobListResponse(
        total=total,
        limit=limit,
        has_next=next_key is not None,
        next_cursor=(
            _encode_job_cursor(
                next_key[0],
                next_key[1],
                status_filter=status_filter,
                patient_id=patient_id,
                verdict=verdict,
            )
            if next_key is not None
            else None
        ),
        items=[
            JobListItemDTO(
                job_id=i.job_id,
                patient_id=i.patient_id,
                status=i.status,
                created_at=i.created_at,
                verdict=i.verdict,
                escalation_level=i.escalation_level,
                plan_id=i.plan_id,
                progress_step=i.progress_step,
                error_code=i.error_code,
                error_message=i.error_message,
            )
            for i in items
        ],
    )


# Commercial and infrastructural keys inside `__meta`. They are legitimate
# telemetry -- `spend_ledger` and the cost jobs read them from the DATABASE --
# but this response is what the doctor's screen polls every two seconds, and
# `__meta` is nested inside the very object the plan UI renders. The canonical
# spec is explicit: never expose model or provider names, token counts or
# developer jargon to a clinician. Cost per generation is commercial data a
# clinician has no use for and no business seeing beside a patient's exercises.
#
# `__meta` is NOT dropped wholesale: `safety` carries red flags, allergy hits,
# clamps and contraindications that the doctor's safety screen renders, and
# stripping it once already left that UI a dead end.
_META_OPERATOR_ONLY = frozenset(
    {
        "model",
        "provider",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "estimated_cost_usd",
        "routing_tier",
        "reasoning_effort",
        "tier_downgraded_from",
        "failover_chain",
        "engine_version",
        # The signed generation artifact (§8.3): the approval gate's evidence,
        # never a polling screen's.
        "artifact",
    }
)
# The same data one level down, which the three-layer pipeline writes at every
# depth (review I2): the per-stage `models` in `safety.routing`, the model names
# in `budget` and in the self-check's violations, and `stage_usage`'s tokens.
_OPERATOR_KEYS = _META_OPERATOR_ONLY | {
    "models",
    "reasoning_tokens",
    "derived_for_model",
    "configured_model",
    "actual_model",
}
# The provenance a held result (`clinical_context_assessment`) spreads at its top
# level; the rest of that level is clinical and is never walked.
_HELD_PROVENANCE = ("physical_call_accounting", "aborted_attempts", "routing")


def _operator_free(value: Any) -> Any:
    """`value` without an operator-only key at any depth."""
    if isinstance(value, dict):
        return {k: _operator_free(v) for k, v in value.items() if k not in _OPERATOR_KEYS}
    if isinstance(value, list):
        return [_operator_free(v) for v in value]
    return value


# WHAT APPROVAL WAITS ON, THE DOCTOR CAN SEE. The artifact is operator-only as
# a whole (signature, statements, verdicts, evidence pack), but these records
# are what the approval gates read (approval_use_case.*_awaiting_doctor,
# safety_review.acute_review_awaiting_doctor) and what the review screen renders
# to resolve them. Stripping them with the rest left approval refusing plans for
# reasons no screen could show (staging, 30 Sep 2026: 4 of 4 jobs had no
# `__meta.artifact` in the doctor's response).
DOCTOR_REVIEW_RECORDS = (
    "timeline",
    "exercise_drafts",
    "safety_awaiting_doctor",
    "disclosure_provenance",
    "safety_review",
    "doctor_review_proposals",
    "requires_verification_findings_review",
)


# THE GENERATION RECORD IS THE OPERATORS', NOT THE REVIEW SCREEN'S (owner
# decision, 2026-10-01). The doctor's screen no longer renders the "evidence and
# safety verification" block, so the telemetry that fed only that block stays
# in the stored `__meta` for operators and leaves the doctor's read. The
# `__meta.safety` keys other screens read (gates, withheld_paths,
# source_preparation_notices, clamps) stay. `self_check` stays stored: its
# failure still reaches the doctor as the `plan_self_check_failed` escalation.
_META_GENERATION_RECORD = frozenset({"routing", "self_check", "completed_at"})
_SAFETY_GENERATION_RECORD = frozenset(
    {"complexity_class", "budget_drivers", "evidence_pack_size", "withheld_reasons", "routing"}
)


def _meta_for_doctor(meta: Any) -> Any:
    projected = _operator_free(meta)
    if isinstance(projected, dict):
        for key in _META_GENERATION_RECORD:
            projected.pop(key, None)
        # A doctor's edit made before 2026-10-01 may have changed a retired
        # section: the revision is shown, that change is not.
        if "edit_history" in projected:
            projected["edit_history"] = without_retired_edit_changes(projected["edit_history"])
        safety = projected.get("safety")
        if isinstance(safety, dict):
            projected["safety"] = {
                key: value for key, value in safety.items() if key not in _SAFETY_GENERATION_RECORD
            }
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    if isinstance(projected, dict) and isinstance(artifact, dict):
        review = {key: artifact[key] for key in DOCTOR_REVIEW_RECORDS if key in artifact}
        # A result signed before 2026-10-01 may hold unverified wording, or a
        # review proposal, for a retired section here. The signed record is
        # untouched; the doctor is offered safety-alert wording only.
        awaiting = review.get("safety_awaiting_doctor")
        if isinstance(awaiting, dict):
            review["safety_awaiting_doctor"] = {
                path: record for path, record in awaiting.items() if not is_retired_path(path)
            }
        proposals = review.get("doctor_review_proposals")
        if isinstance(proposals, dict):
            review["doctor_review_proposals"] = {
                path: proposal
                for path, proposal in proposals.items()
                if not is_retired_path(path)
                and not (isinstance(proposal, dict) and is_retired_path(proposal.get("original_path")))
            }
        if review:
            projected["artifact"] = _operator_free(review)
    return projected


def operator_free_result(result: dict[str, Any]) -> dict[str, Any]:
    """A stored result as a doctor may read it: no model or provider name, token
    count or cost in `__meta` or in a held result's provenance, and of the signed
    artifact only the review records approval waits on. Every doctor-facing read
    of a result goes through here: the poll, `/jobs/{id}/original` and
    `/plans/{id}/full`. Operators read the same values from the database.

    A section retired on 2026-10-01 never leaves the server: a result stored
    before then is served without it (domain/retired_plan_fields.py)."""
    result = without_retired_plan_fields(result)
    projected = {
        k: _meta_for_doctor(v)
        if k == "__meta"
        else _operator_free(v)
        if k in _HELD_PROVENANCE
        else v
        for k, v in result.items()
    }
    meta = projected.get("__meta")
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    if isinstance(artifact, dict) and "exercise_drafts" in artifact:
        from app.features.plan_generation.application.approval_use_case import exercise_drafts

        artifact["exercise_drafts"] = exercise_drafts(result)
    from app.features.plan_generation.application.review_localization import localized_review_result

    return localized_review_result(projected)


def _clinical_result_view(result: Any, current_media_reviews: dict | None = None) -> dict[str, Any] | None:
    """The generated plan as a clinician should receive it.

    Removes commercial/infrastructural telemetry and leaves every clinical field
    untouched, so it simply stops being rendered beside a patient's exercises.
    """
    if not isinstance(result, dict):
        return None
    from app.features.plan_generation.application.media_binding import project_media_authority
    result = project_media_authority(result, current_media_reviews)
    # Each exercise states what every absent dose field means (not applicable /
    # inherited / missing): a projection computed on read, so every job gets it.
    from app.features.plan_generation.application.clinical_hold_presentation import (
        public_clinical_assessment,
    )

    return public_clinical_assessment(
        operator_free_result(annotate_findings(annotate_dose_applicability(result)))
    )


# The next poll the server suggests while a job can still change (program C3).
_POLL_AFTER_MS = 2000


def _job_etag(
    status: str,
    progress_step: str | None,
    updated_at: datetime | None,
    edit_count: int | None,
    ledger_revision: str = "",
    reserved_calls: int | None = None,
    episode_status: str | None = None,
    recovery_sensitive: bool = False,
) -> str:
    """Weak validator over what program C3 names, salted with the build.

    A terminal row never changes again, so without the build a projection fix
    in a later deploy would never reach a browser that cached the record: it
    would revalidate to 304 forever (review P4). One 200 per cached job per
    client per deploy is the cost.
    """
    raw = "|".join(
        (
            get_settings().GIT_COMMIT_SHA or "",
            status,
            progress_step or "",
            updated_at.isoformat() if updated_at else "",
            str(int(edit_count or 0)),
            ledger_revision,
            str(reserved_calls) if reserved_calls is not None else "unknown",
            episode_status or "",
            str(recovery_sensitive),
        )
    )
    return 'W/"' + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32] + '"'


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """Weak comparison (RFC 9110): the W/ prefix never decides a match."""
    if not if_none_match:
        return False
    wanted = etag.removeprefix("W/")
    return any(
        tag.strip() == "*" or tag.strip().removeprefix("W/") == wanted
        for tag in if_none_match.split(",")
    )


def _media_authority_etag(etag: str, current_reviews: dict) -> str:
    authority = json.dumps(current_reviews, sort_keys=True, separators=(",", ":"))
    return 'W/"' + hashlib.sha256((etag + authority).encode()).hexdigest()[:32] + '"'


def _recovery_observation_etag(etag: str, observation: dict | None) -> str:
    projected = json.dumps(observation, sort_keys=True, separators=(",", ":"))
    return 'W/"' + hashlib.sha256((etag + projected).encode()).hexdigest()[:32] + '"'


@router.get(
    "/jobs/{job_id}",
    response_model=JobStatusResponse,
    dependencies=[Depends(require_job_access)],
)
async def get_plan_job(
    job_id: str,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    job_repo = SqlJobRepo(db)
    fingerprint = await job_repo.poll_fingerprint(
        job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id
    )
    if fingerprint is None:
        raise HTTPException(status_code=404, detail="Job not found")
    # private: a job is one doctor's. no-cache, never no-store: the browser
    # keeps the body and revalidates, so an unchanged poll costs one indexed
    # read and carries no body (A-POLL-1). Each poll used to cost 16-22
    # statements and 3 commits (spec §2.3).
    headers = {"ETag": _job_etag(*fingerprint), "Cache-Control": "private, no-cache"}
    # Completed documents depend on current catalogue content authority as
    # well as their own revision. A revoked review must invalidate their cache.
    media_sensitive = fingerprint[0] in {"succeeded", "approved"}
    # Terminal uncertainty depends on append-only operator settlement plus exact
    # receipt proof, neither of which changes the job revision. Validate that
    # observation before returning 304; ordinary active polls keep the fast path.
    recovery_sensitive = bool(fingerprint[7]) if len(fingerprint) > 7 else False
    if not media_sensitive and not recovery_sensitive and _etag_matches(if_none_match, headers["ETag"]):
        return Response(status_code=304, headers=headers)

    # No reap here. A read that wrote (two UPDATEs and a COMMIT per poll, and a
    # requeue of jobs that were only waiting for capacity, review §6 and §12.1)
    # leaves recovery to the dispatcher's sweep (worker._sweep_loop).
    record = await job_repo.get(job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Job not found")

    if recovery_sensitive:
        headers["ETag"] = _recovery_observation_etag(headers["ETag"], record.dispatch_recovery)
        if _etag_matches(if_none_match, headers["ETag"]):
            return Response(status_code=304, headers=headers)

    raw_result = record.result
    if record.status == "needs_clinician_input":
        from app.features.plan_generation.infrastructure.clinical_reason_recovery import (
            eligible_reason,
            recover_stored_reason,
        )

        if eligible_reason(raw_result):
            raw_result = await db_in_thread(
                lambda: recover_stored_reason(
                    db, raw_result, job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id
                )
            )
    from app.features.plan_generation.infrastructure.registry_media_projection import current_registry_media_reviews
    current_media = await db_in_thread(lambda: current_registry_media_reviews(db, raw_result or {}))
    if media_sensitive:
        headers["ETag"] = _media_authority_etag(headers["ETag"], current_media)
        if _etag_matches(if_none_match, headers["ETag"]):
            return Response(status_code=304, headers=headers)
    result_dict = _clinical_result_view(raw_result, current_media)
    if record.status == "needs_clinician_input":
        # C4: the hold's reasons, projected on read from the stored assessment,
        # so a record written before the contract carries them too.
        from app.features.plan_generation.application.candidate_runner import c4_hold

        result_dict = {**(result_dict or {}), "hold": c4_hold(result_dict or {})}
    verdict = _normalize_job_verdict(result_dict.get("verdict") if result_dict else None)
    is_actionable = result_dict.get("is_actionable") if result_dict else None
    escalation_level = result_dict.get("escalation_level") if result_dict else None
    escalation_reasons = result_dict.get("escalation_reasons") or [] if result_dict else []
    # One indexed SELECT on job_id, read once and summed twice: every episode's
    # per-stage durations, and the current episode's calls (C2: above the latest
    # manual retry's floor) for the three phases. See infrastructure/stage_timeline.py.
    ledger = await db_in_thread(lambda: stage_timeline_rows(db, job_id=record.job_id))
    from app.features.plan_generation.application.durable_usage import stage_usage_for_read

    # Terminal summaries written by older workers can retain stale pending
    # counters or an empty rounding residual. Reconcile the retained physical
    # rows on read, using the same SELECT as timing and preserving legacy floors.
    # Nothing is backfilled or mutated by a doctor's status poll.
    stage_usage = stage_usage_for_read(
        [dict(row._mapping) for row in ledger],
        attempt_no=record.attempt_count or 1,
        prior_stages=record.stage_usage,
        prior_totals=record.usage_totals,
    )
    from app.features.plan_generation.infrastructure.clinical_stages import clinical_stages, _projection_events

    lifecycle_events = await db_in_thread(lambda: _projection_events(db, record.job_id))
    clinical_stage_rows = await db_in_thread(lambda: clinical_stages(db, record.job_id, events=lifecycle_events))
    timeline = stage_timeline_from_rows(
        ledger,
        job_status=record.status,
        workflow_started_at=record.created_at,
        workflow_ended_at=record.completed_at,
    )
    episode = stage_timeline_from_rows(
        ledger,
        job_status=record.status,
        after_call_id=record.call_floor,
        workflow_started_at=record.created_at,
        workflow_ended_at=record.completed_at,
    )
    outcome_kind, retryable = generation_episode.public_failure(record.status, record.error_code)
    from app.features.plan_generation.settings import get_plan_v2_settings

    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        retry_fits_physical_budget,
    )

    # C5: a retry the doctor can no longer ask for cannot help (P2-T5 open item).
    if record.status == "failed":
        retryable = (
            (retryable or record.retry_confirmed_after_uncertainty)
            and not record.retry_blocked_by_uncertainty
            and not (record.status == "failed" and any(row.outcome == "pending" for row in ledger))
            and record.manual_retries_used < get_plan_v2_settings().PLAN_GENERATION_MAX_MANUAL_RETRIES
            and retry_fits_physical_budget(record.retry_minimum_calls, record.physical_calls_recorded)
        )
    from app.features.plan_generation.application.poll_condition import poll_condition

    from app.features.plan_generation.application.generation_timing import generation_timing
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT

    timing_events = [
        {key: getattr(event, key) for key in ("id", "at", "event_type", "from_state", "to_state")}
        for event in lifecycle_events
    ]
    timing = generation_timing(
        created_at=record.created_at, completed_at=record.completed_at,
        status=record.status, events=timing_events, manual_retry_event=MANUAL_RETRY_EVENT,
    )
    body = JobStatusResponse(
        timing=timing,
        job_id=record.job_id,
        status=record.status,  # type: ignore[arg-type]
        episode_status=record.episode_status,
        progress_step=record.progress_step or "",
        condition=poll_condition(
            reserved_calls=record.physical_calls_recorded, ledger=ledger, stage_usage=stage_usage,
            dispatch_recovery=record.dispatch_recovery, status=record.status, error_code=record.error_code,
        ),
        verdict=verdict,  # type: ignore[arg-type]
        is_actionable=is_actionable,
        escalation_level=escalation_level,
        escalation_reasons=escalation_reasons,
        liveness=record.liveness,  # type: ignore[arg-type]
        worker_id=record.worker_id,
        heartbeat_age_seconds=record.heartbeat_age_seconds,
        attempt_count=record.attempt_count,
        # Calls, latency and completeness per stage; tokens and dollars are
        # operator data and stay in the database.
        stage_usage=_operator_free(stage_usage),
        stage_timeline=timeline,
        clinical_stages=clinical_stage_rows,
        **usage_completeness(stage_usage),
        # C3: always the three phases, from the durable step, status and this
        # episode's stage timeline, so a poll in flight states them and a
        # refresh reproduces them (F9, A-FE-1).
        phases=phases_for(record.progress_step, record.status, episode),
        patient_id=record.patient_id,
        output_language=record.output_language,
        edit_count=record.edit_count,
        has_original_result=record.has_original_result,
        result=result_dict,
        error_code=record.error_code,
        # The doctor's screen cannot tell a clinical hold from a crash without
        # this. It has been computed and stored on every failure since v7 and
        # never returned. See the schema note.
        failure_class=record.failure_class,  # type: ignore[arg-type]
        # C3/C4 (added fields): clinical only for a hold; a failure is
        # technical and says whether a retry can help.
        outcome_kind=outcome_kind,  # type: ignore[arg-type]
        retryable=retryable,
        error_message=record.error_message,
        error_detail=record.error_detail,
        # The run's own account of itself on a path that produced no plan.
        self_report=record.self_report,
        created_at=record.created_at,
        started_at=record.started_at,
        completed_at=record.completed_at,
        server_time=datetime.now(timezone.utc).isoformat(),
        poll_after_ms=_POLL_AFTER_MS if record.status in ("queued", "running") else None,
    ).model_dump(mode="json")
    if body.get("poll_after_ms") is None:
        body.pop("poll_after_ms", None)  # C3: absent once the job cannot change
    from app.features.plan_generation.infrastructure.stage_timeline import ledger_fingerprint

    # The early fingerprint can precede a reservation/finalization. A 200 names
    # the actual job/ledger snapshot projected into this body, not that earlier
    # observation. The next unchanged conditional read still uses two SELECTs.
    headers["ETag"] = _job_etag(
        record.status,
        record.progress_step,
        record.updated_at,
        record.edit_count,
        ledger_fingerprint(ledger),
        record.physical_calls_recorded,
        record.episode_status,
        recovery_sensitive,
    )
    if record.status in {"succeeded", "approved"}:
        headers["ETag"] = _media_authority_etag(headers["ETag"], current_media)
    if recovery_sensitive:
        headers["ETag"] = _recovery_observation_etag(headers["ETag"], record.dispatch_recovery)
    return JSONResponse(body, headers=headers)


@router.get("/jobs/{job_id}/case-input", dependencies=[Depends(require_job_access)])
def get_submitted_case_input(
    job_id: str,
    patient_id: int = Query(gt=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JSONResponse:
    """Read the submitted case for correction without restarting or changing its job."""
    from app.models.plan_generation_job import PlanGenerationJob

    row = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == current_user.id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.patient_id == patient_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Submitted case not found")
    # Repeat current assignment authorization at the read, not merely on the link.
    assert_patient_access(db, current_user, patient_id, clinic_id)
    payload = row.request_payload if isinstance(row.request_payload, dict) else {}
    if payload.get("patient_id") != patient_id or not isinstance(
        payload.get("case_history_text"), str
    ):
        raise HTTPException(status_code=404, detail="Submitted case not found")
    # A dedicated allowlist: never serialize snapshots, overrides or trace context.
    return JSONResponse(
        {
            "job_id": row.id,
            "patient_id": patient_id,
            "case_history_text": payload["case_history_text"],
            "patient_gender": payload.get("patient_gender")
            if payload.get("patient_gender") in ("male", "female")
            else None,
            "output_language": payload.get("output_language"),
            "attachments_require_review": bool(
                payload.get("document_id") or payload.get("document_ids")
            ),
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/jobs/{job_id}/patient-preview", dependencies=[Depends(require_job_access)])
async def get_patient_preview(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict[str, Any]:
    """What the patient receives if this draft is approved and delivered now.

    Built with the mapping approval itself writes the patient's rows with
    (application/patient_projection.py), the writer's own registry-provenance
    resolver and media lookup, and the patient's current active medicines, so
    the preview cannot show one thing and deliver another. Read-only.
    """
    job = await SqlJobRepo(db).get(job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id)
    if job is None or not isinstance(getattr(job, "result", None), dict) or not job.result.get("phases"):
        raise HTTPException(status_code=404, detail="No plan to preview for this job")
    result = without_retired_plan_fields(job.result)

    def build() -> dict[str, Any]:
        from app.features.plan_generation.application.patient_projection import patient_preview
        from app.features.plan_generation.infrastructure.plan_writer import (
            SqlPlanWriter,
            _build_provenance_resolver,
        )
        from app.models.patient_medication import PatientMedication

        writer = SqlPlanWriter(db, commit_on_write=False)
        active = set()
        if getattr(job, "patient_id", None):
            active = {
                (row.drug_name or "").strip().casefold()
                for row in db.query(PatientMedication)
                .filter(
                    PatientMedication.patient_id == job.patient_id,
                    PatientMedication.clinic_id == clinic_id,
                    PatientMedication.is_active.is_(True),
                )
                .all()
            }
        return patient_preview(
            result,
            media_for=lambda path, exercise_id, exercise: writer._media_for_exercise(
                result, path, exercise_id, exercise
            ),
            exercise_id_for=_build_provenance_resolver(result),
            active_medications=active,
        )

    return await db_in_thread(build)


@router.get("/jobs/{job_id}/original", dependencies=[Depends(require_job_access)])
async def get_original_plan(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JSONResponse:
    """The plan as the GENERATOR produced it, before any clinician edit.

    Preserved on the first edit only (see v1085), so this is the model's draft
    rather than the previous revision. Without it, editing an artifact that
    declares ai_generated=true destroyed the only record of what the model
    proposed — the first thing an audit or incident review asks for.

    404 when the job has never been edited: absence is reported, never
    substituted with the current result, which would misrepresent an edited
    plan as the model's output.
    """
    job_repo = SqlJobRepo(db)
    original = await job_repo.get_original_result(
        job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id
    )
    if original is None:
        raise HTTPException(status_code=404, detail="No pre-edit plan is on record for this job")
    # The same clinical projection the poll serves. The first edit copies the
    # whole stored result here, operator telemetry and the signed artifact
    # included, and neither belongs on a doctor's screen.
    from app.features.plan_generation.infrastructure.clinical_reason_recovery import (
        eligible_reason,
        recover_stored_reason,
    )

    if eligible_reason(original):
        original = await db_in_thread(
            lambda: recover_stored_reason(
                db, original, job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id
            )
        )
    from app.features.plan_generation.infrastructure.registry_media_projection import current_registry_media_reviews
    current_media = await db_in_thread(lambda: current_registry_media_reviews(db, original))
    return JSONResponse({"job_id": job_id, "original_result": _clinical_result_view(original, current_media)})


@router.delete("/jobs/{job_id}", dependencies=[Depends(require_job_access)])
async def cancel_plan_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JSONResponse:
    job_repo = SqlJobRepo(db)
    cancelled = await job_repo.cancel(job_id=job_id, doctor_id=current_user.id, clinic_id=clinic_id)
    if not cancelled:
        raise HTTPException(
            status_code=409,
            detail="Job not found or no longer cancellable",
        )
    # STOP THE WORK, not just the write.
    #
    # Cancelling flipped the row to `cancelled` and told the running generation
    # nothing, so it continued to completion at frontier rates and only its
    # terminal write was fenced out. The doctor pressed cancel, the screen said
    # cancelled, and the tokens kept burning to the end.
    #
    # Two mechanisms, because one is not enough: this cancels the asyncio task
    # if the job is running in THIS process, and `report()` refuses to advance a
    # row that is no longer `running`, which stops it at the next stage boundary
    # in any other worker process.
    from app.features.plan_generation.jobs.worker import cancel_inflight_job

    stopped_here = cancel_inflight_job(job_id)
    return JSONResponse(
        {"job_id": job_id, "status": "cancelled", "stopped_in_process": stopped_here}
    )


@router.post(
    "/jobs/{job_id}/retry",
    response_model=JobEnqueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_job_access)],
)
async def retry_plan_job(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> JobEnqueuedResponse:
    """Resume a technically failed generation under the same job id (program C5).

    Completed layers replay from the checkpoint at no cost; only the failed
    layer is dispatched again, once. After a contract change every layer runs
    again under the new contract.
    """
    from app.core.exception_handler import AppException
    from app.core.messages import MessageKey
    from app.features.plan_generation.infrastructure.configured_policy import (
        require_generation_policy,
    )
    from app.features.plan_generation.settings import get_plan_v2_settings

    # The enqueue route's gate (D1): a retry the worker cannot run must not spend one.
    try:
        require_generation_policy()
    except (ValueError, RuntimeError) as exc:
        logger.error("plan_generation_policy_not_approved error_type=%s", type(exc).__name__)
        raise AppException(
            status_code=503, message_key=MessageKey.CLINICAL_POLICY_NOT_APPROVED
        ) from exc

    try:
        outcome = await SqlJobRepo(db).requeue_for_manual_retry(
            job_id=job_id,
            doctor_id=current_user.id,
            clinic_id=clinic_id,
            max_manual_retries=get_plan_v2_settings().PLAN_GENERATION_MAX_MANUAL_RETRIES,
        )
    except GenerationAdmissionError as exc:
        raise _admission_http_error(exc) from exc
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Job not found")
    if outcome in ("already_queued", "already_running"):  # a re-click: the same retry
        return JobEnqueuedResponse(job_id=job_id, status=outcome.removeprefix("already_"))
    # AppException puts the key in the envelope's error.code; a dict detail on
    # an HTTPException would arrive as code "CONFLICT" with the dict stringified.
    if outcome == "not_retryable":
        raise AppException.conflict(MessageKey.JOB_NOT_RETRYABLE)
    if outcome == "superseded":
        raise AppException.conflict(MessageKey.JOB_SUPERSEDED)
    if outcome == "exhausted":
        raise AppException.conflict(MessageKey.RETRY_LIMIT_REACHED)
    if outcome == "in_flight":
        raise AppException.conflict(MessageKey.PATIENT_GENERATION_IN_PROGRESS)
    schedule_job(job_id, {})
    return JobEnqueuedResponse(job_id=job_id, status="queued")


@router.post(
    "/jobs/{job_id}/approve",
    response_model=ApproveResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_job_access)],
)
async def approve_plan_job(
    job_id: str,
    body: ApproveRequestDTO,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> ApproveResponse:
    async def decide() -> ApproveResponse:
        outcome = await ApprovePlanUseCase(
            SqlJobRepo(db, commit_on_write=False),
            SqlPlanWriter(db, commit_on_write=False),
        ).execute(
            ApprovalDecision(
                job_id=job_id,
                doctor_id=current_user.id,
                clinic_id=clinic_id,
                kind=ApprovalDecisionKind.APPROVE,
                note=body.note,
                critical_safety_acknowledged=body.critical_safety_acknowledged,
                expected_edit_count=body.expected_edit_count,
                media_accepted_without_video=tuple(body.media_accepted_without_video),
                finding_dispositions=tuple(d.model_dump() for d in body.finding_dispositions),
            )
        )
        return ApproveResponse(
            job_id=outcome.job_id,
            plan_id=outcome.plan_id,
            patient_id=outcome.patient_id,
            status="approved",
            approved_at=outcome.approved_at.isoformat(),
            output_language=str(getattr(outcome, "output_language", "") or ""),
        )

    return await _decide_once(
        db,
        action="approve",
        job_id=job_id,
        doctor_id=current_user.id,
        clinic_id=clinic_id,
        body=body,
        idempotency_key=idempotency_key,
        recorded_status="approved",
        replays_while="approved",
        answer=ApproveResponse,
        decide=decide,
    )


@router.get(
    "/jobs/{job_id}/activation",
    response_model=ApproveActivateResponse,
    dependencies=[Depends(require_job_access)],
)
async def get_plan_activation(
    job_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> ApproveActivateResponse:
    receipt = await SqlActivationTransaction(db).get(
        job_id=job_id,
        doctor_id=current_user.id,
        clinic_id=clinic_id,
    )
    if receipt is None:
        raise HTTPException(
            status_code=404, detail="No activation receipt exists for this plan generation job."
        )
    return ApproveActivateResponse(
        job_id=receipt.job_id,
        plan_id=receipt.plan_id,
        patient_id=receipt.patient_id,
        version_number=receipt.version_number,
        reviewed_edit_count=receipt.reviewed_edit_count,
        activated_edit_count=receipt.activated_edit_count,
        approved_at=receipt.approved_at.isoformat(),
        delivered_at=receipt.delivered_at.isoformat(),
        visibility_max_phase=receipt.visibility_max_phase,
        output_language=receipt.output_language,
        replayed=True,
    )


@router.post(
    "/jobs/{job_id}/approve-activate",
    response_model=ApproveActivateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_job_access)],
)
async def approve_activate_plan_job(
    job_id: str,
    body: ApproveActivateRequestDTO,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> ApproveActivateResponse:
    decision = ApprovalDecision(
        job_id=job_id,
        doctor_id=current_user.id,
        clinic_id=clinic_id,
        kind=ApprovalDecisionKind.APPROVE,
        note=body.note,
        expected_edit_count=body.expected_edit_count,
        critical_safety_acknowledged=body.critical_safety_acknowledged,
        media_accepted_without_video=tuple(body.media_accepted_without_video),
        finding_dispositions=tuple(row.model_dump() for row in body.finding_dispositions),
    )
    outcome = await ApproveActivatePlanUseCase(
        SqlJobRepo(db, commit_on_write=False),
        SqlPlanWriter(db, commit_on_write=False),
        SqlActivationTransaction(db),
    ).execute(decision, expected_patient_id=body.expected_patient_id)
    receipt = outcome.receipt
    # Same best-effort post-commit effects as delivery. A durable replay never
    # sends another notification or creates another patient plan/task tree.
    await db_in_thread(
        lambda: _after_plan_delivery(db, outcome=outcome.delivery, clinic_id=clinic_id)
    )
    return ApproveActivateResponse(
        job_id=receipt.job_id,
        plan_id=receipt.plan_id,
        patient_id=receipt.patient_id,
        version_number=receipt.version_number,
        reviewed_edit_count=receipt.reviewed_edit_count,
        activated_edit_count=receipt.activated_edit_count,
        approved_at=receipt.approved_at.isoformat(),
        delivered_at=receipt.delivered_at.isoformat(),
        visibility_max_phase=receipt.visibility_max_phase,
        output_language=receipt.output_language,
        replayed=receipt.replayed,
    )


@router.post(
    "/jobs/{job_id}/reject",
    response_model=RejectResponse,
    dependencies=[Depends(require_job_access)],
)
async def reject_plan_job(
    job_id: str,
    body: RejectRequestDTO,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> RejectResponse:
    async def decide() -> RejectResponse:
        outcome = await RejectPlanUseCase(SqlJobRepo(db, commit_on_write=False)).execute(
            ApprovalDecision(
                job_id=job_id,
                doctor_id=current_user.id,
                clinic_id=clinic_id,
                kind=ApprovalDecisionKind.REJECT,
                note=body.reason,
            )
        )
        return RejectResponse(
            job_id=outcome.job_id,
            status="rejected",
            rejected_at=outcome.rejected_at.isoformat(),
            rejection_reason=outcome.rejection_reason,
        )

    return await _decide_once(
        db,
        action="reject",
        job_id=job_id,
        doctor_id=current_user.id,
        clinic_id=clinic_id,
        body=body,
        idempotency_key=idempotency_key,
        recorded_status="rejected",
        replays_while="rejected",
        answer=RejectResponse,
        decide=decide,
        # The reason is the doctor's own words and never enters the ledger.
        from_request={"rejection_reason": body.reason},
    )


@router.post(
    "/jobs/{job_id}/edit",
    response_model=EditResponse,
    dependencies=[Depends(require_job_access)],
)
async def edit_plan_job(
    job_id: str,
    body: EditRequestDTO,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> EditResponse:
    def approved_registry_rows(ids):
        from app.models.exercise_library import ExerciseLibrary
        from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry

        rows = db.query(ExerciseLibrary).filter(
            ExerciseLibrary.exercise_id.in_(ids),
            ExerciseLibrary.is_active.is_(True),
            ExerciseLibrary.approval_status == "approved",
        ).all()
        return {row.exercise_id: _row_to_registry(row) for row in rows}

    async def decide() -> EditResponse:
        outcome = await EditPlanUseCase(
            SqlJobRepo(db, commit_on_write=False), registry_lookup=approved_registry_rows,
            media_review_lookup=SqlPlanWriter(db, commit_on_write=False).review_media_authority,
        ).execute(
            ApprovalDecision(
                job_id=job_id,
                doctor_id=current_user.id,
                doctor_name=getattr(current_user, "full_name", None),
                clinic_id=clinic_id,
                kind=ApprovalDecisionKind.EDIT,
                edited_result=body.edited_result,
                registry_selections=body.registry_selections,
                expected_edit_count=body.expected_edit_count,
            )
        )
        return EditResponse(
            job_id=outcome.job_id, edit_count=outcome.edit_count, status="succeeded"
        )

    return await _decide_once(
        db,
        action="edit",
        job_id=job_id,
        doctor_id=current_user.id,
        clinic_id=clinic_id,
        body=body,
        idempotency_key=idempotency_key,
        recorded_status="succeeded",
        replays_while=None,
        answer=EditResponse,
        decide=decide,
    )


@router.post(
    "/{plan_id}/deliver",
    response_model=DeliverResponse,
    dependencies=[Depends(require_plan_access)],
)
async def deliver_plan(
    plan_id: int,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
) -> DeliverResponse:
    # Delivery is idempotent by state: DeliverPlanUseCase answers an already
    # delivered plan from its persisted row (approval_use_case.py:530-540), so
    # the Idempotency-Key needs no cache. The header is still accepted from
    # older clients.
    writer = SqlPlanWriter(db)
    use_case = DeliverPlanUseCase(writer)
    outcome = await use_case.execute(
        DeliveryRequest(
            plan_id=plan_id,
            doctor_id=current_user.id,
            clinic_id=clinic_id,
        )
    )
    response = DeliverResponse(
        plan_id=outcome.plan_id,
        patient_id=outcome.patient_id,
        delivered_at=outcome.delivered_at.isoformat(),
        visibility_max_phase=outcome.visibility_max_phase,
        replayed=outcome.replayed,
    )
    await db_in_thread(lambda: _after_plan_delivery(db, outcome=outcome, clinic_id=clinic_id))
    return response


def _after_plan_delivery(db: Session, *, outcome, clinic_id: int) -> None:
    # No comprehension check is provisioned here (F-05, 2026-10-09): the only one was a fixed
    # medication-interaction quiz from app/services/teach_back_catalogue.py, generic clinical advice
    # no plan stated. The engine owns this module and the deletion (engine F-05); this host copy
    # follows it.
    try:
        if outcome.replayed:
            return
        from app.services.notification_router import notify

        # First delivery → plan_delivered; superseding an existing current plan
        # → plan_revised. template_key localizes at read (was hardcoded Uzbek).
        _event = "plan_revised" if outcome.is_revision else "plan_delivered"
        notify(
            db,
            _event,
            patient_id=outcome.patient_id,
            template_key=_event,
            template_params={},
            reference_type="rehab_plan",
            reference_id=outcome.plan_id,
        )
        if outcome.block_drug_titles:
            notify(
                db,
                "drug_interaction_warning",
                patient_id=outcome.patient_id,
                template_key="drug_interaction_warning",
                template_params={"drugs": "; ".join(outcome.block_drug_titles[:5])},
                reference_type="rehab_plan",
                reference_id=outcome.plan_id,
            )
    except Exception:
        logger.exception("[deliver_plan] notify failed plan=%s", outcome.plan_id)


def _hash_payload(payload: dict[str, object]) -> str:
    """Identity hash of the CLINICAL request — transport metadata excluded.

    CRITICAL (adversarial review, 2026-09-01): __trace_context carries a fresh
    random W3C traceparent per HTTP request. Hashing it made every retry of an
    identical submission produce a different request_hash, silently killing
    both the unkeyed dedupe and the Idempotency-Key path — a doctor's
    double-click would have become two jobs and two LLM bills. Stripping it
    HERE (not by call ordering) makes the invariant structural: no future
    reordering of injection vs hashing can reintroduce the defect.
    """
    identity = {k: v for k, v in payload.items() if k != "__trace_context"}
    snapshot = identity.get("patient_context_snapshot")
    if isinstance(snapshot, dict):
        identity["patient_context_snapshot"] = {
            key: value for key, value in snapshot.items() if key != "captured_at"
        }
    serialized = json.dumps(identity, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# How long a COMPLETED generation may still be replayed to the same key.
#
# The client key is a content hash (`requestKey`, doctor-plans-gate.tsx): the
# same patient + case text + language hashes identically forever. Replaying a
# `succeeded` job on that key with no time bound therefore meant a doctor could
# NEVER re-generate a case they had generated before -- Generate returned 202
# and handed back a plan authored at some earlier time, on an earlier build,
# against earlier evidence and an earlier registry, with nothing on screen to
# say it was not new.
#
# A short window keeps the case this replay exists for -- the 202 response was
# lost in flight and the client retries while, or just after, the job finishes
# -- and excludes the case it was never meant to cover: a deliberate
# re-generation minutes or days later.
_SUCCEEDED_REPLAY_WINDOW = timedelta(minutes=10)


async def _find_job_by_hash(
    db: Session, *, doctor_id: int, clinic_id: int, request_hash: str
) -> Optional[str]:
    """Legacy read-only lookup, retained for existing operator/test callers.

    Enqueue does NOT use this time window or this lookup for submission replay:
    request_receipts owns durable intent identity and atomic active deduplication.
    Failed/cancelled jobs are excluded from this legacy helper so the
    same key under a fresh attempt creates a new job instead of returning a
    dead one, and a `succeeded` job is replayed only inside
    ``_SUCCEEDED_REPLAY_WINDOW`` so a deliberate re-generation is never answered
    with a stale plan.
    """
    return await _find_job_by_hash_in_statuses(
        db,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        request_hash=request_hash,
        statuses=("queued", "running", "succeeded"),
        log_label="idempotency_key_lookup_failed",
        succeeded_newer_than=datetime.now(timezone.utc) - _SUCCEEDED_REPLAY_WINDOW,
    )


async def _find_inflight_job_by_hash(
    db: Session, *, doctor_id: int, clinic_id: int, request_hash: str
) -> Optional[str]:
    """Lookup an in-flight (queued|running) job with the same request hash.

    Backs the unconditional enqueue dedup: a concurrent identical submit returns
    this job instead of billing a second generation. Deliberately excludes
    terminal statuses (incl. `succeeded`) so a re-generation after completion is
    never blocked — that is the difference from `_find_job_by_hash`.
    """
    return await _find_job_by_hash_in_statuses(
        db,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        request_hash=request_hash,
        statuses=("queued", "running"),
        log_label="inflight_dedup_lookup_failed",
    )


async def _find_job_by_hash_in_statuses(
    db: Session,
    *,
    doctor_id: int,
    clinic_id: int,
    request_hash: str,
    statuses: tuple[str, ...],
    log_label: str,
    succeeded_newer_than: Optional[datetime] = None,
) -> Optional[str]:
    from sqlalchemy import and_, func, or_

    from app.core.db_thread import db_in_thread
    from app.models.plan_generation_job import PlanGenerationJob

    def _query() -> Optional[str]:
        # `succeeded` is age-bounded when a cutoff is given; the in-flight
        # statuses never are, because a queued or running job IS the current
        # attempt however long it has been going.
        if succeeded_newer_than is not None and "succeeded" in statuses:
            live = [s for s in statuses if s != "succeeded"]
            # Age the job from when it FINISHED, not when it started.
            #
            # Measured on production: a complex generation runs 4-15 minutes. A
            # ten-minute window measured from `created_at` means a long job is
            # already outside its own replay window at the instant it succeeds
            # -- so the one case this replay exists for (the client lost the 202
            # and retries as the job lands) was unprotected for exactly the
            # long, expensive generations where losing it costs the most.
            # `completed_at` is the moment the result became replayable.
            finished_at = func.coalesce(
                PlanGenerationJob.completed_at, PlanGenerationJob.created_at
            )
            status_clause = or_(
                PlanGenerationJob.status.in_(live),
                and_(
                    PlanGenerationJob.status == "succeeded",
                    finished_at >= succeeded_newer_than,
                ),
            )
        else:
            status_clause = PlanGenerationJob.status.in_(list(statuses))
        row = (
            db.query(PlanGenerationJob.id)
            .filter(
                PlanGenerationJob.doctor_id == doctor_id,
                PlanGenerationJob.clinic_id == clinic_id,
                PlanGenerationJob.request_hash == request_hash,
                status_clause,
            )
            .order_by(PlanGenerationJob.created_at.desc())
            .first()
        )
        return row[0] if row else None

    try:
        return await db_in_thread(_query)
    except Exception:
        logger.exception(log_label)
        return None
