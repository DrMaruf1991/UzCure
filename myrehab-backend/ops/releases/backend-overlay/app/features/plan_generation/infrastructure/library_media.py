"""Approved internal library videos: the registration unit of work and the readiness invariant.

ROOT V1 (staging 2026-10-11, read-only): 959 owner-reviewed registry videos,
959 files present in NATIVE_MEDIA_SOURCE_ROOT, 0 managed media objects, 0
registrations. Plan admission (native_plan_media) resolves a reviewed video
only through a registered managed object, so every one of the 959 was refused
NATIVE_MEDIA_STORAGE_UNAVAILABLE and 0 of 24 plan exercises carried a video.
The only writer of those objects was a manual per-environment script that no
deploy ran, and nothing anywhere compared "reviewed" with "resolvable": the
mismatch was visible only as one silent per-plan refusal per exercise.

This module owns both halves of that invariant:

* ``record_library_video`` - ONE unit of work per reviewed registry row:
  current rights for exactly this row's recorded bytes (exercise id, version,
  content sha256) are re-admitted, the private copy is registered as a managed
  object, and the registration's audit row is written, in one transaction. A
  refusal writes nothing. Re-running is ``unchanged``. Rights themselves are
  never created here: they are the deployment owner's recorded decision
  (staging: source_grants/owner_approved_videos, written by
  app/scripts/provision_staging_video_rights.py; production has none and stays
  unaffected).
* ``library_media_readiness`` - the invariant ``reviewed offerable rows ==
  resolvable managed objects``. A mismatch is an operator-visible readiness
  state (and an operator alert), never a silent per-plan refusal. It does not
  block generation: an internal video that is unavailable never blocks a plan
  or an exercise (owner media rule 2).

Functional contracts only: identities, hashes and counts. No clinical content.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

INVARIANT = "reviewed_offerable_library_videos_equal_resolvable_managed_objects"
CONSISTENT = "CONSISTENT"
UNRESOLVABLE = "REVIEWED_VIDEOS_UNRESOLVABLE"
REGISTRATION_CONTRACT = "library_media/1"


def reviewed_library_rows(db: Any) -> list[Any]:
    """Offerable registry rows whose video carries a current recorded content approval."""
    from app.core.registry_media_authority import registry_media_review
    from app.models.exercise_library import ExerciseLibrary

    rows = (
        db.query(ExerciseLibrary)
        .filter(*ExerciseLibrary.offerable(), ExerciseLibrary.video_status == "verified")
        .order_by(ExerciseLibrary.exercise_id)
        .all()
    )
    return [row for row in rows if registry_media_review(row) is not None]


UNMEASURED = "UNMEASURED"
PRINCIPAL_SETTING = "LIBRARY_MEDIA_ACTOR"


class LibraryPrincipalUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def configured_principal(environ: Any = None) -> tuple[int, int] | None:
    """The deployment's library media principal, ``LIBRARY_MEDIA_ACTOR=<doctor user id>:<clinic id>``.

    A verified doctor with an active membership of an active clinic, as the catalogue
    principal check admits it. The value is per deployment (release configuration), never a
    code default. Unset or malformed answers None: nothing is measured under an invented
    identity, and the operator command raises LIBRARY_MEDIA_UNMEASURED
    (app/scripts/library_media.check).
    """
    import os

    value = str((os.environ if environ is None else environ).get(PRINCIPAL_SETTING, "")).strip()
    parts = value.split(":")
    if len(parts) != 2 or not all(p.isdigit() and int(p) > 0 for p in parts):
        return None
    return int(parts[0]), int(parts[1])


def _library_objects(db: Any, principal: tuple[int, int] | None, exercise_ids: list[str],
                     *, include_identity: bool = False) -> tuple:
    """Read the rows' resolved objects and the public objects as the verified catalogue principal.

    ROOT V5 (staging clone of live, 2026-10-12): this read ran under
    app.bypass_rls, which the managed_media_objects policy does not admit, and saw
    0 of 959 registered objects. Objects are read only under a principal that
    policy admits; without one the state is UNMEASURED, never a false count.
    The principal is BOUND by the operator command (app/scripts/library_media.py,
    library_media_principal): the plan-generation package binds a tenant only in
    the worker and the presentation refresh (test_agentG tenant-binding guard).
    """
    from app.db.rls_session import get_current_clinic, get_current_user
    from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

    if principal is None:
        raise LibraryPrincipalUnavailable("no_library_media_principal")
    user_id, clinic_id = principal
    if get_current_user() != user_id or get_current_clinic() != clinic_id:
        raise LibraryPrincipalUnavailable("library_media_principal_not_bound")
    try:
        return CatalogueSourcePermissions(db).library_objects(
            exercise_ids, clinic_id=clinic_id, include_identity=include_identity)
    except PermissionAuthorityError as exc:
        raise LibraryPrincipalUnavailable("library_media_principal_refused") from exc


def library_media_readiness(
    db: Any, *, principal: tuple[int, int] | None = None, alert: bool = True, sample: int = 20,
) -> dict[str, Any]:
    """The invariant's measured state. Read-only; the caller owns the transaction.

    A row is resolvable when the object it resolves for the verified catalogue
    principal (``registered_object_id``, the identity rule plan delivery uses) holds
    exactly its reviewed bytes. The caller binds the principal
    (app/scripts/library_media.py); unbound, the state is UNMEASURED.
    """
    rows = reviewed_library_rows(db)
    unassociated = [row.exercise_id for row in rows if not _approved_association(db, row)]
    result = {
        "invariant": INVARIANT,
        "reviewed_offerable": len(rows),
        # ROOT V4: every reviewed row has its approved exercise+version association.
        "without_approved_association": len(unassociated),
        # Owner media rule 2: an unavailable internal video never blocks a plan.
        "blocks_generation": False,
    }
    try:
        links, _ = _library_objects(db, principal, [row.exercise_id for row in rows])
    except LibraryPrincipalUnavailable as unavailable:
        return {**result, "state": UNMEASURED, "reason": unavailable.reason,
                "resolvable": None, "unresolvable": None, "unresolvable_sample": []}
    missing = [row.exercise_id for row in rows
               if links.get(row.exercise_id, (None, None))[1] != row.video_content_sha256]
    result.update({
        "state": CONSISTENT if not missing else UNRESOLVABLE,
        "resolvable": len(rows) - len(missing),
        "unresolvable": len(missing),
        "unresolvable_sample": missing[:sample],
    })
    if missing and alert:
        from app.features.plan_generation.application.operator_alert import operator_alert

        operator_alert(
            "LIBRARY_MEDIA_UNRESOLVABLE",
            reviewed_offerable=len(rows),
            resolvable=len(rows) - len(missing),
            unresolvable=len(missing),
        )
    return result


def library_media_verification(
    db: Any, *, principal: tuple[int, int] | None = None, sample: int = 20,
) -> dict[str, Any]:
    """Read-only identity audit of the library videos (owner order 2026-10-12).

    The readiness invariant plus the identity counts registration must keep at
    zero: assets sharing one content sha256 (the unique constraint makes it 0;
    measured, not assumed), duplicate permission-bound public registrations,
    approved associations without a matching managed object, and
    managed objects no association reaches. Objects are read only through the
    verified catalogue principal; without one every object count is None
    (UNMEASURED), never a vacuous 0 over an empty view. The caller owns the transaction.
    """
    from collections import Counter

    from sqlalchemy import func

    from app.core.registry_media_authority import registry_media_review
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
    from app.models.exercise_library import ExerciseLibrary
    from app.features.plan_generation.infrastructure.media_permissions import canonical_source

    readiness = library_media_readiness(db, principal=principal, alert=False, sample=sample)
    duplicate_assets = db.query(MediaAsset.content_sha256).group_by(MediaAsset.content_sha256).having(
        func.count(MediaAsset.id) > 1).all()
    associations = db.query(
        ExerciseMediaAssociation.exercise_id, ExerciseMediaAssociation.exercise_version,
        ExerciseMediaAssociation.review_state, ExerciseMediaAssociation.review,
        MediaAsset.content_sha256, MediaAsset.managed_object_id,
    ).join(
        MediaAsset, MediaAsset.id == ExerciseMediaAssociation.asset_id,
    ).order_by(ExerciseMediaAssociation.exercise_id).all()
    result = {
        "state": readiness["state"],
        "reviewed_offerable": readiness["reviewed_offerable"],
        "resolvable": readiness["resolvable"],
        "unresolvable": readiness["unresolvable"],
        "without_approved_association": readiness["without_approved_association"],
        "duplicate_assets": len(duplicate_assets),
    }
    try:
        links, objects, public_links = _library_objects(db, principal, sorted({a[0] for a in associations}), include_identity=True)
    except LibraryPrincipalUnavailable as unavailable:
        return {**result, "reason": unavailable.reason, "public_objects": None, "duplicate_public_objects": None,
                "invalid_public_objects": None,
                "unique_public_contents": None, "shared_public_content_groups": None,
                "associations_without_object": None, "associations_without_object_sample": [],
                "objects_without_association": None, "objects_without_association_sample": []}
    public_hashes = {object_id: sha for object_id, sha, _, coherent in objects if coherent}
    public_sources = {object_id: identity[3] for object_id, _, identity, coherent in objects if coherent}
    registry = {row.exercise_id: row for row in db.query(ExerciseLibrary).filter(
        ExerciseLibrary.exercise_id.in_(links)).all()}
    reached, without_object = set(), []
    for exercise_id, _version, review_state, assoc_review, sha, canonical_id in associations:
        # The asset's retained copy is one edge. Shared bytes also have separate
        # exercise/permission registrations; neither a matching name nor a
        # matching hash alone establishes that association. Current authority is
        # the row's recorded content review (same rule as validate_source and
        # _approved_association), never the row's revision counter.
        canonical = canonical_id if public_hashes.get(canonical_id) == sha else None
        if canonical:
            reached.add(canonical)
        row = registry.get(exercise_id)
        offerable = bool(row is not None and row.is_active and row.approval_status == "approved")
        current_review = registry_media_review(row) if offerable else None
        current = (
            review_state == "approved"
            and current_review is not None
            and assoc_review == current_review
            and current_review.get("content_sha256") == sha
        )
        object_id, digest = links.get(exercise_id, (None, None)) if current else (None, None)
        if object_id and digest == sha:
            reached.add(object_id)
        if review_state == "approved" and not canonical and not (object_id and digest == sha):
            without_object.append(exercise_id)
        # A clinic registration can shadow the public one. Its current public
        # registry edge remains reachable and is audited independently.
        public_id = public_links.get(exercise_id) if current else None
        try:
            source_digest = canonical_source(row.video_url)[1] if current else None
        except (TypeError, ValueError):
            source_digest = None
        if public_id and public_hashes.get(public_id) == sha and public_sources.get(public_id) == source_digest:
            reached.add(public_id)
    orphans = [object_id for object_id, _, _, _ in objects if object_id not in reached]
    duplicates = [identity for identity, n in Counter(identity for _, _, identity, _ in objects).items() if n > 1]
    contents = Counter(sha for _, sha, _, _ in objects)
    return {**result, "public_objects": len(objects), "duplicate_public_objects": len(duplicates),
            "invalid_public_objects": sum(not coherent for _, _, _, coherent in objects),
            "unique_public_contents": len(contents), "shared_public_content_groups": sum(n > 1 for n in contents.values()),
            "associations_without_object": len(without_object),
            "associations_without_object_sample": without_object[:sample],
            "objects_without_association": len(orphans), "objects_without_association_sample": orphans[:sample]}


def association_state(row: Any) -> tuple[str, dict | None]:
    """The association's review state: the row's recorded decision about its CURRENT content."""
    from app.core.registry_media_authority import current_content_decision

    decision = current_content_decision(row)
    if decision is None:
        review = getattr(row, "video_content_review", None)
        return "pending", review if isinstance(review, dict) else None
    return str(decision["status"]), decision


def record_association(db: Any, row: Any, *, object_id: str | None = None) -> Any:
    """Upsert the row's asset (by content sha256) and its exercise+version association (ROOT V4).

    One asset per content; one association per (exercise, version, asset). A
    registered PUBLIC object of exactly these bytes becomes the asset's private
    copy. Nothing is inferred from a name. The caller owns the transaction.
    """
    from datetime import datetime, timezone

    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset, asset_id_for

    sha = getattr(row, "video_content_sha256", None)
    if not isinstance(sha, str) or len(sha) != 64:
        return None
    asset = db.query(MediaAsset).filter(MediaAsset.content_sha256 == sha).one_or_none()
    if asset is None:
        url = str(getattr(row, "video_url", "") or "").lower().split("?", 1)[0]
        asset = MediaAsset(
            id=asset_id_for(sha), content_sha256=sha, origin="registry_library",
            content_type="video/webm" if url.endswith(".webm") else "video/mp4" if url.endswith(".mp4") else None,
        )
        db.add(asset)
        db.flush()
    if object_id and asset.managed_object_id is None:
        asset.managed_object_id = object_id
    version = int(getattr(row, "version", None) or 1)
    association = db.query(ExerciseMediaAssociation).filter(
        ExerciseMediaAssociation.exercise_id == row.exercise_id,
        ExerciseMediaAssociation.exercise_version == version,
        ExerciseMediaAssociation.asset_id == asset.id,
    ).one_or_none()
    state, review = association_state(row)
    reviewed_at = None
    if state != "pending" and review:
        try:
            reviewed_at = datetime.fromisoformat(str(review.get("reviewed_at")).replace("Z", "+00:00"))
        except ValueError:
            reviewed_at = None
    if association is None:
        association = ExerciseMediaAssociation(
            exercise_id=row.exercise_id, exercise_version=version, asset_id=asset.id,
            review_state=state, review=review, reviewed_at=reviewed_at, created_at=datetime.now(timezone.utc),
        )
        db.add(association)
    elif association.review_state != state or association.review != review:
        association.review_state, association.review, association.reviewed_at = state, review, reviewed_at
    db.flush()
    return association


def _approved_association(db: Any, row: Any) -> bool:
    """An approved association carrying the row's CURRENT recorded review, for its current bytes.

    The same rule catalogue admission applies (catalogue_candidate_admission.validate_source):
    the recorded content review, never the row's revision counter.
    """
    from app.core.registry_media_authority import registry_media_review
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    review = registry_media_review(row)
    if review is None:
        return False
    recorded = db.query(ExerciseMediaAssociation.review).join(
        MediaAsset, MediaAsset.id == ExerciseMediaAssociation.asset_id,
    ).filter(
        ExerciseMediaAssociation.exercise_id == row.exercise_id,
        ExerciseMediaAssociation.review_state == "approved",
        MediaAsset.content_sha256 == row.video_content_sha256,
    ).all()
    return any(item.review == review for item in recorded)


@dataclass
class Outcome:
    exercise_id: str
    result: str  # registered | reused | reconciled | would_register | would_reconcile | unchanged | refused
    reason: str | None = None


def _reconcile_registered_association(db: Any, *, row: Any, clinic_id: int, actor_id: int,
                                    apply: bool) -> Outcome:
    """Repair identity bookkeeping using an existing CURRENT review, never create approval.

    A registry version can advance while its exact exercise/video approval stays
    current. An existing object previously short-circuited registration before
    the association writer, so repeated registration could not repair that edge.
    """
    from app.core.registry_media_authority import registry_media_review
    from app.features.plan_generation.infrastructure.catalogue_media import (
        CatalogueMediaUnavailable, REVIEW_IDENTITY_CHANGED, review_playback_descriptor,
    )
    from app.models.audit_log import AuditLog
    from app.models.exercise_library import ExerciseLibrary

    exercise_id = row.exercise_id
    try:
        if _approved_association(db, row):
            db.rollback()
            return Outcome(exercise_id, "unchanged")
        # Current source rights acquire the dataset barrier BEFORE the row lock,
        # matching native registration/adoption lock order. No bytes are copied.
        review_playback_descriptor(db, row=row, clinic_id=clinic_id)
        row = db.query(ExerciseLibrary).filter(
            ExerciseLibrary.exercise_id == exercise_id,
        ).populate_existing().with_for_update().one_or_none()
        if row is None or not row.is_active or registry_media_review(row) is None:
            raise CatalogueMediaUnavailable(REVIEW_IDENTITY_CHANGED)
        descriptor = review_playback_descriptor(db, row=row, clinic_id=clinic_id)
        if _approved_association(db, row):
            db.rollback()
            return Outcome(exercise_id, "unchanged")
        if not apply:
            db.rollback()
            return Outcome(exercise_id, "would_reconcile")
        record_association(db, row, object_id=descriptor.object_id)
        db.add(AuditLog(
            event_type="registry.video.reconcile_association", actor_id=actor_id, actor_role="doctor",
            resource_type="exercise_video", resource_id=exercise_id, action="reconcile",
            detail=json.dumps({"managed_object_id": descriptor.object_id,
                               "content_sha256": descriptor.content_sha256,
                               "exercise_version": int(row.version or 1), "clinic_id": clinic_id,
                               "contract": REGISTRATION_CONTRACT}, sort_keys=True, separators=(",", ":")),
            success="true",
        ))
        db.commit()
        return Outcome(exercise_id, "reconciled")
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        return Outcome(exercise_id, "refused", refused.reason)
    except BaseException:
        db.rollback()
        raise


def record_library_video(
    db: Any, *, row: Any, store: Any, clinic_id: int, actor_id: int, relative_path: str | None,
    apply: bool, authority_manifest_sha256: str | None = None,
) -> Outcome:
    """Register one reviewed library video as a public managed object: one unit of work.

    Admission (current storage/commercial rights for exactly this row's
    recorded resource and measured bytes) ends before the filesystem copy;
    the registration then re-admits under the dataset lock and writes the
    object, its link on the registry row and the audit row in ONE commit.
    Every refusal rolls back and writes nothing. ``apply=False`` admits only.
    """
    from app.features.plan_generation.infrastructure.catalogue_media import (
        ALREADY_REGISTERED,
        STORAGE_UNAVAILABLE,
        CatalogueMediaUnavailable,
        admit_catalogue_registration,
        register_catalogue_object,
        stage_catalogue_object,
    )
    from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions
    from app.models.audit_log import AuditLog

    exercise_id = row.exercise_id
    if relative_path is None:
        db.rollback()
        return Outcome(exercise_id, "refused", "source_address_not_local")
    try:
        ticket = admit_catalogue_registration(db, row=row, clinic_id=clinic_id)
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        if refused.reason == ALREADY_REGISTERED:
            return _reconcile_registered_association(
                db, row=row, clinic_id=clinic_id, actor_id=actor_id, apply=apply,
            )
        return Outcome(exercise_id, "refused", refused.reason)
    # Admission ends before any filesystem work.
    db.commit()
    if not apply:
        return Outcome(exercise_id, "would_register")
    try:
        # Idempotent by content: a managed object already holding exactly these bytes
        # for this record is linked, never copied again (owner order 2026-10-12).
        reused = CatalogueSourcePermissions(db).existing_native_object(ticket.request, clinic_id=clinic_id)
        db.commit()
        if reused is not None:
            descriptor = reused
        elif store is None:
            raise CatalogueMediaUnavailable(STORAGE_UNAVAILABLE)
        else:
            descriptor = stage_catalogue_object(store, ticket, relative_path)
        object_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
        relinked = not created and reused is not None and object_id == reused.object_id
        # ROOT V4: the same unit of work records the ONE identity of this video:
        # its asset (content sha256 -> this managed copy) and the reviewed
        # association with this exercise identity and version.
        record_association(db, row, object_id=object_id)
        if created or relinked:
            db.add(AuditLog(
                event_type="registry.video.register_native_object" if created
                else "registry.video.relink_native_object",
                actor_id=actor_id, actor_role="doctor",
                resource_type="exercise_video", resource_id=exercise_id, action="register" if created else "relink",
                detail=json.dumps({
                    "managed_object_id": object_id, "content_sha256": ticket.content_sha256,
                    "source_uri_sha256": ticket.source_uri_sha256, "clinic_id": clinic_id,
                    "exercise_version": getattr(row, "version", None),
                    "authority_manifest_sha256": authority_manifest_sha256,
                    "contract": REGISTRATION_CONTRACT,
                }, sort_keys=True, separators=(",", ":")),
                success="true",
            ))
        db.commit()
    except CatalogueMediaUnavailable as refused:
        db.rollback()
        return Outcome(exercise_id, "refused", refused.reason)
    except BaseException:
        db.rollback()
        raise
    return Outcome(exercise_id, "registered" if created else "reused" if relinked else "unchanged")
