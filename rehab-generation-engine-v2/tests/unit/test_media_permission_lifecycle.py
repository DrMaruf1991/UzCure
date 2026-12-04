"""Real media/repository workflows keep grants, bytes and clinical review distinct."""

import base64
import hashlib

import pytest
from fastapi import HTTPException

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.infrastructure import media_service as service
from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_generation_job import PlanGenerationJob
from app.models.source_permission import SourcePermissionGrant, SourcePermissionResource, SourcePermissionUsage
from tests.unit.test_confirmed_plan_media import db as media_db, preview, opened, confirm, MP4, PATH, SCOPE

db = media_db
SOURCE = "https://video.example/movie.mp4"


@pytest.mark.parametrize("expire_on_commit", [True, False])
@pytest.mark.parametrize("range_header", [None, "bytes=0-3"])
def test_content_response_releases_transaction_before_client_io(db, expire_on_commit, range_header):
    from types import SimpleNamespace
    from app.features.plan_generation.api.media_routes import read_content

    db.expire_on_commit = expire_on_commit
    value = preview(db)
    result = read_content(
        db, job_id=SCOPE["job_id"], asset_id=value["asset_id"],
        user=SimpleNamespace(id=7, role="doctor"), clinic_id=1, range_header=range_header,
    )
    assert result.body == (MP4[:4] if range_header else MP4)
    assert not db.in_transaction()


def revoke(db):
    head = db.query(SourcePermissionGrant).join(SourcePermissionResource).filter(
        SourcePermissionResource.resource_id.isnot(None)
    ).one()
    token = set_current_user(900)
    try:
        SourcePermissionRepository(db).revoke(
            head.id, expected_revision=head.current_revision, reason_reference="test-withdrawal"
        )
        db.commit()
    finally:
        reset_current_user(token)


def test_permission_withdrawn_during_fetch_prevents_asset_and_receipt_commit(db):
    _, fingerprint, _ = service.prepare_preview(db, source_url=SOURCE, exercise_path=PATH, **SCOPE)
    db.commit()  # Network work occurs only after the admission transaction ends.
    revoke(db)
    with pytest.raises(service.MediaBindingError):
        service.persist_preview(db, source_url=SOURCE, exercise_path=PATH,
                                fingerprint=fingerprint, imported=ImportedMedia(MP4,"video/mp4"), **SCOPE)
    db.rollback()
    assert db.query(PlanGenerationMedia).count() == 0
    assert db.query(SourcePermissionUsage).count() == 0


def test_changed_download_bytes_cannot_reuse_same_url_review(db):
    _, fingerprint, _ = service.prepare_preview(db, source_url=SOURCE, exercise_path=PATH, **SCOPE)
    db.commit()
    with pytest.raises(service.MediaBindingError):
        service.persist_preview(db, source_url=SOURCE, exercise_path=PATH,
                                fingerprint=fingerprint,
                                imported=ImportedMedia(MP4+b"changed","video/mp4"), **SCOPE)
    db.rollback()
    assert db.query(PlanGenerationMedia).count() == 0
    assert db.query(SourcePermissionUsage).count() == 0


@pytest.mark.parametrize("operation", ["cache", "content", "confirm", "replay", "copy"])
def test_prior_preview_and_clinical_review_never_outlive_permission(db, operation):
    value = preview(db)
    opened(db,value)
    if operation in ("replay", "copy"):
        confirm(db,value)
    before = db.get(PlanGenerationJob,SCOPE["job_id"]).edit_count
    revoke(db)
    with pytest.raises((service.MediaBindingError, HTTPException)):
        if operation == "cache":
            service.prepare_preview(db,source_url=SOURCE,exercise_path=PATH,**SCOPE)
        elif operation == "content":
            opened(db,value)
        elif operation == "copy":
            service.prepare_preview(db,source_url=service.media_url(SCOPE["job_id"],value["asset_id"]),
                                    exercise_path=PATH,**{**SCOPE,"revision":before})
        else:
            confirm(db,value)
    assert db.get(PlanGenerationJob,SCOPE["job_id"]).edit_count == before


def test_rewriting_bytes_and_mutable_digest_together_does_not_rewrite_authority(db):
    value = preview(db)
    asset = db.get(PlanGenerationMedia,value["asset_id"])
    altered = MP4+b"altered"
    asset.content_base64 = base64.b64encode(altered).decode()
    asset.content_sha256 = hashlib.sha256(altered).hexdigest()
    asset.content_size = len(altered)
    db.commit()
    with pytest.raises(HTTPException) as denied:
        opened(db,value)
    assert denied.value.status_code == 403
    assert asset.previewed_at is None


def test_confirmation_remeasures_bytes_even_after_a_previous_successful_preview(db):
    value = preview(db)
    opened(db,value)
    asset = db.get(PlanGenerationMedia,value["asset_id"])
    asset.content_base64 = base64.b64encode(MP4+b"post-preview-change").decode()
    db.commit()
    with pytest.raises(service.MediaBindingError):
        confirm(db,value)
    assert db.get(PlanGenerationJob,SCOPE["job_id"]).edit_count == 0
    assert db.get(PlanGenerationMedia,value["asset_id"]).confirmed_at is None


def test_rights_for_old_revision_cannot_authorize_confirmation_new_revision(db):
    from app.features.plan_generation.domain.source_permissions import UsageContext
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionDraft
    token = set_current_user(900)
    try:
        repo = SourcePermissionRepository(db)
        selected = None
        for head in db.query(SourcePermissionGrant).all():
            current = repo.read_grant(head.id)
            scoped = current.scope.model_copy(update={
                "dataset_id":"exact-revision-fixture",
                "context":UsageContext(clinic_id=1,patient_id=1,job_id=SCOPE["job_id"],plan_revision=0),
            })
            resource = repo.create_resource(scoped.model_copy(update={
                "context":UsageContext(clinic_id=1),
            }),public=False)
            repo.issue(resource.id,PermissionDraft(
                layer=current.layer,scope=scoped,state="approved",valid_from=current.valid_from,
                expires_at=current.expires_at,permissions=current.permissions,obligations=current.obligations,
                authority_basis="contract",evidence_reference="synthetic-exact-revision-contract",
                evidence_sha256="d"*64,reason_reference="synthetic-exact-revision-review",
            ))
            if current.layer == "resource":
                selected = resource.id
        db.commit()
    finally:
        reset_current_user(token)
    _, fingerprint, _ = service.prepare_preview(
        db,source_url=SOURCE,exercise_path=PATH,resource_selector=selected,**SCOPE,
    )
    value = service.persist_preview(
        db,source_url=SOURCE,exercise_path=PATH,resource_selector=selected,
        fingerprint=fingerprint,imported=ImportedMedia(MP4,"video/mp4"),**SCOPE,
    )
    opened(db,value)
    with pytest.raises(service.MediaBindingError):
        confirm(db,value)
    assert db.get(PlanGenerationJob,SCOPE["job_id"]).edit_count == 0
    assert db.get(PlanGenerationMedia,value["asset_id"]).confirmed_at is None
