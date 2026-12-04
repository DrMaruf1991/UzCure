"""The worker's final media stage: real ORM, real permission repository and adoption.

Synthetic rights, synthetic clinical review and a synthetic object descriptor
inside a disposable SQLite schema -- test mechanics only, never a real grant,
review or playable clinical video. PostgreSQL RLS/role behaviour is covered by
tests/migrations/test_native_plan_media_admission_pg.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.features.plan_generation.infrastructure.native_plan_media import WorkerNativeMediaAdmission
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionResource, SourcePermissionUsage
from tests.unit.test_native_media_adoption import NOW, PAYLOAD, adoption_store, descriptor, store  # noqa: F401

PATH = "phases.0.exercises.0"
CONTEXT = UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)


def _registered(fixture, *, link=True):
    """An admitted catalogue object linked to the reviewed registry row (synthetic)."""
    db, _, resource_id, _, row = fixture
    resource = db.query(SourcePermissionResource).filter_by(id=resource_id).one()
    obj = ManagedMediaObject.from_descriptor(descriptor(), resource, created_by=2)
    db.add(obj)
    db.flush()
    if link:
        row.video_managed_object_id = obj.id
    db.commit()
    return obj


def _plan(row):
    candidate = _row_to_registry(row)
    plan, _, _ = bind_media({"phases": [{"exercises": [{"exercise_id": row.exercise_id}]}]},
                            {row.exercise_id: candidate}, target_language="en")
    return plan, {row.exercise_id: candidate}


def _admission(fixture, *, attempt=2, storage=True):
    db = fixture[0]
    use = SimpleNamespace(context=CONTEXT, worker_attempt=attempt,
                          session_factory=sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    return WorkerNativeMediaAdmission(permission_use=use, storage_configured=storage, clock=lambda: NOW)


def test_admitted_reviewed_video_becomes_one_managed_library_bound_asset(adoption_store):
    """REWRITTEN (root V1, owner media rule 1, 2026-10-11). It pinned an
    "unconfirmed" asset whose plan exercise stayed `awaiting_confirmation`: an
    approved library video needed a per-exercise doctor confirmation and, on
    staging, 0 of 24 plan exercises carried a video. The owner rule binds the
    approved library video at generation; the doctor's PLAN approval releases it.
    No doctor action is fabricated: previewed_at stays NULL and patient access
    still requires the approved, delivered plan (content route + recipient RLS)."""
    db, _, _, _, row = adoption_store
    obj = _registered(adoption_store)
    plan, registry = _plan(row)
    outcome = _admission(adoption_store).admit(plan, registry)[PATH]
    asset = db.query(PlanGenerationMedia).one()
    assert outcome["asset_id"] == asset.id and outcome["managed_object_id"] == obj.id
    assert outcome["url"] == f"/api/plans/jobs/job-1/media/{asset.id}/content"
    assert asset.storage_kind == "native" and asset.content_base64 is None
    assert asset.previewed_at is None and asset.confirmed_at is not None and asset.confirmed_revision == 0
    assert asset.doctor_id == 2 and asset.patient_id == 10 and asset.exercise_path == PATH
    usage = db.query(SourcePermissionUsage).one()
    assert usage.operation_key == f"media:{asset.id}:preview" and usage.actor_id is None
    bound, ledger, _ = bind_media({"phases": [{"exercises": [{"exercise_id": row.exercise_id}]}]},
                                  registry, target_language="en", managed_media={PATH: outcome})
    assert ledger[0]["preview_candidate_url"] == outcome["url"]
    assert ledger[0]["media_state"] == "BOUND" and ledger[0]["lifecycle"] == "library_bound"
    exercise = bound["phases"][0]["exercises"][0]
    assert exercise["media_state"] == "available" and exercise["video_url"] == outcome["url"]
    assert row.video_url not in str(bound)


def test_replay_returns_the_same_asset_without_a_second_receipt(adoption_store):
    db, _, _, _, row = adoption_store
    _registered(adoption_store)
    plan, registry = _plan(row)
    first = _admission(adoption_store).admit(plan, registry)[PATH]
    second = _admission(adoption_store).admit(plan, registry)[PATH]
    assert first["asset_id"] == second["asset_id"]
    assert db.query(PlanGenerationMedia).count() == 1
    assert db.query(SourcePermissionUsage).count() == 1
    assert db.query(ManagedMediaObject).count() == 1


def test_missing_rights_state_the_reason_and_write_nothing(adoption_store):
    db, _, _, grants, row = adoption_store
    _registered(adoption_store)
    db.execute(text("DELETE FROM source_permission_dependencies"))
    db.execute(text("DELETE FROM source_permission_revisions"))
    db.execute(text("DELETE FROM source_permission_grants"))
    db.commit()
    plan, registry = _plan(row)
    assert _admission(adoption_store).admit(plan, registry)[PATH] == {
        "reason_code": "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE"}
    assert db.query(PlanGenerationMedia).count() == 0
    assert db.query(SourcePermissionUsage).count() == 0


def test_no_admitted_object_is_storage_unavailable_never_a_url_fetch(adoption_store):
    db, _, _, _, row = adoption_store
    _registered(adoption_store, link=False)
    plan, registry = _plan(row)
    assert _admission(adoption_store).admit(plan, registry)[PATH] == {
        "reason_code": "NATIVE_MEDIA_STORAGE_UNAVAILABLE"}
    assert db.query(PlanGenerationMedia).count() == 0


def test_unconfigured_private_store_is_storage_unavailable(adoption_store):
    _registered(adoption_store)
    plan, registry = _plan(adoption_store[4])
    assert _admission(adoption_store, storage=False).admit(plan, registry)[PATH] == {
        "reason_code": "NATIVE_MEDIA_STORAGE_UNAVAILABLE"}


def test_changed_clinical_review_is_never_admitted(adoption_store):
    db, _, _, _, row = adoption_store
    _registered(adoption_store)
    plan, registry = _plan(row)
    changed = dict(row.video_content_review, reviewed_at="2026-10-07T00:00:00+00:00")
    row.video_content_review = changed
    db.commit()
    assert _admission(adoption_store).admit(plan, registry)[PATH] == {
        "reason_code": "NATIVE_MEDIA_REVIEW_CHANGED"}
    assert db.query(PlanGenerationMedia).count() == 0


@pytest.mark.parametrize("attempt", [3, None])
def test_lost_or_absent_worker_claim_admits_nothing(adoption_store, attempt):
    db, _, _, _, row = adoption_store
    _registered(adoption_store)
    plan, registry = _plan(row)
    outcome = _admission(adoption_store, attempt=attempt).admit(plan, registry)[PATH]
    assert outcome == {"reason_code": "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE" if attempt
                       else "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"}
    assert db.query(PlanGenerationMedia).count() == 0


def test_only_reviewed_registry_exercises_are_requested(adoption_store):
    db, _, _, _, row = adoption_store
    _registered(adoption_store)
    plan = {"phases": [{"exercises": [{"name": "Authored, not in the registry", "exercise_id": None}]}]}
    assert _admission(adoption_store).admit(plan, {row.exercise_id: _row_to_registry(row)}) == {}
    assert len(PAYLOAD) > 0  # fixture sanity: synthetic bytes, never a clinical video
