"""Native (managed) demonstration preview and Doctor confirmation.

Defect reproduction: confirming a native asset reached
``base64.b64decode(candidate.content_base64)`` with content_base64 NULL
(media_service.confirm_preview), so a reviewed registry demonstration admitted
as a managed object could never be confirmed. Real ORM, real permission
receipts, synthetic grants/review/bytes (test mechanics only, never a real
licence, clinical review or playable clinical video). Storage is a fake that
asserts no database transaction is open during object reads.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.core.managed_media_storage import MediaStorageError
from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.infrastructure import media_service as service
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionUsage
from tests.unit.test_confirmed_plan_media import MP4, PATH, SCOPE, db as db_fixture
from tests.unit.test_native_media_content_route import body, native as native_fixture

db = db_fixture
native = native_fixture

DOCTOR = SimpleNamespace(id=7, role="doctor")


@pytest.fixture
def confirmable(native, monkeypatch):
    db, asset_id, descriptor, store, row = native
    monkeypatch.setattr(service, "native_object_store", lambda: store)
    return db, asset_id, descriptor, store, row


def _watch(db, asset_id):
    """The Doctor plays the whole managed preview, then records the inspection.

    A complete stream is a byte read, not the Doctor's action: it leaves
    previewed_at NULL. media_service.record_inspection (POST .../inspect) is
    the only writer (tests/unit/test_previewed_at_has_one_writer.py).
    """
    response = routes.read_content(db, job_id=SCOPE["job_id"], asset_id=asset_id, user=DOCTOR,
                                   clinic_id=1, range_header=None)
    assert asyncio.run(body(response)) == MP4
    db.expire_all()
    asset = db.get(PlanGenerationMedia, asset_id)
    assert asset.previewed_at is None, "a complete native stream must not record the inspection"
    recorded = service.record_inspection(db, asset_id=asset_id, preview_token=asset.preview_token,
                                         exercise_path=PATH, **SCOPE)
    db.expire_all()
    assert db.get(PlanGenerationMedia, asset_id).previewed_at is not None
    assert recorded["asset_id"] == asset_id and recorded["previewed_at"]


def _confirm(db, asset_id):
    asset = db.get(PlanGenerationMedia, asset_id)
    return asyncio.run(service.confirm_preview(
        db, asset_id=asset_id, preview_token=asset.preview_token, exercise_path=PATH,
        api_origin="https://api.uzcure.test", **SCOPE,
    ))


def test_native_demonstration_is_confirmed_only_by_the_doctors_explicit_action(confirmable):
    db, asset_id, _, store, row = confirmable
    asset = db.get(PlanGenerationMedia, asset_id)
    assert asset.confirmed_at is None and asset.confirmed_revision is None
    _watch(db, asset_id)
    answer = _confirm(db, asset_id)
    assert answer["status"] == "confirmed" and answer["replayed"] is False
    db.expire_all()
    asset = db.get(PlanGenerationMedia, asset_id)
    assert asset.confirmed_at is not None and asset.confirmed_revision == answer["edit_count"]
    assert asset.content_base64 is None and asset.storage_kind == "native"
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    exercise = job.result_json["phases"][0]["exercises"][0]
    assert service.matches_asset(exercise["video_url"], SCOPE["job_id"], asset_id)
    confirmation = job.result_json["__meta"]["confirmed_media"][PATH]
    assert confirmation["association"] == "doctor_confirmed_registry_native"
    assert confirmation["registry_exercise_id"] == row.exercise_id
    assert row.video_url not in str(job.result_json)
    # Plan JSON, confirmation record and ledger name one managed identity.
    question = next(b for b in job.result_json["__meta"]["safety"]["media_bindings"] if b["claim_path"] == PATH)
    assert question["media_asset_id"] == asset_id == confirmation["asset_id"]
    assert service.matches_asset(question["preview_candidate_url"], SCOPE["job_id"], asset_id)
    # The whole object was verified outside any transaction (fake store asserts it).
    assert store.reads >= 2
    # Replaying the same confirmation changes nothing and records no new revision.
    again = _confirm(db, asset_id)
    assert again["replayed"] is True and again["edit_count"] == answer["edit_count"]


def test_native_confirmation_requires_a_watched_preview(confirmable):
    db, asset_id, *_ = confirmable
    with pytest.raises(service.MediaBindingError, match="Open the demonstration preview"):
        _confirm(db, asset_id)
    assert db.get(PlanGenerationMedia, asset_id).confirmed_at is None


def test_native_confirmation_refuses_a_changed_clinical_review(confirmable):
    db, asset_id, _, _, row = confirmable
    _watch(db, asset_id)
    row.video_content_review = dict(row.video_content_review, reviewed_by="another-recorded-reviewer")
    db.commit()
    with pytest.raises(service.MediaBindingError) as error:
        _confirm(db, asset_id)
    assert error.value.status == 409
    db.expire_all()
    assert db.get(PlanGenerationMedia, asset_id).confirmed_at is None


def test_native_confirmation_refuses_bytes_that_fail_verification(confirmable):
    db, asset_id, _, store, _ = confirmable
    _watch(db, asset_id)

    def tampered(descriptor, *, start, end):
        raise MediaStorageError("chunk digest differs")
        yield b""

    store.iter_verified = tampered
    with pytest.raises(service.MediaBindingError) as error:
        _confirm(db, asset_id)
    assert error.value.status == 409
    db.expire_all()
    assert db.get(PlanGenerationMedia, asset_id).confirmed_at is None


def test_native_confirmation_refuses_revoked_rights(confirmable):
    db, asset_id, *_ = confirmable
    _watch(db, asset_id)
    from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository
    from app.models.source_permission import SourcePermissionGrant, SourcePermissionResource
    from tests.unit.media_permission_fixture import media_actor

    asset = db.get(PlanGenerationMedia, asset_id)
    resource = db.query(SourcePermissionResource).filter_by(content_sha256=asset.content_sha256).one()
    grant = db.query(SourcePermissionGrant).filter_by(resource_id=resource.id).one()
    with media_actor(900):
        SourcePermissionRepository(db).revoke(grant.id, expected_revision=grant.current_revision,
                                              reason_reference="synthetic withdrawal before confirmation")
        db.commit()
    with pytest.raises(service.MediaBindingError) as error:
        _confirm(db, asset_id)
    assert error.value.status == 403
    db.expire_all()
    assert db.get(PlanGenerationMedia, asset_id).confirmed_at is None


def _preview(db, url, revision=0):
    from app.db.rls_session import set_current_user, reset_current_user

    token = set_current_user(7)
    try:
        value, _, imported = service.prepare_preview(
            db, source_url=url, exercise_path=PATH, **{**SCOPE, "revision": revision})
        db.commit()
    finally:
        reset_current_user(token)
    assert imported is None  # no bytes are imported for a native demonstration
    return value


def test_managed_preview_reuses_the_admitted_asset_of_this_revision(confirmable):
    db, asset_id, *_ = confirmable
    receipts = db.query(SourcePermissionUsage).count()
    value = _preview(db, f"/api/plans/jobs/{SCOPE['job_id']}/media/{asset_id}/content")
    assert value["asset_id"] == asset_id
    assert db.query(PlanGenerationMedia).count() == 1
    assert db.query(SourcePermissionUsage).count() == receipts


def test_re_preview_after_an_edit_is_a_new_native_preview_of_the_same_object(confirmable):
    db, asset_id, descriptor, *_ = confirmable
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    job.edit_count = 1
    db.commit()
    value = _preview(db, f"/api/plans/jobs/{SCOPE['job_id']}/media/{asset_id}/content", revision=1)
    assert value["asset_id"] != asset_id and value["edit_count"] == 1
    fresh = db.get(PlanGenerationMedia, value["asset_id"])
    assert fresh.storage_kind == "native" and fresh.content_base64 is None
    assert fresh.managed_object_id == descriptor.object_id
    assert fresh.confirmed_at is None and fresh.previewed_at is None
    usage = db.query(SourcePermissionUsage).filter_by(operation_key=f"media:{fresh.id}:preview").one()
    assert usage.plan_revision == 1 and usage.actor_id == 7
