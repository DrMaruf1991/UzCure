"""Clinic catalogue review authority, distinct from patient/job source usage.

Only trusted server callers construct requests/actions and supply measured
identity. Clinical review, local storage and a resource selector confer no
rights. The existing repository/evaluator remains the single grant authority.
Every call releases its SELECT principal; callers own transaction completion
and must complete it before filesystem/network IO. No usage receipt is invented.
"""

from contextlib import contextmanager

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy import or_

from app.api.deps import ensure_verified_doctor
from app.api.deps.tenant import get_active_doctor_membership
from app.db.rls_session import get_current_clinic
from app.features.plan_generation.domain.source_permissions import Digest, GrantScope, PermissionRequest
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError, SourcePermissionRepository, registered_object_id,
)
from app.models.clinic import Clinic
from app.models.doctor import Doctor
from app.models.source_permission import SourcePermissionResource as Resource

CATALOGUE_SETTING = "app.source_permission_catalogue"
_CLINICAL_FIELDS = ("patient_id", "job_id", "plan_revision", "exercise_fingerprint")


class NativeObjectUnavailable(PermissionAuthorityError):
    """No managed object with this identity is visible to the verified clinic reviewer."""


class CatalogueSourcePermissions:
    def __init__(self, db, *, clock=None):
        self.db = db
        self._repo = SourcePermissionRepository(db, clock=clock)

    def _clear(self):
        """Reset the principal settings, never masking the failure being propagated.

        Measured on PostgreSQL (2026-10-08): when an RLS refusal (42501) ended
        the registration SAVEPOINT, this reset in a ``finally`` raised
        "Can't operate on closed transaction" and replaced the refusal, so a
        refused registration surfaced as an unrelated SQLAlchemy error. The
        settings are transaction-local (set_config(..., true)) and end with the
        transaction that failed; the original error is what the caller sees.
        """
        import sys

        from sqlalchemy.exc import InvalidRequestError

        propagating = sys.exc_info()[1]
        try:
            self._repo._setting(CATALOGUE_SETTING, "")
            self._repo._clear_identity()
        except InvalidRequestError:
            if propagating is None:
                raise

    @contextmanager
    def _principal(self, clinic_id):
        self._clear()
        try:
            if type(clinic_id) is not int or clinic_id <= 0 or get_current_clinic() != clinic_id:
                raise PermissionAuthorityError("Actual catalogue clinic required")
            actor = self._repo._actor()
            if actor.role != "doctor":
                raise PermissionAuthorityError("Verified catalogue clinician required")
            # Refresh an already-loaded profile before applying the canonical
            # guard: ORM identity-map state must not extend withdrawn approval.
            self.db.query(Doctor).filter(Doctor.user_id == actor.id).populate_existing().first()
            try:
                ensure_verified_doctor(actor, self.db)
            except HTTPException as exc:
                raise PermissionAuthorityError("Verified catalogue clinician required") from exc
            clinic = self.db.query(Clinic.id).filter(Clinic.id == clinic_id, Clinic.is_active.is_(True)).first()
            member = get_active_doctor_membership(self.db, actor.id, clinic_id)
            if member is not None:
                self.db.refresh(member)
            if (clinic is None or member is None or member.status != "active"
                    or member.left_at is not None or member.clinic_id != clinic_id
                    or member.doctor_user_id != actor.id):
                raise PermissionAuthorityError("Active catalogue clinic membership required")
            self._repo._setting("app.source_permission_clinic", clinic_id)
            self._repo._setting(CATALOGUE_SETTING, "read")
            yield
        finally:
            self._clear()

    def resolve_resource(self, resource_id, *, clinic_id, source_uri_sha256):
        """Resolve one recorded selector; callers must still admit exact actions."""
        with self._principal(clinic_id):
            digest = TypeAdapter(Digest).validate_python(source_uri_sha256)
            query = self.db.query(Resource).filter(
                Resource.source_uri_sha256 == digest,
                Resource.resource_id.isnot(None), Resource.resource_version.isnot(None),
                or_(Resource.clinic_id.is_(None), Resource.clinic_id == clinic_id),
            ).populate_existing()
            if resource_id is not None:
                query = query.filter(Resource.id == resource_id)
            rows = query.limit(2).all()
            if len(rows) != 1:
                raise PermissionAuthorityError("An unambiguous catalogue resource is required")
            return GrantScope(**{key:getattr(rows[0], key) for key in (
                "source_id", "dataset_id", "resource_id", "resource_version",
                "source_uri_sha256", "content_sha256",
            )})

    def library_objects(self, exercise_ids, *, clinic_id, include_identity=False):
        """The object each registry row resolves for this verified clinic catalogue
        principal, through the one scope rule (``registered_object_id``, the rule plan
        delivery uses), and every PUBLIC managed object (RLS native_identity_read).

        The library readiness invariant and its identity audit read objects here and
        nowhere else. managed_media_objects admits no generic or administrative read:
        app.bypass_rls is not part of its policy, so a reader without a catalogue,
        consumer or recipient principal sees no object at all. Measured on a clone of
        live staging (2026-10-12): 959 public objects, 959 registry rows linked with
        matching sha256, and a bypass reader saw 0 objects, so readiness reported 0
        of 959 resolvable and the duplicate/orphan audit ran over an empty set.

        Returns ``(resolved, objects)``: ``{exercise_id: (object_id, content_sha256)}``
        and the public ``[(object_id, content_sha256)]``. With include_identity,
        append the registration identity (scope, resource, version, source URI,
        content) and whether its metadata matches the permission resource;
        a third mapping carries public edges resolved by the same scope owner,
        including those shadowed by this clinic's registration.
        Resolved digests are returned only for the row's exact recorded source.
        Equal bytes across different resources are not duplicate
        registrations. Identity only, never rights.
        """
        from app.models.managed_media_object import ManagedMediaObject
        from app.models.exercise_library import ExerciseLibrary
        from app.features.plan_generation.infrastructure.media_permissions import canonical_source

        with self._principal(clinic_id):
            objects = self.db.query(ManagedMediaObject).filter(
                ManagedMediaObject.clinic_id.is_(None),
            ).order_by(ManagedMediaObject.id).all()
            resolved = {}
            public = {}
            for exercise_id in exercise_ids:
                object_id = registered_object_id(self.db, exercise_id, clinic_id)
                if object_id:
                    resolved[exercise_id] = object_id
                if include_identity:
                    public_id = registered_object_id(self.db, exercise_id, clinic_id, public_only=True)
                    if public_id:
                        public[exercise_id] = public_id
            selected = {o.id: o for o in self.db.query(ManagedMediaObject).filter(
                ManagedMediaObject.id.in_(set(resolved.values())),
            ).all()} if resolved else {}
            inventory = {o.id: o for o in objects} | selected
            resources = {r.id: r for r in self.db.query(Resource).filter(
                Resource.id.in_({o.permission_resource_id for o in inventory.values()})).all()} if inventory else {}
            coherent = {}
            for object_id, obj in inventory.items():
                resource = resources.get(obj.permission_resource_id)
                coherent[object_id] = resource is not None and (
                    obj.scope_key == resource.scope_key
                    and obj.clinic_id == resource.clinic_id
                    and obj.resource_version == resource.resource_version
                    and obj.source_uri_sha256 == resource.source_uri_sha256
                    and resource.content_sha256 in (None, obj.content_sha256))
            rows = {r.exercise_id: r for r in self.db.query(ExerciseLibrary).filter(
                ExerciseLibrary.exercise_id.in_(resolved)).all()} if resolved else {}
            digests = {}
            for exercise_id, object_id in resolved.items():
                obj, row = selected.get(object_id), rows.get(exercise_id)
                if obj is None or row is None or not coherent.get(object_id):
                    continue
                try:
                    _, source_digest = canonical_source(row.video_url)
                except (TypeError, ValueError):
                    continue
                if obj.source_uri_sha256 == source_digest and obj.content_sha256 == row.video_content_sha256:
                    digests[exercise_id] = obj.content_sha256
        result = ({e: (o, digests.get(e)) for e, o in resolved.items()},
                [(o.id, o.content_sha256, (
                    o.scope_key, o.permission_resource_id, o.resource_version,
                    o.source_uri_sha256, o.content_sha256,
                ), coherent[o.id]) if include_identity else (o.id, o.content_sha256) for o in objects])
        return (*result, public) if include_identity else result

    def resolve_native_object(self, object_id, *, clinic_id):
        """Immutable metadata of one managed object visible to this clinic's reviewer.

        The read runs under the verified catalogue principal (the native RLS read
        policy admits exactly that marker); it returns identity only, never rights.
        """
        from app.features.plan_generation.infrastructure.source_permission_repo import NativeObjectIdentity
        from app.models.managed_media_object import ManagedMediaObject

        if not isinstance(object_id, str) or not object_id:
            raise PermissionAuthorityError("Exact managed object selector required")
        with self._principal(clinic_id):
            obj = self.db.query(ManagedMediaObject).filter(
                ManagedMediaObject.id == object_id,
                or_(ManagedMediaObject.clinic_id.is_(None), ManagedMediaObject.clinic_id == clinic_id),
            ).populate_existing().one_or_none()
            if obj is None:
                raise NativeObjectUnavailable("Managed native object unavailable")
            return NativeObjectIdentity(
                object_id=obj.id, resource_id=obj.permission_resource_id,
                resource_version=obj.resource_version, source_uri_sha256=obj.source_uri_sha256,
                content_sha256=obj.content_sha256, content_size=obj.content_size,
                content_type=obj.content_type, descriptor=obj.to_descriptor(),
            )

    def registered_object_for(self, exercise_id, *, clinic_id):
        """The object id this clinic resolves for a registry row, or None (``registered_object_id``)."""
        with self._principal(clinic_id):
            return registered_object_id(self.db, exercise_id, clinic_id)

    def resolve_registered_object(self, exercise_id, *, clinic_id):
        """Identity of the object this clinic resolves: its own registration, else the public one."""
        object_id = self.registered_object_for(exercise_id, clinic_id=clinic_id)
        if object_id is None:
            raise NativeObjectUnavailable("No managed object is registered for this clinic")
        return self.resolve_native_object(object_id, clinic_id=clinic_id)

    def record_clinic_registration(self, exercise_id, obj, *, clinic_id):
        """Record a clinic-scoped object as this clinic's own registration (RLS insert, v1208).

        Only a clinic-scoped object of exactly this clinic is recorded here; a
        public object belongs on the global registry column instead. The caller
        owns the transaction and has just re-admitted current rights.
        """
        from app.models.exercise_media_registration import ExerciseMediaRegistration

        if obj.clinic_id is None or obj.clinic_id != clinic_id:
            raise PermissionAuthorityError("Only this clinic's own scoped object is a clinic registration")
        with self._principal(clinic_id):
            actor = self._repo._actor()
            registration = ExerciseMediaRegistration(
                exercise_id=exercise_id, clinic_id=clinic_id, managed_object_id=obj.id, created_by=actor.id,
            )
            self.db.add(registration)
            self.db.flush()
            return registration

    def existing_native_object(self, request, *, clinic_id):
        """The descriptor of the managed object that already holds exactly ``request``'s
        record (resource, version, source address) and bytes for this clinic, or None.

        The same identity ``register_native_object`` reuses, read BEFORE any copy so a
        byte-identical object is linked instead of copied again (registration resumed
        after a restore or a lost link). Identity only, never rights: registration still
        re-admits current grants under the dataset lock.
        """
        from app.models.managed_media_object import ManagedMediaObject

        request = PermissionRequest.model_validate(request.model_dump())
        if request.content_sha256 is None:
            return None
        with self._principal(clinic_id):
            obj = self.db.query(ManagedMediaObject).join(
                Resource, Resource.id == ManagedMediaObject.permission_resource_id,
            ).filter(
                Resource.source_id == request.source_id, Resource.dataset_id == request.dataset_id,
                Resource.resource_id == request.resource_id,
                Resource.resource_version == request.resource_version,
                Resource.source_uri_sha256 == request.source_uri_sha256,
                or_(Resource.clinic_id.is_(None), Resource.clinic_id == clinic_id),
                ManagedMediaObject.resource_version == request.resource_version,
                ManagedMediaObject.content_sha256 == request.content_sha256,
                or_(ManagedMediaObject.clinic_id.is_(None), ManagedMediaObject.clinic_id == clinic_id),
            ).order_by(ManagedMediaObject.created_at, ManagedMediaObject.id).populate_existing().first()
            return None if obj is None else obj.to_descriptor()

    def register_native_object(self, descriptor, request, *, clinic_id):
        """Insert the managed object for exactly ``request``'s resource and bytes.

        The controlled catalogue registration write (RLS policy
        native_identity_catalogue_insert, v1207): current complete grants are
        re-evaluated under the shared dataset lock and the verified clinic
        principal, the object records the actual actor (never a worker or a
        fabricated identity), and an existing object for the same resource,
        version and bytes is returned instead of a duplicate. Returns
        (object, created). The caller owns the transaction.
        """
        from app.models.managed_media_object import ManagedMediaObject

        self._clear()
        try:
            request = PermissionRequest.model_validate(request.model_dump())
            if (request.use_scope != "clinic" or request.content_sha256 != descriptor.content_sha256
                    or any(getattr(request.context, name) is not None for name in _CLINICAL_FIELDS)):
                raise PermissionAuthorityError("Catalogue registration requires exact clinic-only bytes")
            self._repo._lock_dataset(request.source_id, request.dataset_id)
            with self._principal(clinic_id):
                actor = self._repo._actor()
                self._repo._current_decision(request)
                resource = self.db.query(Resource).filter(
                    Resource.source_id == request.source_id, Resource.dataset_id == request.dataset_id,
                    Resource.resource_id == request.resource_id,
                    Resource.resource_version == request.resource_version,
                    Resource.source_uri_sha256 == request.source_uri_sha256,
                    or_(Resource.clinic_id.is_(None), Resource.clinic_id == clinic_id),
                ).populate_existing().one_or_none()
                if resource is None:
                    raise PermissionAuthorityError("Exact catalogue resource unavailable")
                existing = self.db.query(ManagedMediaObject).filter(
                    ManagedMediaObject.permission_resource_id == resource.id,
                    ManagedMediaObject.resource_version == resource.resource_version,
                    ManagedMediaObject.content_sha256 == descriptor.content_sha256,
                    ManagedMediaObject.content_size == descriptor.content_size,
                ).populate_existing().first()
                if existing is not None:
                    return existing, False
                obj = ManagedMediaObject.from_descriptor(descriptor, resource, created_by=actor.id)
                self.db.add(obj)
                self.db.flush()
                return obj, True
        finally:
            self._clear()

    def evaluate_use(self, request):
        """Read current complete source/resource grants under the shared lock.

        The server chooses the operation's actions and actual processing/
        attribution context. No default regions, fulfilled obligations or rights
        are invented here. An allowed result is current admission, not a durable
        receipt or permission to skip a later revocation/expiry checkpoint.
        """
        self._clear()
        try:
            request = PermissionRequest.model_validate(request.model_dump())
            if request.use_scope != "clinic" or any(
                getattr(request.context, name) is not None for name in _CLINICAL_FIELDS
            ):
                raise PermissionAuthorityError("Catalogue use requires clinic-only context")
            # Same dataset advisory barrier as issue/revoke and worker usage.
            # No permission-table SELECT precedes this lock in evaluation.
            self._repo._lock_dataset(request.source_id, request.dataset_id)
            with self._principal(request.context.clinic_id):
                return self._repo._current_decision(request)
        finally:
            self._clear()
