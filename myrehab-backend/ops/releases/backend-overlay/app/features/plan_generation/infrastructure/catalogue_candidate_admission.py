"""Exact catalogue associations, distinct from a Doctor's target-plan match.

This module grants no rights, imports no bytes and makes no worker claims.
The Doctor native-preview owner admits storage/use and records its receipt.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from app.core.registry_media_authority import registry_media_review
from app.models.exercise_library import ExerciseLibrary
from app.models.media_asset import ExerciseMediaAssociation, MediaAsset


def segment_for(value):
    start, end = value.segment_start_seconds, value.segment_end_seconds
    if start is None and end is None:
        return None
    if start is None or end is None:
        raise ValueError('Incomplete demonstration segment')
    start, end = Decimal(str(start)), Decimal(str(end))
    if not start.is_finite() or not end.is_finite() or start < 0 or end <= start:
        raise ValueError('Invalid demonstration segment')
    return {'start_seconds': float(start), 'end_seconds': float(end)}


def candidate_identity(association, asset):
    segment = segment_for(association)
    # Bind the complete review and segment, including their multiplicity and
    # source version; an opaque asset/hash alone is not an association.
    payload = dict(contract='doctor-catalogue-candidate/1', association_id=association.id,
        source_registry_id=association.exercise_id, source_exercise_version=association.exercise_version,
        asset_id=asset.id, content_sha256=asset.content_sha256, content_type=asset.content_type,
        review_state=association.review_state, review=association.review, segment=segment)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def association_record(db, source_id, version, asset_id, *, lock=False):
    query = db.query(ExerciseMediaAssociation, MediaAsset).join(
        MediaAsset, MediaAsset.id == ExerciseMediaAssociation.asset_id).filter(
        ExerciseMediaAssociation.exercise_id == source_id,
        ExerciseMediaAssociation.exercise_version == version,
        ExerciseMediaAssociation.asset_id == asset_id,
    ).populate_existing()
    return (query.with_for_update(read=True) if lock else query).one_or_none()


def validate_source(db, association, asset, *, lock=False):
    """A CURRENT reviewed source association; not a match to the target patient.

    Current is the registry's recorded content review (registry_media_review): this exact
    exercise text, file hash and address, approved and transport-verified, and it must be
    the review this association carries, for this asset's bytes. The row's revision counter
    is not compared: it also advances on dose, safety-metadata and audit-field edits no
    video reviewer was shown, and it refused 955 still-reviewed associations (and every plan
    binding saved from them) on one dose-only alignment. `exercise_version` stays the
    association's immutable key and provenance.
    """
    from .media_service import MediaBindingError
    query = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == association.exercise_id,
        *ExerciseLibrary.offerable()).populate_existing()
    row = (query.with_for_update(read=True) if lock else query).one_or_none()
    review = registry_media_review(row) if row is not None else None
    if (row is None or association.review_state != 'approved' or review is None
            or association.review != review or review.get('content_sha256') != asset.content_sha256):
        raise MediaBindingError('This demonstration association is no longer currently reviewed.', 409)
    try:
        segment_for(association)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise MediaBindingError('The demonstration segment is invalid.', 409) from exc
    return row, review


def validate_saved_candidate(db, saved, *, lock=False):
    """Revalidate durable source identity without substituting a newer catalogue asset.

    NULL identity is the historical native representation, checked by its
    existing registry-review owner. A partial new identity never falls back.
    """
    from .media_service import MediaBindingError
    from .source_permission_repo import registered_object_id
    fields = ('registry_media_association_id', 'registry_exercise_version',
              'registry_media_asset_id', 'registry_media_candidate_id')
    values = [getattr(saved, name, None) for name in fields]
    if all(value is None for value in values):
        if saved.segment_start_seconds is not None or saved.segment_end_seconds is not None:
            raise MediaBindingError('A segment requires an exact saved catalogue association.', 409)
        return
    if any(value is None for value in values):
        raise MediaBindingError('Incomplete saved demonstration association.', 409)
    found = association_record(db, saved.registry_exercise_id, saved.registry_exercise_version,
                               saved.registry_media_asset_id, lock=lock)
    if found is None:
        raise MediaBindingError('The saved demonstration association is unavailable.', 409)
    association, asset = found
    _, review = validate_source(db, association, asset, lock=lock)
    try:
        segment_changed = segment_for(association) != segment_for(saved)
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise MediaBindingError('The saved demonstration segment is invalid.', 409) from exc
    if (association.id != saved.registry_media_association_id
            or candidate_identity(association, asset) != saved.registry_media_candidate_id
            or asset.content_sha256 != saved.content_sha256
            or asset.content_type not in (None, saved.content_type)
            or review != saved.registry_content_review
            or segment_changed
            or registered_object_id(db, saved.registry_exercise_id, saved.clinic_id) != saved.managed_object_id):
        raise MediaBindingError('The saved demonstration association changed.', 409)


def copy_candidate_identity(source):
    return {name: getattr(source, name, None) for name in (
        'registry_media_association_id', 'registry_exercise_version', 'registry_media_asset_id',
        'registry_media_candidate_id', 'segment_start_seconds', 'segment_end_seconds')}


def candidate_provenance(saved):
    if getattr(saved, 'registry_media_association_id', None) is None:
        return None
    return dict(candidate_id=saved.registry_media_candidate_id,
        association_id=saved.registry_media_association_id, source_registry_id=saved.registry_exercise_id,
        source_exercise_version=saved.registry_exercise_version, asset_id=saved.registry_media_asset_id,
        content_sha256=saved.content_sha256, review_state='approved',
        target_match='doctor_confirmation_required')


def validate_publication(db, result, *, job_id, doctor_id, clinic_id):
    """Final write fence for candidate media under the ACTUAL target plan scope."""
    from .media_service import MediaBindingError, _current_registry_review, _native_identity
    from .media_permissions import authorize_asset
    from app.features.plan_generation.application.media_binding import exercise_at, confirmed_media, managed_media_path
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_media import PlanGenerationMedia
    confirmations = (result.get('__meta') or {}).get('confirmed_media') or {}
    for path, record in confirmations.items():
        if not isinstance(record, dict) or not record.get('asset_id'):
            continue
        if job_id is None:
            if record.get('registry_candidate') or record.get('exercise_identity_contract'):
                raise MediaBindingError('Actual publication job scope is required.', 409)
            # Historical callers retain their original row-review authority;
            # actual plan writes always provide their exact target scope.
            continue
        asset = db.query(PlanGenerationMedia).filter_by(id=record['asset_id']).populate_existing().one_or_none()
        if asset is None:
            if record.get('registry_candidate'):
                raise MediaBindingError('The saved demonstration candidate is unavailable.', 409)
            continue
        if asset.storage_kind != 'native':
            if record.get('registry_candidate'):
                raise MediaBindingError('The saved demonstration storage identity differs.', 409)
            continue
        if asset.registry_media_association_id is None:
            # Historical/partial identities still receive their existing strict check.
            validate_saved_candidate(db, asset)
            if record.get('registry_candidate'):
                raise MediaBindingError('The saved demonstration candidate identity is missing.', 409)
            continue
        job = db.query(PlanGenerationJob).filter_by(id=job_id, doctor_id=doctor_id,
            clinic_id=clinic_id).populate_existing().one_or_none()
        exercise = exercise_at(result, path)
        if (job is None or asset.job_id != job.id or asset.doctor_id != doctor_id
                or asset.clinic_id != clinic_id or asset.patient_id != job.patient_id
                or asset.confirmed_at is None or exercise is None
                or managed_media_path(str(exercise.get('video_url') or '')) !=
                   f'/api/plans/jobs/{job.id}/media/{asset.id}/content'
                or not confirmed_media(result, path, exercise)):
            raise MediaBindingError('The demonstration does not belong to this approved occurrence.', 409)
        scope = dict(job_id=job.id, doctor_id=doctor_id, clinic_id=clinic_id,
                     patient_id=job.patient_id, revision=int(job.edit_count or 0))
        # This authority owner validates the exact actor/job and binds the
        # protected media-reader RLS context before registration identity reads.
        # A fresh approval transaction must not depend on a prior preview read.
        authorize_asset(db, asset=asset, scope=scope)
        _native_identity(db, asset, scope, asset.exercise_fingerprint)
        _current_registry_review(db, asset)
        validate_saved_candidate(db, asset, lock=True)
