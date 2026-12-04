"""Current source authority for imported media, separate from clinical review.

Server-created asset UUIDs bind immutable usage operation keys to saved bytes.
Neither a browser selector nor a clinician's confirmation creates a grant.
No network runs here, and no evidence reference is exposed to the client.
"""

from functools import wraps
import hashlib

from pydantic import ValidationError

from app.features.plan_generation.domain.source_permissions import (
    PermissionAction as Action,
    PermissionRequest,
    UsageContext,
)
from app.features.plan_generation.infrastructure.media_ingestion import validate_remote_url
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError,
    PermissionRevisionConflict,
    SourcePermissionRepository,
)

ACCESS = frozenset({Action.AUTOMATED_ACCESS, Action.COMMERCIAL_USE})
CONTENT = frozenset({Action.STORAGE, Action.COMMERCIAL_USE, Action.REDISTRIBUTION})


def media_operation(asset_id, stage="preview"):
    return f"media:{asset_id}:{stage}"


def _guard(fn):
    @wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (PermissionAuthorityError, PermissionRevisionConflict, ValidationError) as exc:
            # Import locally to avoid a service/adapter module cycle.
            from .media_service import MediaBindingError

            raise MediaBindingError(
                "Current permission for this demonstration is unavailable.", 403
            ) from exc
    return guarded


def context_for(scope, fingerprint):
    return UsageContext(
        clinic_id=scope["clinic_id"], patient_id=scope["patient_id"],
        job_id=scope["job_id"], plan_revision=scope["revision"],
        exercise_fingerprint=fingerprint,
    )


def canonical_source(source_url):
    canonical, _ = validate_remote_url(source_url)
    return canonical, hashlib.sha256(canonical.encode()).hexdigest()


def _source_request(db, *, source_url, fingerprint, scope, resource_selector=None, content=None):
    canonical, source_digest = canonical_source(source_url)
    context = context_for(scope, fingerprint)
    repo = SourcePermissionRepository(db)
    identity = repo.resolve_media_resource(
        resource_selector, context, source_uri_sha256=source_digest
    )
    request = PermissionRequest(
        **identity.model_dump(exclude={"context", "content_sha256"}),
        content_sha256=hashlib.sha256(content).hexdigest() if content is not None else None,
        actions=CONTENT if content is not None else ACCESS,
        context=context, use_scope="plan",
    )
    return canonical, request, repo


@_guard
def source_download_deadline(db, *, source_url, fingerprint, scope, resource_selector=None):
    """Earliest real access-authority boundary; never supplied by the browser."""
    _, request, repo = _source_request(
        db, source_url=source_url, fingerprint=fingerprint, scope=scope,
        resource_selector=resource_selector,
    )
    return repo.evaluate_media_use(request).recheck_at


@_guard
def authorize_source(db, *, source_url, fingerprint, scope, resource_selector=None,
                     content=None, asset_id=None):
    canonical, request, repo = _source_request(
        db, source_url=source_url, fingerprint=fingerprint, scope=scope,
        resource_selector=resource_selector, content=content,
    )
    if asset_id is None:
        repo.evaluate_media_use(request)
    else:
        repo.record_usage(request, operation_key=media_operation(asset_id))
    return canonical, request


@_guard
def authorize_asset(db, *, asset, scope, fingerprint=None, content=None,
                    new_asset_id=None, confirmation_revision=None, recipient=False):
    """Re-evaluate saved immutable provenance under current context and rights."""
    attested = getattr(asset, "doctor_attestation", None)
    if isinstance(attested, dict) and attested.get("authority") == "doctor_attestation":
        return _attested_asset(asset, attested, content=content, recipient=recipient)
    fingerprint = fingerprint or asset.exercise_fingerprint
    context = context_for(scope, fingerprint)
    repo = SourcePermissionRepository(db)
    saved = repo.read_media_receipt(
        context=context, operation_key=media_operation(asset.id),
        recipient_asset_id=asset.id if recipient else None,
    )
    canonical, source_digest = canonical_source(asset.source_url)
    if (
        saved.source_uri_sha256 != source_digest
        or asset.source_url_sha != source_digest
        or saved.content_sha256 != asset.content_sha256
        or saved.context.exercise_fingerprint != asset.exercise_fingerprint
        or (content is not None and (
            hashlib.sha256(content).hexdigest() != saved.content_sha256
            or len(content) != asset.content_size
        ))
    ):
        raise PermissionAuthorityError("Saved media provenance no longer matches its bytes")
    request = PermissionRequest.model_validate(saved.model_dump() | {
        "context": context, "actions": CONTENT,
    })
    if new_asset_id is not None:
        repo.record_usage(request, operation_key=media_operation(new_asset_id))
    elif confirmation_revision is not None:
        repo.record_usage(request, operation_key=media_operation(
            asset.id, f"confirm:{confirmation_revision}"
        ))
    else:
        repo.evaluate_media_use(request, recipient_asset_id=asset.id if recipient else None)
    return canonical, request


def _attested_asset(asset, attested, *, content=None, recipient=False):
    """A doctor-provided address admitted on the doctor's recorded attestation (V3).

    No source rights are recorded for it, so none are read: its authority is
    the attestation recorded at preview (doctor_media_url), bound to these exact
    bytes and this address. Every read still proves the bytes are the ones the
    automatic checks passed, and a patient (recipient) reads only a confirmed
    asset; publication in an approved plan is checked by the content route.
    """
    canonical, source_digest = canonical_source(asset.source_url)
    if (
        asset.source_url_sha != source_digest
        or attested.get("source_url_sha") != source_digest
        or attested.get("content_sha256") != asset.content_sha256
        or attested.get("patient_display_permitted") is not True
        or not attested.get("licence_basis")
        or (content is not None and (
            hashlib.sha256(content).hexdigest() != asset.content_sha256
            or len(content) != asset.content_size
        ))
    ):
        raise PermissionAuthorityError("Saved media attestation no longer matches its bytes")
    if recipient and asset.confirmed_at is None:
        raise PermissionAuthorityError("An unconfirmed doctor-provided video is never delivered")
    return canonical, None
