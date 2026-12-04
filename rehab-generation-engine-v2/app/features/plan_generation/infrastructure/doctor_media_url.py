"""Doctor Add Video: one attempt's authority, validation, quarantine and lifecycle (owner media rules, V3).

INTERNAL VIDEO FIRST -> DOCTOR-PROVIDED URL IF MISSING -> VALIDATE -> PREVIEW ->
CONFIRM -> APPROVED PATIENT DELIVERY. There is no automated external video
search anywhere in the engine (no web, LLM or catalogue lookup for videos);
a missing library video is the lifecycle state `none`, and the doctor may add
an address here.

WHAT THE SERVER VERIFIES AUTOMATICALLY, on every attempt (media_ingestion):
  * source: https only; no credentials, custom port or fragment; no localhost,
    .local or .internal host; owner-blocked hosts refused; every DNS answer must
    be a public address (no private, loopback, link-local, NAT64/IPv4-mapped
    private); the connection dials only those checked addresses while TLS still
    verifies the hostname; every redirect is re-validated (at most 3);
  * playability of the bytes actually fetched: HTTP 200, Content-Type video/mp4
    or video/webm, Content-Length consistent with the body, at most 20 MiB, and
    the container signature (MP4 `ftyp` box / WebM EBML header); the sha256 of
    the bytes is recorded and re-checked on every inspection, confirmation and
    patient read.
  An address that fails any of these is QUARANTINED with the failing check
  (media_lifecycle.QUARANTINE_REASONS) and never delivered; the exercise stays.

WHAT IS RECORDED AS THE DOCTOR'S ATTESTATION, because neither a video file nor
its server states it machine-readably and reliably:
  * the licence basis (clinic_owned, creator_permission, open_licence,
    public_domain) and its reference (the licence name or permission record;
    required for open_licence and creator_permission);
  * the attribution to show with the video;
  * that the licence permits storing a copy and showing it to this patient
    (`patient_display_permitted`). UzCure serves its own verified copy through
    the authenticated media route, so this attestation is the "embedding"
    permission: the third-party page is never framed.
  A missing licence basis quarantines the address as `licence_not_attested`;
  `patient_display_permitted: false` quarantines it as `embedding_not_permitted`.

RECORDED SOURCE RIGHTS WIN. An address whose source rights a platform reviewer
recorded (source_permission_resources) is admitted on those rights alone; a
recorded refusal is never overridden by an attestation
(`source_not_permitted`).

Plan-scoped: nothing here writes exercise_library, a registry association or
any catalogue table. A doctor-added video is never promoted to the library.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.features.plan_generation.domain.media_lifecycle import (
    DELIVERED,
    DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
    DOCTOR_URL_PENDING_VALIDATION,
    DOCTOR_URL_PREVIEWABLE,
    DOCTOR_URL_QUARANTINED,
    QUARANTINE_REASONS,
)

RECORDED_SOURCE_PERMISSION = "recorded_source_permission"
DOCTOR_ATTESTATION = "doctor_attestation"

#: The checks media_ingestion performs on every doctor-provided address.
AUTOMATIC_CHECKS: tuple[str, ...] = (
    "https_public_address_no_credentials",
    "owner_blocked_host_refused",
    "public_dns_only_pinned_connection_tls_verified",
    "redirects_revalidated",
    "http_200_video_content_type",
    "size_at_most_20_mib",
    "container_signature_mp4_or_webm",
    "content_sha256_recorded",
)
#: What the doctor attests and the server records (not machine-verifiable).
ATTESTED_FIELDS: tuple[str, ...] = (
    "licence_basis", "licence_reference", "attribution", "patient_display_permitted",
)

LicenceBasis = Literal["clinic_owned", "creator_permission", "open_licence", "public_domain"]
_REFERENCE_REQUIRED = frozenset({"creator_permission", "open_licence"})


class DoctorAttestation(BaseModel):
    """The doctor's statement of the rights a video address carries."""

    model_config = ConfigDict(extra="forbid")
    licence_basis: LicenceBasis | None = None
    licence_reference: str | None = Field(default=None, max_length=500)
    attribution: str | None = Field(default=None, max_length=300)
    patient_display_permitted: bool | None = None


def attestation_problem(attestation: DoctorAttestation | None) -> str | None:
    """The quarantine reason an attestation leaves, or None when it is complete."""
    if attestation is None or attestation.licence_basis is None:
        return "licence_not_attested"
    if attestation.licence_basis in _REFERENCE_REQUIRED and not (attestation.licence_reference or "").strip():
        return "licence_not_attested"
    if attestation.patient_display_permitted is not True:
        return "embedding_not_permitted"
    return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _event(submission: Any, status: str, actor: int, **detail: Any) -> None:
    row = {"at": _now().isoformat(), "status": status, "actor": actor}
    row.update({k: v for k, v in detail.items() if v is not None})
    submission.events = [*(submission.events or []), row]
    submission.updated_at = _now()


def transition(submission: Any, status: str, *, actor: int, reason: str | None = None, **fields: Any) -> None:
    """Move a submission to `status`, recording the audit event."""
    if status == DOCTOR_URL_QUARANTINED and reason not in QUARANTINE_REASONS:
        raise ValueError(f"unknown quarantine reason {reason!r}")
    submission.status = status
    submission.quarantine_reason = reason if status == DOCTOR_URL_QUARANTINED else None
    for key, value in fields.items():
        setattr(submission, key, value)
    _event(submission, status, actor, reason=reason)


def recorded_resource_exists(db: Session, source_url_sha: str, clinic_id: int) -> bool:
    """Whether a platform reviewer recorded source rights for exactly this address."""
    from sqlalchemy import or_

    from app.models.source_permission import SourcePermissionResource as Resource

    return db.query(Resource.id).filter(
        Resource.source_uri_sha256 == source_url_sha,
        or_(Resource.clinic_id.is_(None), Resource.clinic_id == clinic_id),
    ).first() is not None


def open_submission(
    db: Session, *, source_url: str, exercise_path: str, attestation: DoctorAttestation | None,
    resource_selector: str | None = None, **scope: Any,
) -> Any:
    """Record one Add Video attempt and decide its authority before any byte is fetched.

    Returns the submission: `doctor_url_pending_validation` (fetch next) or
    `doctor_url_quarantined` with the reason. The caller commits.
    """
    from app.models.plan_media_url_submission import PlanMediaUrlSubmission

    from .media_ingestion import MediaImportError, validate_remote_url
    from .media_service import MediaBindingError, exercise_at, _target_fingerprint, owned_job

    job = owned_job(db, **scope)
    exercise = exercise_at(job.result_json or {}, exercise_path)
    if exercise is None:
        raise MediaBindingError("This exercise is no longer in the plan.")
    actor = int(scope["doctor_id"])
    try:
        canonical, host = validate_remote_url(source_url)
        refused = None
    except MediaImportError as exc:
        canonical, host, refused = source_url, "", exc.reason
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    recorded = bool(host) and recorded_resource_exists(db, digest, int(scope["clinic_id"]))
    submission = PlanMediaUrlSubmission(
        id=str(uuid.uuid4()), job_id=job.id, clinic_id=scope["clinic_id"], doctor_id=actor,
        patient_id=scope["patient_id"], exercise_path=exercise_path,
        occurrence_id=str(exercise.get("occurrence_id") or "") or None,
        exercise_fingerprint=_target_fingerprint(job.result_json or {}, exercise_path, exercise), revision=scope["revision"],
        source_url=canonical, source_url_sha=digest, source_host=host[:255] or "-",
        authority=RECORDED_SOURCE_PERMISSION if recorded else DOCTOR_ATTESTATION,
        status=DOCTOR_URL_PENDING_VALIDATION,
        attestation=attestation.model_dump() if attestation is not None else None,
        events=[], created_at=_now(), updated_at=_now(),
    )
    _event(submission, DOCTOR_URL_PENDING_VALIDATION, actor, authority=submission.authority)
    db.add(submission)
    if refused is None and recorded:
        from .media_permissions import authorize_source

        try:
            authorize_source(db, source_url=canonical, fingerprint=submission.exercise_fingerprint,
                             scope=scope, resource_selector=resource_selector)
        except MediaBindingError:
            refused = "source_not_permitted"
    elif refused is None:
        refused = attestation_problem(attestation)
    if refused is not None:
        transition(submission, DOCTOR_URL_QUARANTINED, actor=actor, reason=refused)
    db.flush()
    return submission


def submission_for(db: Session, submission_id: str | None, **scope: Any) -> Any:
    if not submission_id:
        return None
    from app.models.plan_media_url_submission import PlanMediaUrlSubmission

    return db.query(PlanMediaUrlSubmission).filter_by(
        id=submission_id, job_id=scope["job_id"], clinic_id=scope["clinic_id"],
        doctor_id=scope["doctor_id"],
    ).populate_existing().one_or_none()


def assert_same_occurrence(submission: Any, plan: Any, path: str) -> None:
    """The address binds to the exact exercise OCCURRENCE it was added for (V3, root V5 identity).

    A submission recorded with an occurrence id confirms only while that occurrence is
    still the exercise at `path`; an edit that moved or replaced the exercise refuses.
    """
    from app.features.plan_generation.domain.plan_rows import occurrence_at

    from .media_service import MediaBindingError

    expected = str(getattr(submission, "occurrence_id", None) or "")
    if expected and occurrence_at(plan, path) != expected:
        raise MediaBindingError(
            "This video was added for another exercise occurrence. Reload the plan and add it again."
        )


def asset_attestation(submission: Any, *, content_sha256: str) -> dict[str, Any]:
    """What an inline asset admitted on the doctor's attestation records as its authority."""
    attested = dict(submission.attestation or {})
    return {
        "authority": DOCTOR_ATTESTATION,
        "submission_id": submission.id,
        "source_host": submission.source_host,
        "source_url_sha": submission.source_url_sha,
        "content_sha256": content_sha256,
        **{key: attested.get(key) for key in ATTESTED_FIELDS},
        "licence_status": "doctor_attested",
        "attested_by": submission.doctor_id,
        "attested_at": _now().isoformat(),
        "automatic_checks": list(AUTOMATIC_CHECKS),
    }


def submission_of_asset(db: Session, asset: Any) -> Any:
    """The Add Video attempt an asset answers (named on the asset), or None."""
    submission_id = (getattr(asset, "doctor_attestation", None) or {}).get("submission_id")
    if not submission_id:
        return None
    from app.models.plan_media_url_submission import PlanMediaUrlSubmission

    return db.query(PlanMediaUrlSubmission).filter_by(
        id=submission_id, job_id=asset.job_id, clinic_id=asset.clinic_id,
    ).populate_existing().one_or_none()


def submission_view(submission: Any) -> dict[str, Any]:
    """The client's view of an attempt: never the address, only its host."""
    attested = dict(submission.attestation or {})
    return {
        "submission_id": submission.id,
        "exercise_path": submission.exercise_path,
        "occurrence_id": submission.occurrence_id,
        "edit_count": submission.revision,
        "status": submission.status,
        "quarantine_reason": submission.quarantine_reason,
        "source_host": submission.source_host,
        "authority": submission.authority,
        "licence_basis": attested.get("licence_basis"),
        "licence_reference": attested.get("licence_reference"),
        "attribution": attested.get("attribution"),
        "asset_id": submission.asset_id,
        "preview_path": (f"/plans/jobs/{submission.job_id}/media/{submission.asset_id}/content"
                         if submission.asset_id and submission.status != DOCTOR_URL_QUARANTINED else None),
        "events": [dict(e) for e in submission.events or []],
    }


def submissions_for_exercise(db: Session, *, exercise_path: str | None = None, **scope: Any) -> list[dict]:
    """The doctor's Add Video attempts on this plan (newest first), client-safe."""
    from app.models.plan_media_url_submission import PlanMediaUrlSubmission
    from .media_service import owned_job

    owned_job(db, **scope)
    query = db.query(PlanMediaUrlSubmission).filter_by(
        job_id=scope["job_id"], clinic_id=scope["clinic_id"], doctor_id=scope["doctor_id"],
    )
    if exercise_path is not None:
        query = query.filter(PlanMediaUrlSubmission.exercise_path == exercise_path)
    return [submission_view(row) for row in query.order_by(PlanMediaUrlSubmission.created_at.desc()).all()]


def doctor_media_status(view: dict[str, Any], path: str, exercise: dict[str, Any], *,
                        plan_approved: bool) -> str | None:
    """The plan-view lifecycle of a doctor-confirmed video at `path`, or None.

    A confirmation recorded in this plan (`__meta.confirmed_media`, same managed
    address and exercise) is `doctor_url_confirmed_awaiting_approval` until the
    plan is approved, then `delivered`. Transient states (pending,
    quarantined, previewable) live on the submission, not in the plan.
    """
    from app.features.plan_generation.application.media_binding import confirmed_media

    if not str(exercise.get("video_url") or "").strip() or not confirmed_media(view, path, exercise):
        return None
    return DELIVERED if plan_approved else DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL


__all__ = [
    "AUTOMATIC_CHECKS", "ATTESTED_FIELDS", "DOCTOR_ATTESTATION", "DoctorAttestation",
    "RECORDED_SOURCE_PERMISSION", "asset_attestation", "attestation_problem", "doctor_media_status",
    "assert_same_occurrence", "open_submission", "submission_for", "submission_of_asset", "submission_view",
    "submissions_for_exercise", "transition", "DOCTOR_URL_PREVIEWABLE",
]
