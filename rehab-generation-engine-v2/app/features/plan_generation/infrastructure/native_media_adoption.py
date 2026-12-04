"""Worker native-media adoption, without IO, commits or implicit authority.

Admission and adoption run in separate caller-owned transactions. Close the
admission transaction before ``stage_adoption`` does filesystem IO. Adoption
uses one SAVEPOINT for the exact current receipt, object and plan association;
the caller must commit the outer transaction before publishing its result.

Staging failures clean their own incomplete file in NativeMediaStore. A later
DB failure/unknown commit leaves a PRIVATE unreferenced object, never a public
URL. The caller retains the descriptor for explicit orphan reconciliation;
this module must not delete a file which an ambiguous commit may reference.
Native object RLS remains authoritative; this boundary supplies no SQL bypass.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import re
import secrets
from uuid import uuid4

from app.core.managed_media_storage import NativeMediaDescriptor
from app.core.registry_media_authority import registry_media_review
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.domain.source_permissions import PermissionRequest, UsageContext
from app.features.plan_generation.infrastructure.media_permissions import CONTENT, canonical_source, media_operation
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError, PermissionRevisionConflict, SourcePermissionRepository, registered_object_id,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_job import PlanGenerationJob as Job
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionResource


def _now(clock):
    value = clock() if clock is not None else datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Aware server time required")
    return value


def _stored_time(value):
    # SQLite ORM fixtures strip timezone; PostgreSQL timestamps are aware.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _review_json(review):
    return json.dumps(review, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class NativeAdoptionTicket:
    """Server-only admission snapshot. Revalidated, never a bearer capability."""

    resource_id: str
    request: PermissionRequest
    worker_attempt: int
    registry_id: str
    exercise_path: str
    source_url: str
    review_json: str
    content_size: int
    content_type: str
    admitted_at: datetime
    expires_at: datetime
    reuse_descriptor: NativeMediaDescriptor | None = None


@dataclass(frozen=True)
class NativeAdoptionResult:
    """Flushed only: publish after the caller's transaction commits."""

    asset_id: str
    object_id: str
    expires_at: datetime
    reused: bool
    unused_staged_object_id: str | None = None


class NativeStagingExpired(PermissionAuthorityError):
    """A completed private copy needs reconciliation, never publication."""

    def __init__(self, descriptor):
        super().__init__("Native admission expired during staging; private orphan retained")
        self.staged_object_id = descriptor.object_id


def _registry(db, registry_id, *, lock=False):
    query = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.exercise_id == registry_id, *ExerciseLibrary.offerable(),
    ).populate_existing()
    row = (query.with_for_update() if lock else query).one_or_none()
    review = registry_media_review(row) if row is not None else None
    if review is None:
        raise PermissionAuthorityError("Current recorded registry clinical review required")
    return row, review


def _request_identity(repo, ticket):
    request = PermissionRequest.model_validate(ticket.request.model_dump())
    identity = repo.resolve_plan_resource(
        ticket.resource_id, request.context, source_uri_sha256=request.source_uri_sha256,
        resource_version=request.resource_version, worker_attempt=ticket.worker_attempt,
    )
    if (request.actions != CONTENT or request.context.exercise_fingerprint is None
            or request.use_scope != ("case" if request.context.patient_id is None else "plan")
            or any(getattr(identity, key) != getattr(request, key) for key in (
                "source_id", "dataset_id", "resource_id", "resource_version", "source_uri_sha256"))
            or identity.content_sha256 not in (None, request.content_sha256)):
        raise PermissionAuthorityError("Exact native source and use identity required")
    return request


def _validate_ticket(ticket, now):
    if not isinstance(ticket, NativeAdoptionTicket):
        raise ValueError("Server native adoption ticket required")
    if (type(ticket.worker_attempt) is not int or ticket.worker_attempt <= 0
            or not re.fullmatch(r"phases\.\d+\.exercises\.\d+", ticket.exercise_path)
            or type(ticket.content_size) is not int or ticket.content_size <= 0
            or ticket.content_type not in {"video/mp4", "video/webm"}
            or ticket.admitted_at.tzinfo is None or ticket.expires_at.tzinfo is None
            or ticket.admitted_at > now or ticket.expires_at <= now
            or not ticket.admitted_at < ticket.expires_at <= ticket.admitted_at + timedelta(hours=1)):
        raise PermissionAuthorityError("Native adoption admission expired or malformed")


def _existing(db, ticket):
    context = ticket.request.context
    return db.query(PlanGenerationMedia).filter_by(
        job_id=context.job_id, clinic_id=context.clinic_id,
        preview_revision=context.plan_revision, exercise_path=ticket.exercise_path,
    ).populate_existing().all()


def _match_object(obj, ticket, descriptor=None):
    if (obj is None or obj.permission_resource_id != ticket.resource_id
            or obj.resource_version != ticket.request.resource_version
            or obj.source_uri_sha256 != ticket.request.source_uri_sha256
            or obj.content_sha256 != ticket.request.content_sha256
            or obj.content_size != ticket.content_size or obj.content_type != ticket.content_type
            or obj.clinic_id not in (None, ticket.request.context.clinic_id)):
        raise PermissionAuthorityError("Native object provenance differs from admitted source")
    stored = obj.to_descriptor()
    if descriptor is not None and stored != descriptor:
        raise PermissionAuthorityError("Native descriptor differs from immutable object")
    return stored


def _replay(db, repo, ticket, existing, now):
    if len(existing) != 1:
        raise PermissionRevisionConflict("Ambiguous native association; reload the generation")
    asset = existing[0]
    context = ticket.request.context
    doctor_id = db.query(Job.doctor_id).filter_by(id=context.job_id).scalar()
    if (asset.storage_kind != "native" or asset.patient_id != context.patient_id
            or asset.doctor_id != doctor_id
            or asset.exercise_fingerprint != context.exercise_fingerprint
            or asset.registry_exercise_id != ticket.registry_id
            or _review_json(asset.registry_content_review) != ticket.review_json
            or asset.source_url != ticket.source_url or asset.source_url_sha != ticket.request.source_uri_sha256
            or asset.content_sha256 != ticket.request.content_sha256
            or asset.content_size != ticket.content_size or asset.content_type != ticket.content_type
            or (asset.confirmed_at is None and _stored_time(asset.expires_at) <= now)):
        raise PermissionRevisionConflict("Existing native association is stale or differs")
    repo.recheck_plan_receipt(ticket.request, operation_key=media_operation(asset.id),
                             worker_attempt=ticket.worker_attempt)
    obj = db.query(ManagedMediaObject).filter_by(id=asset.managed_object_id).one_or_none()
    return asset, _match_object(obj, ticket)


def prepare_worker_adoption(db, *, context, worker_attempt, registry_id, exercise_path, exercise,
                            resource_id, resource_version, expected_size, content_type, clock=None,
                            processing_regions=frozenset(), recipient_regions=frozenset(),
                            processor_id=None, fulfilled_attribution_ids=frozenset()):
    """Admit actual current rights/review; caller closes transaction before IO.

    Exercise is the server's current in-flight plan exercise, not browser input.
    Rights context includes its canonical clinical fingerprint; no plan dose or
    registry content is generated or altered here.
    """
    now = _now(clock)
    context = UsageContext.model_validate(context.model_dump())
    if str(exercise.get("exercise_id") or "") != registry_id:
        raise PermissionAuthorityError("Selected exercise does not name this registry source")
    fingerprint = exercise_fingerprint(exercise)
    if context.exercise_fingerprint not in (None, fingerprint):
        raise PermissionAuthorityError("Selected exercise context differs")
    context = UsageContext.model_validate(context.model_dump() | {"exercise_fingerprint": fingerprint})
    row, review = _registry(db, registry_id)
    source_url, source_sha = canonical_source(row.video_url)
    repo = SourcePermissionRepository(db, clock=clock)
    identity = repo.resolve_plan_resource(resource_id, context, source_uri_sha256=source_sha,
                                         resource_version=resource_version, worker_attempt=worker_attempt)
    request = PermissionRequest(
        **identity.model_dump(exclude={"context", "content_sha256"}), context=context,
        content_sha256=review["content_sha256"], actions=CONTENT,
        use_scope="case" if context.patient_id is None else "plan",
        processing_regions=processing_regions, recipient_regions=recipient_regions,
        processor_id=processor_id, fulfilled_attribution_ids=fulfilled_attribution_ids,
    )
    # Dataset -> job first. Do not lock a registry row before this order.
    decision = repo.evaluate_plan_use(request, worker_attempt=worker_attempt)
    _, current_review = _registry(db, registry_id, lock=True)
    if current_review != review:
        raise PermissionRevisionConflict("Registry review changed during admission")
    expires = min(now + timedelta(hours=1), decision.recheck_at or now + timedelta(hours=1))
    ticket = NativeAdoptionTicket(resource_id, request, worker_attempt, registry_id, exercise_path,
                                  source_url, _review_json(review), expected_size, content_type, now, expires)
    _validate_ticket(ticket, now)
    previous = _existing(db, ticket)
    if previous:
        from dataclasses import replace
        asset, descriptor = _replay(db, repo, ticket, previous, now)
        ticket = replace(ticket, expires_at=min(expires, _stored_time(asset.expires_at)),
                         reuse_descriptor=descriptor)
    else:
        # The object this job's clinic resolves (own clinic-scoped registration,
        # else the public one); re-read under the claim context just set.
        object_id = registered_object_id(db, registry_id, context.clinic_id)
        if object_id:
            from dataclasses import replace
            obj = db.query(ManagedMediaObject).filter_by(id=object_id).one_or_none()
            ticket = replace(ticket, reuse_descriptor=_match_object(obj, ticket))
    _validate_ticket(ticket, _now(clock))
    return ticket


def stage_adoption(store, ticket, source_path, *, clock=None):
    """Filesystem-only; no database/HTTP access or assumption of final authority."""
    _validate_ticket(ticket, _now(clock))
    if ticket.reuse_descriptor is not None:
        ticket.reuse_descriptor.validate()
        return ticket.reuse_descriptor
    descriptor = store.stage_local(source_path, expected_sha256=ticket.request.content_sha256,
                                   expected_size=ticket.content_size, content_type=ticket.content_type)
    try:
        _validate_ticket(ticket, _now(clock))
    except PermissionAuthorityError as exc:
        raise NativeStagingExpired(descriptor) from exc
    return descriptor


def adopt_worker_media(db, *, ticket, descriptor, clock=None):
    """Flush exact receipt+object+asset together; never commit or perform IO.

    If this raises, retain ``descriptor.object_id`` for private orphan
    reconciliation. An outer COMMIT failure has an unknown outcome: do not
    delete filesystem bytes until a fresh authorized lookup proves no reference.
    """
    now = _now(clock)
    _validate_ticket(ticket, now)
    if not isinstance(descriptor, NativeMediaDescriptor):
        raise ValueError("Server native descriptor required")
    descriptor.validate()
    if (descriptor.content_sha256 != ticket.request.content_sha256
            or descriptor.content_size != ticket.content_size or descriptor.content_type != ticket.content_type):
        raise PermissionAuthorityError("Staged bytes differ from admitted clinical/source identity")
    repo = SourcePermissionRepository(db, clock=clock)
    with db.begin_nested():
        request = _request_identity(repo, ticket)
        repo.evaluate_plan_use(request, worker_attempt=ticket.worker_attempt)
        row, review = _registry(db, ticket.registry_id, lock=True)
        canonical, digest = canonical_source(row.video_url)
        if (_review_json(review) != ticket.review_json or canonical != ticket.source_url
                or digest != request.source_uri_sha256 or review["content_sha256"] != descriptor.content_sha256):
            raise PermissionRevisionConflict("Recorded registry review changed after staging")
        previous = _existing(db, ticket)
        if previous:
            asset, stored = _replay(db, repo, ticket, previous, now)
            _validate_ticket(ticket, _now(clock))
            return NativeAdoptionResult(asset.id, stored.object_id, _stored_time(asset.expires_at), True,
                                        descriptor.object_id if descriptor.object_id != stored.object_id else None)
        asset_id = str(uuid4())
        repo.record_usage(request, operation_key=media_operation(asset_id), worker_attempt=ticket.worker_attempt)
        _validate_ticket(ticket, _now(clock))
        obj = db.query(ManagedMediaObject).filter_by(id=descriptor.object_id).one_or_none()
        if obj is None:
            resource = db.query(SourcePermissionResource).filter_by(id=ticket.resource_id).one()
            obj = ManagedMediaObject.from_descriptor(descriptor, resource, worker_id=get_worker_id(),
                                                    worker_attempt=ticket.worker_attempt)
            db.add(obj)
            db.flush()
        else:
            _match_object(obj, ticket, descriptor)
        context = request.context
        # Actual current Job was fenced by record_usage, not a supplied doctor.
        doctor_id = db.query(Job.doctor_id).filter_by(id=context.job_id).scalar()
        asset = PlanGenerationMedia(
            id=asset_id, job_id=context.job_id, clinic_id=context.clinic_id, doctor_id=doctor_id,
            patient_id=context.patient_id, exercise_path=ticket.exercise_path,
            exercise_fingerprint=context.exercise_fingerprint, preview_revision=context.plan_revision,
            source_url=ticket.source_url, source_url_sha=request.source_uri_sha256,
            preview_token=secrets.token_urlsafe(32), content_type=descriptor.content_type,
            content_sha256=descriptor.content_sha256, content_size=descriptor.content_size,
            content_base64=None, storage_kind="native", managed_object_id=obj.id,
            registry_exercise_id=ticket.registry_id, registry_content_review=json.loads(ticket.review_json),
            created_at=now, expires_at=ticket.expires_at,
            # OWNER MEDIA RULE 1 (ROOT V1): this is an APPROVED library video
            # (adoption admits only a current recorded content approval), bound
            # at generation; no per-exercise doctor confirmation follows. The
            # binding is final for this revision. The patient still receives it
            # only after the doctor approves the plan: the content route and the
            # recipient RLS (permission_media_read) also require an approved,
            # delivered plan whose published exercise names this asset.
            confirmed_at=now, confirmed_revision=context.plan_revision,
        )
        db.add(asset)
        db.flush()
        _validate_ticket(ticket, _now(clock))
        return NativeAdoptionResult(asset.id, obj.id, ticket.expires_at, False)
