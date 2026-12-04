"""Protected durable permission repository. Callers own the transaction.

No network may run while these locks are held. Only this server boundary turns
stored control-plane decisions into evaluator snapshots; HTTP input is not an
actor or a snapshot. No runtime retrieval/media consumer is wired here yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
import hashlib
import json
import re
import sys
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, TypeAdapter
from sqlalchemy import and_, or_, text
from app.db.rls_session import get_current_clinic, get_current_user
from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    AuthorityEvidence,
    Contract,
    Digest,
    GrantScope,
    OWNER,
    PermissionGrant,
    PermissionObligations,
    PermissionRequest,
    Text,
    UsageContext,
    evaluate_permission,
)
from app.features.plan_generation.jobs.identity import HEARTBEAT_STALE_SECONDS, get_worker_id
from app.models.patient import Patient
from app.models.plan_generation_job import PlanGenerationJob as Job
from app.models.user import User
from app.models.source_permission import (
    SourcePermissionResource as Resource,
    SourcePermissionGrant as Grant,
    SourcePermissionRevision as Revision,
    SourcePermissionEvent as Event,
    SourcePermissionUsage as Usage,
    SourcePermissionDependency as Dependency,
)


_DIAGNOSTIC_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}$")
# A grant's record identity below its dataset (domain.source_permissions._matches).
_IDENTITY_COLUMNS = ("resource_id", "resource_version", "source_uri_sha256", "content_sha256")
_UNREAD = object()


def diagnostic_codes(values) -> tuple[str, ...]:
    """Machine codes only: anything else is dropped, never echoed."""
    if isinstance(values, str):
        values = (values,)
    try:
        return tuple(v for v in values if isinstance(v, str) and _DIAGNOSTIC_CODE.fullmatch(v))
    except TypeError:
        return ()


class PermissionAuthorityError(PermissionError):
    """A refused source or media authority.

    `permission_diagnostic` is the exact, NON-SECRET reason an operator needs to
    repair the hold: the evaluator's reason codes, the source/dataset identity
    and the code location that refused (module.function). Codes and names only,
    never request content, so it may be logged and stored on the job's wait
    event. The message stays out of ordinary logs (worker._cause_chain).
    Staging 05d9d0e9 (2026-10-09) was held SOURCE_PERMISSION_REQUIRED with only
    `error_type` logged: no operator could tell which permission was missing.
    """

    def __init__(self, *args, reasons=(), source=None):
        super().__init__(*args)
        frame = sys._getframe(1)
        module = str(frame.f_globals.get("__name__", "")).rsplit(".", 1)[-1]
        self.permission_diagnostic = {
            "refused_at": next(iter(diagnostic_codes(f"{module}.{frame.f_code.co_name}")), "unknown"),
            "reasons": diagnostic_codes(reasons),
            "source": next(iter(diagnostic_codes(source or ())), None),
        }


class SourceUseRefused(PermissionAuthorityError):
    """The source's own reviewed grant decision refused this use (no active
    grant, an expired, revoked or narrower one): `_current_decision`.

    Distinct from every other PermissionAuthorityError (a lost worker claim, a
    missing server-owned context, a lineage or identity defect), which are
    whole-job authority failures. Only this one names a SOURCE that is not
    authorized, so only this one may be degraded around by a consumer that can
    do without the source: external evidence retrieval records it as an
    explicit, clinician-acknowledged evidence gap (application/evidence_gaps)
    and the plan is generated from what IS available. A refusal is a decision,
    not an outage: it is never waited out (staging 05d9d0e9, 2026-10-09).
    """


class NoRegisteredObject(PermissionAuthorityError):
    """This clinic resolves no managed object for the registry row (neither its own nor a public one)."""


class PermissionRevisionConflict(ValueError):
    pass


@dataclass(frozen=True)
class NativeObjectIdentity:
    """Immutable managed-object metadata; never a grant or a receipt."""

    object_id: str
    resource_id: str
    resource_version: str
    source_uri_sha256: str
    content_sha256: str
    content_size: int
    content_type: str
    # Immutable storage identity (key, digest, size, chunk manifest) for
    # byte verification outside any transaction; not a permission.
    descriptor: object


def _owner_provenance(grant, row):
    """The owner's authority is honoured only as the deployed manifest recorded it.

    A database session with admin rights can insert revisions (the insert
    policy checks only the actor). So an approval that claims the owner, or a
    dataset rule, must be the migration's own row (no recording user) bound to
    the manifest digest this code ships. An admin may still record the owner's
    grant as revoked; that revision allows nothing.
    """
    owner = grant.authority is not None and grant.authority.basis == "owner_decision"
    if grant.layer == "dataset_rule" and not owner:
        raise PermissionAuthorityError("A dataset rule exists only as the owner's decision")
    if owner and grant.state == "approved":
        # Exactly the owner's shipped manifests: the 2026-10-09 PubMed/openFDA decision
        # and the 2026-10-10 staging-only registry-video decision (owner approved this
        # check directly, 2026-10-10: "I approve the video grant code change"). The video
        # rows exist only where provision_staging_video_rights wrote them (never production).
        from app.features.plan_generation.source_grants import owner_approved, owner_approved_videos
        manifests = {owner_approved.manifest_sha256(), owner_approved_videos.manifest_sha256()}
        if row.recorded_by is not None or row.evidence_sha256 not in manifests:
            raise PermissionAuthorityError("Owner authority does not match the deployed manifest")


class PermissionDraft(Contract):
    layer: Literal["source", "resource"]
    scope: GrantScope
    state: Literal["approved", "pending", "rejected"]
    valid_from: AwareDatetime
    expires_at: AwareDatetime | None = None
    permissions: tuple[ActionPermission, ...]
    obligations: PermissionObligations
    authority_basis: Literal["reviewed_terms", "contract"] | None = None
    evidence_reference: Text | None = None
    evidence_sha256: Digest | None = None
    reason_reference: Text


def registered_object_id(db, exercise_id, clinic_id, *, public_only=False):
    """The managed object ``clinic_id`` resolves for one registry row, or None.

    One identity rule for every reader (catalogue review, worker adoption):
    the clinic's own clinic-scoped registration (exercise_media_registrations),
    else the registry row's global object if, and only if, it is public scope
    (clinic_id NULL). Another clinic's object is never returned. The caller
    holds the RLS context that admits these reads; this grants nothing.
    ``public_only`` measures the public edge independently when a clinic's
    own registration shadows it. It never resolves a clinic-scoped object.
    """
    from app.models.exercise_library import ExerciseLibrary
    from app.models.exercise_media_registration import ExerciseMediaRegistration
    from app.models.managed_media_object import ManagedMediaObject

    if type(clinic_id) is not int or clinic_id <= 0 or not isinstance(exercise_id, str) or not exercise_id:
        raise PermissionAuthorityError("Exact registry row and clinic required")
    if not public_only:
        own = db.query(ExerciseMediaRegistration.managed_object_id).filter(
            ExerciseMediaRegistration.exercise_id == exercise_id,
            ExerciseMediaRegistration.clinic_id == clinic_id,
        ).scalar()
        if own:
            return own
    return db.query(ManagedMediaObject.id).join(
        ExerciseLibrary, ExerciseLibrary.video_managed_object_id == ManagedMediaObject.id,
    ).filter(
        ExerciseLibrary.exercise_id == exercise_id, ManagedMediaObject.clinic_id.is_(None),
    ).scalar()


def _media_identity_boundary(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except (PermissionAuthorityError, PermissionRevisionConflict, ValueError):
            self._clear_identity()
            raise
    return guarded


class SourcePermissionRepository:
    def __init__(self, db, *, clock=None):
        self.db = db
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    @_media_identity_boundary
    def resolve_plan_resource(self, resource_id, context, *, source_uri_sha256,
                              resource_version, worker_attempt=None):
        """Read exact source identity under its actual doctor or worker claim.

        This is metadata resolution, never a grant or usage receipt. The
        dataset is not known until resolution, so this path must not lock the
        job row. Subsequent evaluate/record_usage preserves patient -> dataset
        -> job ordering and fences current rights/revision again before use.
        No filesystem or network access is performed in this transaction.
        """
        self._clear_identity()
        context = UsageContext.model_validate(context.model_dump())
        if not isinstance(resource_id, str):
            raise PermissionAuthorityError("Exact recorded resource selector required")
        try:
            canonical_id = str(UUID(resource_id))
        except ValueError as exc:
            raise PermissionAuthorityError("Exact recorded resource selector required") from exc
        if canonical_id != resource_id:
            raise PermissionAuthorityError("Exact recorded resource selector required")
        digest = TypeAdapter(Digest).validate_python(source_uri_sha256, strict=True)
        version = TypeAdapter(Text).validate_python(resource_version, strict=True)
        self._lock_patient(context.patient_id)
        self._consumer_context(context, worker_attempt, lock=False)
        resource = self.db.query(Resource).filter(
            Resource.id == resource_id, Resource.source_uri_sha256 == digest,
            Resource.resource_version == version, Resource.resource_id.isnot(None),
            or_(Resource.clinic_id.is_(None), Resource.clinic_id == context.clinic_id),
        ).populate_existing().one_or_none()
        if resource is None:
            raise PermissionAuthorityError("Exact source resource unavailable")
        return GrantScope(**{key: getattr(resource, key) for key in (
            "source_id", "dataset_id", "resource_id", "resource_version",
            "source_uri_sha256", "content_sha256",
        )})

    @_media_identity_boundary
    def resolve_plan_registered_object(self, exercise_id, context, *, worker_attempt=None):
        """The object this claim's clinic resolves for a registry row (``registered_object_id``).

        Same fence as ``resolve_plan_native_object``; refuses when the clinic has
        neither its own registration nor a public one.
        """
        self._clear_identity()
        context = UsageContext.model_validate(context.model_dump())
        self._lock_patient(context.patient_id)
        self._consumer_context(context, worker_attempt, lock=False)
        object_id = registered_object_id(self.db, exercise_id, context.clinic_id)
        if object_id is None:
            raise NoRegisteredObject("No managed object is registered for this clinic")
        return self.resolve_plan_native_object(object_id, context, worker_attempt=worker_attempt)

    @_media_identity_boundary
    def resolve_plan_native_object(self, object_id, context, *, worker_attempt=None):
        """Immutable identity of one managed native object, under the actual claim.

        Same fence as ``resolve_plan_resource`` (patient barrier, then the
        current doctor or live worker claim without a job-row lock); returns
        metadata only, never permission. The object's permission resource and
        version are what the caller must then admit for the exact use.
        """
        from app.models.managed_media_object import ManagedMediaObject

        self._clear_identity()
        context = UsageContext.model_validate(context.model_dump())
        if not isinstance(object_id, str):
            raise PermissionAuthorityError("Exact managed object selector required")
        try:
            canonical_id = str(UUID(object_id))
        except ValueError as exc:
            raise PermissionAuthorityError("Exact managed object selector required") from exc
        if canonical_id != object_id:
            raise PermissionAuthorityError("Exact managed object selector required")
        self._lock_patient(context.patient_id)
        self._consumer_context(context, worker_attempt, lock=False)
        obj = self.db.query(ManagedMediaObject).filter(
            ManagedMediaObject.id == object_id,
            or_(ManagedMediaObject.clinic_id.is_(None), ManagedMediaObject.clinic_id == context.clinic_id),
        ).populate_existing().one_or_none()
        if obj is None:
            raise PermissionAuthorityError("Managed native object unavailable")
        return NativeObjectIdentity(
            object_id=obj.id, resource_id=obj.permission_resource_id,
            resource_version=obj.resource_version, source_uri_sha256=obj.source_uri_sha256,
            content_sha256=obj.content_sha256, content_size=obj.content_size,
            content_type=obj.content_type, descriptor=obj.to_descriptor(),
        )

    @_media_identity_boundary
    def resolve_media_resource(self, resource_id, context, *, source_uri_sha256):
        """Resolve an opaque selector under the actual owning clinician.

        The selector is not authority. Callers must subsequently evaluate the
        requested actions and measured source/content identity. Patient scope is
        acquired before the first permission-table read, including cache hits.
        """
        self._bind_media_reader(context)
        query = self.db.query(Resource).filter(
            Resource.source_uri_sha256 == source_uri_sha256,
            Resource.resource_id.isnot(None), Resource.resource_version.isnot(None),
            or_(Resource.clinic_id.is_(None), Resource.clinic_id == context.clinic_id),
        )
        if resource_id is not None:
            query = query.filter(Resource.id == resource_id)
        resources = query.limit(2).all()
        if len(resources) != 1:
            raise PermissionAuthorityError("An unambiguous recorded resource is required")
        resource = resources[0]
        if resource.clinic_id not in (None, context.clinic_id):
            raise PermissionAuthorityError("Permission resource unavailable")
        return GrantScope(
            **{key: getattr(resource, key) for key in (
                "source_id", "dataset_id", "resource_id", "resource_version",
                "source_uri_sha256", "content_sha256",
            )},
        )

    @_media_identity_boundary
    def read_media_receipt(self, *, context, operation_key, recipient_asset_id=None):
        """Read exact server-created media provenance; never issue a new use."""
        if recipient_asset_id is None:
            self._bind_media_reader(context)
        else:
            self._bind_media_recipient(context, recipient_asset_id)
            if operation_key != f"media:{recipient_asset_id}:preview":
                raise PermissionAuthorityError("Exact media receipt required")
        row = self.db.query(Usage).filter_by(
            job_id=context.job_id, patient_id=context.patient_id,
            clinic_id=context.clinic_id, operation_key=operation_key,
        ).one_or_none()
        if row is None:
            raise PermissionAuthorityError("Recorded media permission unavailable")
        request = PermissionRequest.model_validate_json(row.request_snapshot)
        if any(getattr(request.context, k) != getattr(context, k) for k in (
            "clinic_id", "patient_id", "job_id",
        )):
            raise PermissionAuthorityError("Recorded media context is inconsistent")
        return request

    @_media_identity_boundary
    def evaluate_media_use(self, request, *, recipient_asset_id=None):
        """Current clinician admission without a receipt or network operation."""
        self._clear_identity()
        request = PermissionRequest.model_validate(request.model_dump())
        if request.use_scope not in {"plan", "case"} or (
                recipient_asset_id is not None and request.use_scope != "plan"):
            raise PermissionAuthorityError("Exact plan or owning-clinician case context required")
        self._lock_patient(request.context.patient_id)
        self._lock_dataset(request.source_id, request.dataset_id)
        if recipient_asset_id is None:
            self._consumer(request, None)
        else:
            self._bind_media_recipient(request.context, recipient_asset_id)
        return self._current_decision(request)

    @_media_identity_boundary
    def evaluate_plan_use(self, request, *, worker_attempt=None):
        """Current server-owned plan use by its clinician or fenced worker.

        The same authority snapshot/lock order powers media and durable usage;
        retrieval adapters do not carry their own permission logic.
        """
        self._clear_identity()
        request = PermissionRequest.model_validate(request.model_dump())
        if request.use_scope not in {"plan", "case"}:
            raise PermissionAuthorityError("Exact plan or unlinked case context required")
        self._lock_patient(request.context.patient_id)
        self._lock_dataset(request.source_id, request.dataset_id)
        self._consumer(request, worker_attempt)
        return self._current_decision(request)

    def _grant_snapshots(self, request, *more):
        """Every current grant revision that can bear on these requests, in ONE query.

        ROOT PERM-N (2026-10-11). This read every grant of the dataset and then
        one revision query plus validation per grant: the owner's ~970 video
        rights made one decision ~970 queries (measured: SQLite 552 ms, PostgreSQL
        2.0 s per call), on registration, playback and plan evidence alike.

        Which grants can affect a decision is the evaluator's own rule
        (domain.source_permissions._matches): a grant applies only when its
        source and dataset are the request's and each of resource_id,
        resource_version, source_uri_sha256 and content_sha256 is unset
        (dataset-wide) or equal to the request's; clinic scope is public or the
        request's clinic. A grant's scope IS its resource row's immutable
        identity (``issue`` refuses any other, the owner writers build both from
        one scope, and ``_snapshot`` refuses a stored revision that disagrees).
        So this selects, on the resource row, exactly the dataset-wide grants and
        rules plus the grants of these exact records, and never a denial that
        applies: no identity column is narrowed unless every request names a
        value for it, and the evaluator still decides on the full selection. The
        current revision is joined in the same query; a head without it refuses.
        Several requests of one dataset (a batch) share one read.
        """
        requests = (request, *more)
        if any((r.source_id, r.dataset_id, r.context.clinic_id)
               != (request.source_id, request.dataset_id, request.context.clinic_id) for r in requests):
            raise PermissionAuthorityError("One grant snapshot is one dataset and clinic")
        bounds = []
        for name in _IDENTITY_COLUMNS:
            values = {getattr(r, name) for r in requests}
            if None not in values:
                column = getattr(Resource, name)
                bounds.append(or_(column.is_(None), column.in_(sorted(values))))
        rows = (
            self.db.query(Grant, Revision, Resource)
            .join(Resource, Grant.resource_id == Resource.id)
            .outerjoin(Revision, and_(Revision.grant_id == Grant.id, Revision.revision == Grant.current_revision))
            .filter(
                Resource.source_id == request.source_id,
                Resource.dataset_id == request.dataset_id,
                or_(Grant.clinic_id.is_(None), Grant.clinic_id == request.context.clinic_id),
                *bounds,
            ).order_by(Grant.id).populate_existing().all()
        )
        return tuple(self._snapshot(head, row, resource) for head, row, resource in rows)

    def _current_decision(self, request, snapshots=None):
        decision = evaluate_permission(
            request, self._grant_snapshots(request) if snapshots is None else snapshots, now=self._now()
        )
        if decision.state != "allowed":
            raise SourceUseRefused(
                "Source use unavailable: " + ",".join(decision.reasons),
                reasons=decision.reasons,
                source=f"{request.source_id}/{request.dataset_id}",
            )
        return decision

    @_media_identity_boundary
    def recheck_plan_receipt(self, request, *, operation_key, worker_attempt=None):
        """A checkpoint selector must match a real use under the current claim.

        Evaluate first establishes patient -> dataset -> job fencing before
        reading permission history. Caller-provided receipt JSON is no grant.
        """
        decision = self.evaluate_plan_use(request, worker_attempt=worker_attempt)
        row = self.db.query(Usage).filter_by(
            job_id=request.context.job_id, clinic_id=request.context.clinic_id,
            patient_id=request.context.patient_id, operation_key=operation_key,
        ).one_or_none()
        if row is None or row.request_snapshot != _canonical_request(request):
            raise PermissionAuthorityError("Exact recorded source use required")
        return decision

    def _bind_media_reader(self, context):
        """Owning-doctor read principal; recipient playback is a separate mode."""
        self._clear_identity()
        actor = self._actor()
        if actor.role != "doctor" or get_current_clinic() != context.clinic_id:
            raise PermissionAuthorityError("Owning clinician and clinic required")
        self._lock_patient(context.patient_id)
        self._validate_context(context)
        job = self.db.query(Job.doctor_id).filter_by(id=context.job_id).one_or_none()
        if job is None or job.doctor_id != actor.id:
            raise PermissionAuthorityError("Owning clinician required")
        self._setting("app.source_permission_clinic", context.clinic_id)
        self._setting("app.source_permission_job", context.job_id)

    def _bind_media_recipient(self, context, asset_id):
        """Actual clinical recipient, exact published asset, SELECT authority only."""
        from fastapi import HTTPException
        from app.api.deps.patient_access import assert_patient_access
        from app.features.plan_generation.infrastructure.media_service import matches_asset
        from app.models.plan_generation_media import PlanGenerationMedia
        from app.models.rehab_plan import RehabPlan
        from app.models.plan_exercise import PlanExercise

        self._clear_identity()
        actor = self._actor()
        if get_current_clinic() != context.clinic_id:
            raise PermissionAuthorityError("Current recipient clinic required")
        self._lock_patient(context.patient_id)
        self._validate_context(context)
        try:
            assert_patient_access(self.db, actor, context.patient_id, context.clinic_id)
        except HTTPException as exc:
            raise PermissionAuthorityError("Current clinical recipient required") from exc
        if actor.role == "caregiver":
            from app.models.caregiver import CaregiverLink, granted_caregiver_link_filter

            permitted = self.db.query(CaregiverLink.id).filter(
                granted_caregiver_link_filter(
                    caregiver_user_id=actor.id, patient_id=context.patient_id
                ), CaregiverLink.can_view_exercises.is_(True),
            ).first()
            if permitted is None:
                raise PermissionAuthorityError("Exercise viewing permission required")
        if actor.role == "clinic_admin":
            from app.models.doctor_clinic_membership import DoctorClinicMembership

            permitted = self.db.query(DoctorClinicMembership.id).filter_by(
                doctor_user_id=actor.id, clinic_id=context.clinic_id, status="active", left_at=None,
            ).first()
            if permitted is None:
                raise PermissionAuthorityError("Current clinic membership required")
        asset = self.db.query(PlanGenerationMedia).filter_by(
            id=asset_id, job_id=context.job_id, patient_id=context.patient_id,
            clinic_id=context.clinic_id,
        ).one_or_none()
        if asset is None or asset.confirmed_at is None:
            raise PermissionAuthorityError("Published media required")
        published = (
            self.db.query(PlanExercise.video_url)
            .join(RehabPlan, RehabPlan.id == PlanExercise.plan_id)
            .join(Job, Job.plan_id == RehabPlan.id)
            .filter(
                Job.id == context.job_id, RehabPlan.clinic_id == context.clinic_id,
                RehabPlan.patient_id == context.patient_id, RehabPlan.is_approved.is_(True),
                RehabPlan.status.in_(("delivered", "active", "paused", "completed", "expired")),
            ).all()
        )
        if not any(matches_asset(url or "", context.job_id, asset_id) for (url,) in published):
            raise PermissionAuthorityError("Current published media binding required")
        self._setting("app.source_permission_clinic", context.clinic_id)
        self._setting("app.source_permission_job", context.job_id)
        self._setting("app.source_permission_read_asset", asset_id)

    def read_grant(self, grant_id):
        """Current protected admin read; API adapters must choose a safe projection.

        This returns authority evidence internally, never an automatic public
        serialization. No caller-supplied actor or grant snapshot is accepted.
        """
        self._clear_identity()
        self._admin()
        head = self.db.query(Grant).filter_by(id=grant_id).one_or_none()
        if head is None:
            raise PermissionAuthorityError("Permission grant unavailable")
        resource = self._resource(head.resource_id)
        self._lock_dataset(resource.source_id, resource.dataset_id)
        return self._snapshot(self._head(grant_id))

    def create_resource(self, scope: GrantScope, *, public: bool):
        """Register source/catalogue identity; patient scope belongs to grants.

        This table has source/clinic ownership, not patient-document ownership.
        Reject clinical context instead of silently discarding its erasure key.
        Provider identifiers must not contain patient-specific document data.
        """
        self._clear_identity()
        actor = self._admin()
        scope = GrantScope.model_validate(scope.model_dump())
        if any(value is not None for key, value in scope.context.model_dump().items()
               if key != "clinic_id"):
            raise PermissionAuthorityError(
                "Resource registration supports source/clinic ownership only; use clinical grant scope"
            )
        self._validate_context(scope.context)
        if public and any(v is not None for v in scope.context.model_dump().values()):
            raise PermissionAuthorityError("Public resource cannot carry clinical scope")
        if not public and scope.context.clinic_id is None:
            raise PermissionAuthorityError("Private resource requires a clinic")
        self._lock_dataset(scope.source_id, scope.dataset_id)
        resource = Resource(
            id=str(uuid4()),
            scope_key=_scope_key(scope.context.clinic_id),
            clinic_id=scope.context.clinic_id,
            created_by=actor,
            created_at=self._now(),
            **scope.model_dump(exclude={"context"}),
        )
        self.db.add(resource)
        self.db.flush()
        return resource

    def issue(self, resource_id, draft: PermissionDraft, *, grant_id=None, expected_revision=0):
        self._clear_identity()
        actor = self._admin()
        draft = PermissionDraft.model_validate(draft.model_dump())
        self._validate_context(draft.scope.context)
        resource = self._resource(resource_id)
        self._lock_dataset(resource.source_id, resource.dataset_id)
        if any(
            getattr(resource, key) != value
            for key, value in draft.scope.model_dump(exclude={"context"}).items()
        ):
            raise PermissionAuthorityError("Grant does not match immutable resource identity")
        clinic_id = draft.scope.context.clinic_id
        if resource.clinic_id is not None and resource.clinic_id != clinic_id:
            raise PermissionAuthorityError("Private resource cannot change tenant or become public")
        head = None
        if grant_id is not None:
            head = self._head(grant_id)
            previous = self._snapshot(head)
            if (
                head.resource_id != resource.id
                or head.clinic_id != clinic_id
                or previous.scope != draft.scope
                or previous.layer != draft.layer
            ):
                raise PermissionAuthorityError(
                    "A grant revision cannot change its identity or scope"
                )
        if (head.current_revision if head else 0) != expected_revision:
            raise PermissionRevisionConflict("Permission revision has changed")
        now = self._now()
        authority = None
        supplied = (draft.authority_basis, draft.evidence_reference, draft.evidence_sha256)
        if any(supplied):
            if not all(supplied):
                raise PermissionAuthorityError("Authority evidence is incomplete")
            authority = AuthorityEvidence(
                basis=draft.authority_basis,
                evidence_reference=draft.evidence_reference,
                evidence_sha256=draft.evidence_sha256,
                reviewed_by=str(actor),
                reviewed_at=now,
            )
        if draft.state == "approved" and authority is None:
            raise PermissionAuthorityError("Approval requires recorded authority evidence")
        grant = PermissionGrant(
            grant_id=head.id if head else str(uuid4()),
            revision=expected_revision + 1,
            issued_at=now,
            authority=authority,
            **draft.model_dump(
                exclude={
                    "authority_basis",
                    "evidence_reference",
                    "evidence_sha256",
                    "reason_reference",
                }
            ),
        )
        if head is None:
            head = Grant(
                id=grant.grant_id,
                resource_id=resource.id,
                scope_key=_scope_key(clinic_id),
                clinic_id=clinic_id,
                current_revision=grant.revision,
            )
            self.db.add(head)
            self.db.flush()
        else:
            head.current_revision = grant.revision
        self._append(head, grant, actor, "issued", draft.reason_reference, now)
        return grant

    def revoke(self, grant_id, *, expected_revision, reason_reference):
        self._clear_identity()
        actor = self._admin()
        # Acquire the dataset barrier before a head lock on every mutation path.
        head = self.db.query(Grant).filter_by(id=grant_id).one_or_none()
        if head is None:
            raise PermissionAuthorityError("Permission grant unavailable")
        resource = self._resource(head.resource_id)
        self._lock_dataset(resource.source_id, resource.dataset_id)
        head = self._head(grant_id)
        if head.current_revision != expected_revision:
            raise PermissionRevisionConflict("Permission revision has changed")
        previous = self._snapshot(head)
        now = self._now()
        # Original rights reviewer remains original; revoking actor is in the event.
        grant = PermissionGrant.model_validate(
            previous.model_dump()
            | {
                "revision": expected_revision + 1,
                "state": "revoked",
                "issued_at": now,
            }
        )
        head.current_revision = grant.revision
        self._append(head, grant, actor, "revoked", reason_reference, now)
        return grant

    def evaluate_and_record_plan_uses(self, requests, *, operation_key_for, worker_attempt=None):
        """[(decision, operation key, usage row)] for a batch of uses of ONE plan context.

        S7: per record, the fence (patient, dataset and job locks, consumer claim) and the
        dataset's grant snapshot were taken twice and committed alone (staging: 139-355
        transactions, 20-54 s per job). Inside one transaction they cannot change: the
        patient and dataset locks (which also fence new deny grants) and the job row lock
        are held until commit. So the fence is taken once, each dataset is locked once in
        a stable order and its grants read once, and EVERY request is still evaluated
        against them and recorded under its own key; a refusal raises for the batch.
        `operation_key_for(request, decision)` names each key.
        """
        self._clear_identity()
        requests = [PermissionRequest.model_validate(r.model_dump()) for r in requests]
        if not requests:
            return []
        context = requests[0].context
        if any(r.context != context for r in requests):
            raise PermissionAuthorityError("One batch is one plan context")
        if any(r.use_scope not in {"plan", "case"} for r in requests):
            raise PermissionAuthorityError("This receipt boundary requires an exact plan or unlinked case context")
        self._lock_patient(context.patient_id)
        datasets = sorted({(r.source_id, r.dataset_id) for r in requests},
                          key=lambda d: hashlib.sha256(json.dumps(list(d)).encode()).digest())
        for source_id, dataset_id in datasets:
            self._lock_dataset(source_id, dataset_id)
        actor, worker = self._consumer(requests[0], worker_attempt)
        by_dataset = {}
        for request in requests:
            by_dataset.setdefault((request.source_id, request.dataset_id), []).append(request)
        snapshots = {key: self._grant_snapshots(*batch) for key, batch in by_dataset.items()}
        out = []
        for request in requests:
            key = (request.source_id, request.dataset_id)
            decision = self._current_decision(request, snapshots[key])
            operation_key = operation_key_for(request, decision)
            out.append((decision, operation_key, self._write_usage(
                request, decision, actor, worker, operation_key=operation_key, worker_attempt=worker_attempt,
            )))
        return out

    def record_usage(self, request, *, operation_key, worker_attempt=None):
        _require_operation_key(operation_key)
        request, actor, worker = self._usage_fence(request, worker_attempt)
        decision = self._current_decision(request)
        return self._write_usage(
            request, decision, actor, worker, operation_key=operation_key, worker_attempt=worker_attempt,
        )

    def _usage_fence(self, request, worker_attempt):
        """The receipt boundary's fence: identity cleared, scope checked, patient and
        dataset locked, consumer (owning clinician or live worker claim) verified."""
        self._clear_identity()
        request = PermissionRequest.model_validate(request.model_dump())
        if request.use_scope not in {"plan", "case"}:
            raise PermissionAuthorityError("This receipt boundary requires an exact plan or unlinked case context")
        self._lock_patient(request.context.patient_id)
        self._lock_dataset(request.source_id, request.dataset_id)
        actor, worker = self._consumer(request, worker_attempt)
        return request, actor, worker

    def _write_usage(self, request, decision, actor, worker, *, operation_key, worker_attempt):
        _require_operation_key(operation_key)
        material = _canonical_request(request)
        prior = (
            self.db.query(Usage)
            .filter_by(job_id=request.context.job_id, operation_key=operation_key)
            .one_or_none()
        )
        if prior:
            if (
                prior.request_snapshot != material
                or prior.decision_fingerprint != decision.fingerprint
            ):
                raise PermissionRevisionConflict(
                    "Operation key is bound to another authority snapshot"
                )
            return prior
        row = Usage(
            id=str(uuid4()),
            scope_key=_scope_key(request.context.clinic_id),
            clinic_id=request.context.clinic_id,
            patient_id=request.context.patient_id,
            job_id=request.context.job_id,
            plan_revision=request.context.plan_revision,
            actor_id=actor,
            worker_id=worker,
            worker_attempt=worker_attempt,
            operation_key=operation_key,
            request_snapshot=material,
            decision_fingerprint=decision.fingerprint,
            recorded_at=self._now(),
        )
        self.db.add(row)
        self.db.flush()
        for ref in decision.grant_references:
            self.db.add(
                Dependency(
                    usage_id=row.id,
                    grant_id=ref.grant_id,
                    grant_revision=ref.revision,
                    scope_key=row.scope_key,
                    clinic_id=row.clinic_id,
                    job_id=row.job_id,
                )
            )
        self.db.flush()
        return row

    def _now(self):
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise PermissionAuthorityError("Timezone-aware server time required")
        return now

    def _clear_identity(self):
        # A failed call must not inherit a previously resolved principal in a
        # reused transaction. Generic app.bypass_rls is deliberately untouched.
        if self.db.get_bind().dialect.name == "postgresql":
            self.db.execute(
                text(
                    "SELECT "
                    + ",".join(
                        f"set_config('app.source_permission_{name}', '', true)"
                        for name in ("actor", "clinic", "job", "worker", "attempt", "read_asset", "catalogue")
                    )
                )
            )

    def _setting(self, name, value):
        if self.db.get_bind().dialect.name == "postgresql":
            self.db.execute(
                text("SELECT set_config(:name, :value, true)"), {"name": name, "value": str(value)}
            )

    def _actor(self):
        actor = get_current_user()
        if type(actor) is not int or actor <= 0:
            raise PermissionAuthorityError("Authenticated actor required")
        row = (
            self.db.query(User.id, User.role, User.is_active).filter(User.id == actor).one_or_none()
        )
        if row is None or not row.is_active:
            raise PermissionAuthorityError("Active authenticated actor required")
        self._setting("app.source_permission_actor", actor)
        return row

    def _admin(self):
        actor = self._actor()
        if actor.role != "admin":
            raise PermissionAuthorityError("Platform permission administrator required")
        return actor.id

    def _lock_dataset(self, source_id, dataset_id):
        # This also fences new deny-grant inserts (row locks alone miss phantoms).
        # Hash collisions only serialize unrelated datasets, never weaken isolation.
        digest = hashlib.sha256(json.dumps([source_id, dataset_id]).encode()).digest()
        if self.db.get_bind().dialect.name == "postgresql":
            # A snapshot taken before waiting must not omit a committed denial.
            if self.db.execute(text("SHOW transaction_isolation")).scalar_one() != "read committed":
                raise PermissionAuthorityError("Permission transactions require READ COMMITTED")
            self.db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": int.from_bytes(digest[:8], "big", signed=True)},
            )

    def _resource(self, resource_id):
        resource = self.db.query(Resource).filter_by(id=resource_id).one_or_none()
        if resource is None:
            raise PermissionAuthorityError("Permission resource unavailable")
        return resource

    def _head(self, grant_id):
        head = (
            self.db.query(Grant)
            .filter_by(id=grant_id)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if head is None:
            raise PermissionAuthorityError("Permission grant unavailable")
        return head

    def _snapshot(self, head, row=_UNREAD, resource=None):
        """The validated current grant of ``head``. ``row``: its current revision when the
        caller joined it (None: absent); ``resource``: its resource row, whose identity the
        stored scope must equal (``_grant_snapshots`` selects grants by that identity)."""
        if row is _UNREAD:
            row = (
                self.db.query(Revision)
                .filter_by(grant_id=head.id, revision=head.current_revision)
                .one_or_none()
            )
        if (row is None or row.grant_id != head.id or row.revision != head.current_revision
                or row.scope_key != head.scope_key):
            raise PermissionAuthorityError("Current permission revision unavailable")
        material = dict(row.snapshot)
        if row.authority_basis is not None:
            material["authority"] = dict(
                basis=row.authority_basis,
                evidence_reference=row.evidence_reference,
                evidence_sha256=row.evidence_sha256,
                # The owner's versioned decision has no reviewing user (CHECK
                # ck_permission_revision_reviewer); every other basis names one.
                reviewed_by=OWNER if row.authority_basis == "owner_decision" else str(row.reviewed_by),
                reviewed_at=_stored_time(row.reviewed_at).isoformat(),
            )
        grant = PermissionGrant.model_validate_json(json.dumps(material))
        if (
            grant.grant_id != head.id
            or grant.revision != head.current_revision
            or grant.scope.context.clinic_id != head.clinic_id
            or (resource is not None and (
                resource.id != head.resource_id
                or any(getattr(grant.scope, name) != getattr(resource, name)
                       for name in ("source_id", "dataset_id", *_IDENTITY_COLUMNS))
            ))
        ):
            raise PermissionAuthorityError("Stored permission identity is inconsistent")
        _owner_provenance(grant, row)
        return grant

    def _append(self, head, grant, actor, kind, reason, now):
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Controlled audit reason reference required")
        authority = grant.authority
        self.db.add(
            Revision(
                grant_id=head.id,
                revision=grant.revision,
                scope_key=head.scope_key,
                clinic_id=head.clinic_id,
                snapshot=grant.model_dump(mode="json", exclude={"authority"}),
                authority_basis=authority.basis if authority else None,
                evidence_reference=authority.evidence_reference if authority else None,
                evidence_sha256=authority.evidence_sha256 if authority else None,
                recorded_by=actor,
                reviewed_by=(
                    None if authority and authority.basis == "owner_decision"
                    else int(authority.reviewed_by) if authority else actor
                ),
                reviewed_at=authority.reviewed_at if authority else now,
            )
        )
        self.db.flush()
        self.db.add(
            Event(
                id=str(uuid4()),
                grant_id=head.id,
                revision=grant.revision,
                scope_key=head.scope_key,
                clinic_id=head.clinic_id,
                actor_id=actor,
                recorded_at=now,
                event_kind=kind,
                reason_reference=reason,
            )
        )
        self.db.flush()

    def _validate_context(self, context):
        patient_id = context.patient_id
        if patient_id is None and context.job_id is not None:
            # Resolve outside permission tables, then re-read job identity below
            # after the barrier. Job-only scopes also carry patient information.
            patient_id = self.db.query(Job.patient_id).filter(Job.id == context.job_id).scalar()
        if patient_id is not None:
            self._lock_patient(patient_id)
            patient = (
                self.db.query(Patient.id, Patient.clinic_id, Patient.source_permission_erased_at)
                .filter(Patient.id == patient_id)
                .one_or_none()
            )
            if patient is None or patient.clinic_id != context.clinic_id:
                raise PermissionAuthorityError("Patient and clinic scope differ")
            if patient.source_permission_erased_at is not None:
                raise PermissionAuthorityError("Patient context has been erased")
        if context.job_id is not None:
            job = (
                self.db.query(Job.clinic_id, Job.patient_id, Job.edit_count)
                .filter(Job.id == context.job_id)
                .one_or_none()
            )
            if (
                job is None
                or job.clinic_id != context.clinic_id
                or (context.patient_id is not None and job.patient_id != context.patient_id)
                or (context.plan_revision is not None and job.edit_count != context.plan_revision)
            ):
                raise PermissionAuthorityError("Job and clinical scope differ")

    def _lock_patient(self, patient_id):
        from .permission_patient_scope import lock_permission_patient

        try:
            lock_permission_patient(self.db.connection(), patient_id)
        except ValueError as exc:
            raise PermissionAuthorityError(str(exc)) from exc

    def _consumer(self, request, attempt):
        return self._consumer_context(request.context, attempt)

    def _consumer_context(self, context, attempt, *, lock=True):
        """One claim/clinical fence; only metadata resolution avoids row lock."""
        # Auth is resolved before reading clinical data; no caller-selected actor.
        actor = None
        if attempt is None:
            actor = self._actor()
            if actor.role != "doctor" or get_current_clinic() != context.clinic_id:
                raise PermissionAuthorityError("Owning clinician and clinic required")
        elif type(attempt) is not int or attempt <= 0 or get_current_user() is not None:
            raise PermissionAuthorityError("Worker receipt requires an internal claim context")
        query = (
            self.db.query(
                Job.id,
                Job.doctor_id,
                Job.patient_id,
                Job.clinic_id,
                Job.edit_count,
                Job.status,
                Job.worker_id,
                Job.attempt_count,
                Job.heartbeat_at,
            )
            .filter(Job.id == context.job_id)
        )
        if lock:
            query = query.with_for_update()
        job = query.one_or_none()
        if (
            job is None
            or job.clinic_id != context.clinic_id
            or job.patient_id != context.patient_id
            or job.edit_count != context.plan_revision
        ):
            raise PermissionAuthorityError("Current plan identity required")
        self._validate_context(context)
        worker = None
        if actor is not None:
            if job.doctor_id != actor.id:
                raise PermissionAuthorityError("Owning clinician required")
        else:
            worker = get_worker_id()
            if (
                job.status != "running"
                or job.worker_id != worker
                or job.attempt_count != attempt
                or job.heartbeat_at is None
                or _stored_time(job.heartbeat_at)
                <= self._now() - timedelta(seconds=HEARTBEAT_STALE_SECONDS)
                or _stored_time(job.heartbeat_at) > self._now()
            ):
                raise PermissionAuthorityError("Current live worker claim required")
        self._setting("app.source_permission_clinic", context.clinic_id)
        self._setting("app.source_permission_job", context.job_id)
        self._setting("app.source_permission_worker", worker or "")
        self._setting("app.source_permission_attempt", attempt or "")
        if actor is None:
            self._setting("app.source_permission_actor", "")
        return actor.id if actor else None, worker


def _require_operation_key(operation_key):
    if (
        not isinstance(operation_key, str)
        or not operation_key.strip()
        or len(operation_key) > 100
    ):
        raise ValueError("A bounded stable operation key is required")


def _scope_key(clinic_id):
    return "public" if clinic_id is None else f"clinic:{clinic_id}"


def _stored_time(value):
    # PostgreSQL preserves aware timestamptz; SQLite strips its stored UTC offset.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _canonical_request(request):
    def canonical(value):
        if isinstance(value, dict):
            return {k: canonical(v) for k, v in sorted(value.items())}
        if isinstance(value, (set, frozenset)):
            return sorted(value)
        return value

    return json.dumps(canonical(request.model_dump()), sort_keys=True, separators=(",", ":"))
