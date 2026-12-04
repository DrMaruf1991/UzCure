"""The registry video under clinical review, as a managed object -- never a raw alias.

P3 queue/review projection root (2026-10-08): the review queue projected each
registry row's stored address as both source and playback
(host app/services/registry_video_review.py ``queue_item``), so an authenticated
reviewer received the public static alias, playable with no source authority.

The reviewer's player now reads the row's admitted managed object through the
verified clinic catalogue principal (catalogue_permissions), with current
storage/commercial/redistribution rights for clinic-scope use, re-admitted for
every chunk (native_media_delivery). Each refusal is explicit:

* ``storage_unavailable``   -- no admitted managed object holds this row's video;
* ``review_identity_changed`` -- the object is not exactly the file under review
                                 (bytes or source address differ);
* ``source_authority_unavailable`` -- current rights for this clinic are absent.

Watching is not a review: the clinical decision stays an explicit Doctor action
on the review route. No grant, review or clinical decision is created here.

REGISTRATION (the controlled catalogue unit of work). Nothing else ever links a
registry row to a managed object, so without it no reviewer could watch and no
worker could adopt. ``admit_catalogue_registration`` evaluates current
storage/commercial rights for the row's exact recorded resource and measured
bytes under the verified clinic principal and ends; ``stage_catalogue_object``
copies the server-owned file outside any transaction, verifying the measured
digest; ``register_catalogue_object`` re-admits under the dataset lock, locks
the registry row, inserts the object as the actual actor (RLS
native_identity_catalogue_insert) and links it, in one SAVEPOINT the caller
commits. With no current grant it refuses with ``source_authority_unavailable``;
it never creates or assumes a grant.

SCOPE (2026-10-08). ``exercise_library`` is one GLOBAL row per exercise; the
object a licence produces takes the licensed resource's scope. The global column
``video_managed_object_id`` therefore names only a PUBLIC object (clinic_id
NULL); a clinic-scoped object is that clinic's own registration
(exercise_media_registrations, keyed exercise_id + clinic_id). Every reader
resolves through ``registered_object_id``: own clinic-scoped object, else the
public one, else ``storage_unavailable``. One clinic's licence never decides
another clinic's availability.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from app.features.plan_generation.domain.source_permissions import PermissionRequest, UsageContext
from app.features.plan_generation.infrastructure.catalogue_permissions import (
    CatalogueSourcePermissions,
    NativeObjectUnavailable,
)
from app.features.plan_generation.infrastructure.media_permissions import CONTENT, canonical_source
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

STORAGE_UNAVAILABLE = "storage_unavailable"
ALREADY_REGISTERED = "already_registered"
CONTENT_UNMEASURED = "content_unmeasured"
REVIEW_IDENTITY_CHANGED = "review_identity_changed"
SOURCE_AUTHORITY_UNAVAILABLE = "source_authority_unavailable"


class CatalogueMediaUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def review_playback_path(exercise_id: str) -> str:
    """The managed review playback endpoint (authority is evaluated on every request)."""
    return f"/api/registry/video-reviews/{exercise_id}/content"


def review_playback_descriptor(db, *, row, clinic_id):
    """The verified descriptor the clinic reviewer may stream now, or the exact refusal.

    ``row`` is the registry row the reviewer opened (the caller reads it under
    its own route guard). The caller completes this transaction before any IO.
    """
    if not row.video_url:
        raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE)
    permissions = CatalogueSourcePermissions(db)
    try:
        identity = permissions.resolve_registered_object(row.exercise_id, clinic_id=clinic_id)
    except (NativeObjectUnavailable, ValueError) as exc:
        raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE) from exc
    except PermissionAuthorityError as exc:
        # Not a verified, active clinic reviewer: an authority refusal, not missing storage.
        raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
    try:
        _, source_digest = canonical_source(row.video_url)
    except ValueError as exc:  # an address the importer refuses (MediaImportError) is not this object's source
        raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED) from exc
    if identity.content_sha256 != row.video_content_sha256 or identity.source_uri_sha256 != source_digest:
        raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED)
    try:
        resource = permissions.resolve_resource(
            identity.resource_id, clinic_id=clinic_id, source_uri_sha256=identity.source_uri_sha256
        )
        if resource.resource_version != identity.resource_version or resource.content_sha256 not in (
            None, identity.content_sha256,
        ):
            raise PermissionAuthorityError("Native object and permission resource differ")
        request = PermissionRequest(
            **resource.model_dump(exclude={"context", "content_sha256"}),
            context=UsageContext(clinic_id=clinic_id), content_sha256=identity.content_sha256,
            actions=CONTENT, use_scope="clinic",
        )
        permissions.evaluate_use(request)
    except (PermissionAuthorityError, ValueError) as exc:
        raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
    return identity.descriptor


_CONTENT_TYPES = {".mp4": "video/mp4", ".webm": "video/webm"}


def _storage_actions():
    from app.features.plan_generation.domain.source_permissions import PermissionAction

    # Keeping a private copy is storage of the source's bytes for commercial use;
    # every later use (plan preview, patient playback) re-admits its own actions.
    return frozenset({PermissionAction.STORAGE, PermissionAction.COMMERCIAL_USE})


@dataclass(frozen=True)
class CatalogueRegistrationTicket:
    """Server-only admission snapshot; revalidated at registration, never a capability."""

    exercise_id: str
    video_url: str
    source_uri_sha256: str
    content_sha256: str
    request: PermissionRequest
    clinic_id: int


def admit_catalogue_registration(db, *, row, clinic_id) -> CatalogueRegistrationTicket:
    """Current rights to keep a private copy of exactly this row's measured bytes.

    ``already_registered`` only when THIS clinic already resolves an object (its
    own registration or the public one); another clinic's registration is not it.
    """
    permissions = CatalogueSourcePermissions(db)
    try:
        registered = permissions.registered_object_for(row.exercise_id, clinic_id=clinic_id)
    except (PermissionAuthorityError, ValueError) as exc:
        raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
    if registered:
        raise CatalogueMediaUnavailable(ALREADY_REGISTERED)
    if not row.video_url or not row.video_content_sha256:
        raise CatalogueMediaUnavailable(CONTENT_UNMEASURED)
    try:
        _, source_digest = canonical_source(row.video_url)
    except ValueError as exc:
        raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED) from exc
    try:
        resource = permissions.resolve_resource(None, clinic_id=clinic_id, source_uri_sha256=source_digest)
        if resource.content_sha256 not in (None, row.video_content_sha256):
            raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED)
        request = PermissionRequest(
            **resource.model_dump(exclude={"context", "content_sha256"}),
            context=UsageContext(clinic_id=clinic_id), content_sha256=row.video_content_sha256,
            actions=_storage_actions(), use_scope="clinic",
        )
        permissions.evaluate_use(request)
    except (PermissionAuthorityError, ValueError) as exc:
        raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
    return CatalogueRegistrationTicket(row.exercise_id, row.video_url, source_digest,
                                       row.video_content_sha256, request, clinic_id)


def stage_catalogue_object(store, ticket: CatalogueRegistrationTicket, source_relative_path: str):
    """Copy the server-owned file into private storage; filesystem only, no transaction.

    ``source_relative_path`` is the host's mapping of the registry address onto
    the private media mount (never a client value). The measured digest must match.
    """
    import os

    from app.core.managed_media_storage import MediaStorageError

    relative = PurePosixPath(source_relative_path)
    content_type = _CONTENT_TYPES.get(relative.suffix.lower())
    if content_type is None or relative.is_absolute() or ".." in relative.parts:
        raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE)
    try:
        size = os.stat(store.source_root / relative, follow_symlinks=False).st_size
        return store.stage_local(str(relative), expected_sha256=ticket.content_sha256,
                                 expected_size=size, content_type=content_type)
    except (OSError, MediaStorageError) as exc:
        raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE) from exc


def register_catalogue_object(db, *, ticket: CatalogueRegistrationTicket, descriptor) -> tuple[str, bool]:
    """Re-admit, then insert and link the object in one SAVEPOINT; the caller commits.

    Returns (object_id, created). A row this clinic already resolves returns that
    object and the staged copy is left as an unreferenced private orphan for
    explicit reconciliation (never deleted here: a concurrent commit may
    reference it). A public object is linked on the global row; a clinic-scoped
    object is recorded as this clinic's own registration, never on the global row.
    """
    from app.models.exercise_library import ExerciseLibrary

    permissions = CatalogueSourcePermissions(db)
    with db.begin_nested():
        try:
            # Dataset barrier before the registry row lock (adoption's order).
            permissions.evaluate_use(ticket.request)
        except (PermissionAuthorityError, ValueError) as exc:
            raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
        row = (
            db.query(ExerciseLibrary)
            .filter(ExerciseLibrary.exercise_id == ticket.exercise_id)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if row is None or not row.is_active:
            raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE)
        if row.video_url != ticket.video_url or row.video_content_sha256 != ticket.content_sha256:
            raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED)
        try:
            current = permissions.registered_object_for(row.exercise_id, clinic_id=ticket.clinic_id)
            if current:
                return current, False
            obj, created = permissions.register_native_object(descriptor, ticket.request,
                                                              clinic_id=ticket.clinic_id)
            if obj.clinic_id is None:
                if row.video_managed_object_id not in (None, obj.id):
                    raise PermissionAuthorityError("The registry row already names another public object")
                row.video_managed_object_id = obj.id
            else:
                permissions.record_clinic_registration(row.exercise_id, obj, clinic_id=ticket.clinic_id)
        except (PermissionAuthorityError, ValueError) as exc:
            raise CatalogueMediaUnavailable(SOURCE_AUTHORITY_UNAVAILABLE) from exc
        db.flush()
        return obj.id, created
