"""The owner's staging video rights make an owner-approved registry video registrable and plan-deliverable.

RED reproduction of staging 2026-10-10 (jobs 8b29f360, bdd24020, 092c21f0,
100cedf4). Every exercise whose registry row carries the owner's content
approval was bound with media_state 'unavailable' and reason_code
NATIVE_MEDIA_STORAGE_UNAVAILABLE. The replay in the staging container showed
the approval passing registry_media_review. No storage was configured, there
were 0 managed objects, and no grant covered any registry video, so
registration refused source_authority_unavailable and admission had nothing
to adopt.

Real ORM, the real catalogue principal and evaluator, and the real
provisioning and registration functions on a disposable SQLite schema. The
storage double verifies the digest like NativeMediaStore.stage_local; the
POSIX store itself is covered on Linux by tests/migrations/test_native_plan_media_pg.py.
"""

import hashlib
import json
from datetime import datetime, timezone

import pytest

from app.core.registry_media_authority import exercise_content_fingerprint
from app.db.rls_session import reset_current_user, set_current_user
from app.features.plan_generation.domain.source_permissions import (
    PermissionRequest, UsageContext, evaluate_permission,
)
from app.features.plan_generation.infrastructure.media_permissions import CONTENT
from app.features.plan_generation.source_grants import owner_approved_videos as decision
from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.source_permission import SourcePermissionGrant, SourcePermissionRevision
from app.scripts.provision_staging_video_rights import NotStaging, provision, staging_refusal
from app.scripts.register_owner_approved_videos import register_owner_approved_videos, relative_media_path
from tests.fixture_schema import create_tables
from tests.unit import test_catalogue_permissions as catalogue_module
from tests.unit.test_catalogue_native_registration import Store
from tests.unit.test_catalogue_permissions import catalogue as catalogue_fixture, store  # noqa: F401

catalogue = catalogue_fixture
BASE = "https://staging.uzcure.com/media/exercise-videos"
AFTER = datetime(2026, 10, 11, tzinfo=timezone.utc)
# S1/ENV-1: staging declares DEPLOYMENT_CLASS=staging; its label stays inert.
STAGING = {"ENVIRONMENT": "development", "DEPLOYMENT_CLASS": "staging"}
BYTES = {"OWNER_A": b"owner approved video A", "OWNER_B": b"owner approved video B",
         "CLINICIAN": b"clinician approved", "PLACEHOLDER": b""}


def _row(exercise_id, authority="owner_decision", status="verified"):
    content = BYTES[exercise_id]
    url = f"{BASE}/{exercise_id}/{exercise_id}.mp4" if content else None
    row = ExerciseLibrary(exercise_id=exercise_id, canonical_name=f"Synthetic {exercise_id}", specialty="neuro",
                          is_active=True, approval_status="approved", video_status=status, video_url=url,
                          video_content_sha256=hashlib.sha256(content).hexdigest() if content else None)
    if content:
        row.video_content_review = {
            "status": "approved", "authority": authority, "reviewed_by": "owner" if authority == "owner_decision" else "7",
            "reviewed_at": "2026-10-09T00:00:00+00:00", "video_url": url,
            "content_sha256": row.video_content_sha256, "exercise_fingerprint": exercise_content_fingerprint(row),
        }
    return row


@pytest.fixture
def registry(catalogue, tmp_path, monkeypatch):  # noqa: F811
    db, repo, _, _ = catalogue
    # The owner's decision is effective from 2026-10-10; the synthetic catalogue clock follows it.
    monkeypatch.setattr(catalogue_module, "NOW", AFTER)
    create_tables(db.connection(), ManagedMediaObject, ExerciseLibrary, AuditLog)
    db.add_all([_row("OWNER_A"), _row("OWNER_B"), _row("CLINICIAN", authority="clinician"),
                _row("PLACEHOLDER", status="placeholder")])
    db.commit()
    for exercise_id, content in BYTES.items():
        if content:
            (tmp_path / exercise_id).mkdir()
            (tmp_path / exercise_id / f"{exercise_id}.mp4").write_bytes(content)
    return db, Store(tmp_path)


def _register(db, store_double, apply):
    token = set_current_user(2)
    try:
        return register_owner_approved_videos(db, store=store_double, clinic_id=1, actor_id=2,
                                              media_base_url=BASE, apply=apply)
    finally:
        reset_current_user(token)


def test_without_the_owner_video_rights_no_approved_video_can_be_registered(registry):
    """RED: the live state. The approval passes the gate, but no right exists to keep or show the bytes."""
    db, store_double = registry
    report = _register(db, store_double, apply=True)
    assert report.counts() == {"refused": 2}
    assert report.reasons() == {"source_authority_unavailable": 2}
    assert db.query(ManagedMediaObject).count() == 0 and store_double.staged == []


def test_provisioning_records_exactly_the_owner_decision_and_is_idempotent(registry):
    db, _ = registry
    first = provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    # The dataset grant plus one byte-bound grant per OWNER-approved verified row; the
    # clinician-reviewed and the placeholder rows are not part of the owner's decision.
    assert first.eligible_rows == 2 and len(first.created) == 3
    revisions = db.query(SourcePermissionRevision).filter(
        SourcePermissionRevision.evidence_sha256 == decision.manifest_sha256()).all()
    assert len(revisions) == 3
    assert all(r.authority_basis == "owner_decision" and r.reviewed_by is None and r.recorded_by is None
               for r in revisions)
    allowed = {p["action"] for r in revisions for p in r.snapshot["permissions"]}
    assert allowed == {"storage", "commercial_use", "redistribution"}
    again = provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    assert again.created == [] and len(again.unchanged) == 3
    assert db.query(SourcePermissionGrant).filter(SourcePermissionGrant.id.in_(first.created)).count() == 3


@pytest.mark.parametrize("database_name, environ, reason", [
    ("myrehab_production", STAGING, "database_not_staging"),
    ("myrehab", STAGING, "database_not_staging"),
    ("myrehab_staging", {"DEPLOYMENT_CLASS": "production"}, "deployment_class_production"),
    # An undeclared process is not staging, whatever its label says (S1/ENV-1).
    ("myrehab_staging", {"ENVIRONMENT": "production"}, "deployment_class_not_staging"),
    ("myrehab_staging", {"ENVIRONMENT": "development", "DEPLOYMENT_CLASS": ""}, "deployment_class_not_staging"),
])
def test_production_is_never_granted(registry, database_name, environ, reason):
    db, _ = registry
    assert staging_refusal(database_name, environ) == reason
    with pytest.raises(NotStaging):
        provision(db, database_name=database_name, apply=True, environ=environ)
    assert db.query(SourcePermissionRevision).filter(
        SourcePermissionRevision.evidence_sha256 == decision.manifest_sha256()).count() == 0


def test_dry_run_writes_nothing(registry):
    db, _ = registry
    report = provision(db, database_name="myrehab_staging", apply=False, environ=STAGING)
    assert len(report.created) == 3
    assert db.query(SourcePermissionRevision).filter(
        SourcePermissionRevision.evidence_sha256 == decision.manifest_sha256()).count() == 0


def test_with_the_rights_every_owner_approved_video_registers_once_with_an_audit_row(registry):
    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    dry = _register(db, store_double, apply=False)
    assert dry.counts() == {"would_register": 2} and store_double.staged == []
    report = _register(db, store_double, apply=True)
    assert report.counts() == {"registered": 2}
    db.expire_all()
    for exercise_id in ("OWNER_A", "OWNER_B"):
        row = db.query(ExerciseLibrary).filter_by(exercise_id=exercise_id).one()
        obj = db.get(ManagedMediaObject, row.video_managed_object_id)
        # A PUBLIC object (the owner's grant is public scope), recording the actual Doctor actor.
        assert obj.clinic_id is None and obj.created_by == 2 and obj.content_sha256 == row.video_content_sha256
    for exercise_id in ("CLINICIAN", "PLACEHOLDER"):
        assert db.query(ExerciseLibrary).filter_by(exercise_id=exercise_id).one().video_managed_object_id is None
    audits = db.query(AuditLog).filter_by(event_type="registry.video.register_native_object").all()
    assert sorted(a.resource_id for a in audits) == ["OWNER_A", "OWNER_B"]
    assert all(json.loads(a.detail)["authority_manifest_sha256"] == decision.manifest_sha256() for a in audits)
    rerun = _register(db, store_double, apply=True)
    assert rerun.counts() == {"unchanged": 2} and db.query(ManagedMediaObject).count() == 2
    assert db.query(AuditLog).filter_by(event_type="registry.video.register_native_object").count() == 2


def test_the_grant_covers_plan_delivery_of_exactly_the_approved_bytes(registry):
    """Worker adoption, the Doctor's preview/confirmation and patient playback request CONTENT for a plan."""
    db, _ = registry
    rows = db.query(ExerciseLibrary).all()
    grants = tuple(g for _, _, g in decision.owner_rows(rows))
    _, scope, _ = decision.video_row(next(r for r in rows if r.exercise_id == "OWNER_A"))

    def request(use_scope, content_sha256=scope.content_sha256, **context):
        return PermissionRequest(
            source_id=scope.source_id, dataset_id=scope.dataset_id, resource_id=scope.resource_id,
            resource_version=scope.resource_version, source_uri_sha256=scope.source_uri_sha256,
            content_sha256=content_sha256, actions=CONTENT, use_scope=use_scope, context=UsageContext(**context))

    plan = request("plan", clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)
    assert evaluate_permission(plan, grants, now=AFTER).state == "allowed"
    assert evaluate_permission(request("clinic", clinic_id=1), grants, now=AFTER).state == "allowed"
    # Other bytes under the same address are not the approved file.
    other = request("plan", content_sha256="c" * 64, clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)
    assert evaluate_permission(other, grants, now=AFTER).state != "allowed"
    # Nothing beyond the owner's words: no AI/RAG, no translation, no training.
    from app.features.plan_generation.domain.source_permissions import PermissionAction as A
    rag = plan.model_copy(update={"actions": frozenset({A.AI_RAG})})
    assert evaluate_permission(rag, grants, now=AFTER).state != "allowed"


@pytest.mark.parametrize("url", [
    "https://evil.example/media/exercise-videos/A/A.mp4",
    f"{BASE}/../secret.mp4",
    f"{BASE}/A/A.mp4?x=1",
    "http://staging.uzcure.com/media/exercise-videos/A/A.mp4",
    f"{BASE}/%2e%2e/x.mp4",
])
def test_only_files_below_the_media_root_are_ever_staged(url):
    assert relative_media_path(url, BASE) is None
    assert relative_media_path(f"{BASE}/0467_X/0467_X.mp4", BASE) == "0467_X/0467_X.mp4"


# Owner order 2026-10-12: registration (the resumable command split out of the boot, V1-BOOT)
# is idempotent by content sha256, keeps the V4 identity rows that exist, and reuses a
# byte-identical managed object instead of copying the file again.

def _identity_counts(db):
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    return {
        "assets": db.query(MediaAsset).count(),
        "objects": db.query(ManagedMediaObject).count(),
        "associations": db.query(ExerciseMediaAssociation).count(),
        "audits": db.query(AuditLog).filter_by(event_type="registry.video.register_native_object").count(),
    }


def test_a_second_registration_run_creates_no_asset_object_association_or_audit_row(registry):
    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    assert _register(db, store_double, apply=True).counts() == {"registered": 2}
    first = _identity_counts(db)
    assert first == {"assets": 2, "objects": 2, "associations": 2, "audits": 2}
    staged = len(store_double.staged)
    assert _register(db, store_double, apply=True).counts() == {"unchanged": 2}
    assert _identity_counts(db) == first and len(store_double.staged) == staged


def test_registration_keeps_the_existing_association_and_asset(registry):
    from app.features.plan_generation.infrastructure.library_media import record_association
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    db, store_double = registry
    row = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    association = record_association(db, row)
    db.commit()
    kept = (association.id, association.asset_id, association.review_state, association.created_at)
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    assert _register(db, store_double, apply=True).counts() == {"registered": 2}
    db.expire_all()
    again = db.query(ExerciseMediaAssociation).filter_by(exercise_id="OWNER_A").one()
    assert (again.id, again.asset_id, again.review_state, again.created_at) == kept
    row = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    assert db.get(MediaAsset, again.asset_id).managed_object_id == row.video_managed_object_id


def test_a_byte_identical_managed_object_is_reused_not_copied_again(registry):
    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    assert _register(db, store_double, apply=True).counts() == {"registered": 2}
    row = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    kept = row.video_managed_object_id
    # The link is gone (a restore, a manual repair); the object holding exactly these bytes is not.
    row.video_managed_object_id = None
    db.commit()
    before = _identity_counts(db)
    staged = len(store_double.staged)
    report = _register(db, store_double, apply=True)
    assert sorted(o.result for o in report.outcomes) == ["reused", "unchanged"]
    db.expire_all()
    assert db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one().video_managed_object_id == kept
    assert len(store_double.staged) == staged, "the file was copied again"
    assert _identity_counts(db) == before
    relinks = db.query(AuditLog).filter_by(event_type="registry.video.relink_native_object").all()
    assert [(a.resource_id, json.loads(a.detail)["managed_object_id"]) for a in relinks] == [("OWNER_A", kept)]


def test_the_verification_reads_the_identity_counts_registration_keeps_at_zero(registry):
    from app.features.plan_generation.infrastructure.library_media import library_media_verification
    from app.models.media_asset import MediaAsset

    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    _register(db, store_double, apply=True)
    _register(db, store_double, apply=True)
    clean = _bound_media_verification(db, (2, 1))
    assert {k: v for k, v in clean.items() if not k.endswith("_sample")} == {
        # CLINICIAN is reviewed but outside the owner's decision: no rights, so not resolvable.
        "state": "REVIEWED_VIDEOS_UNRESOLVABLE", "public_objects": 2,
        "reviewed_offerable": 3, "resolvable": 2, "unresolvable": 1, "duplicate_assets": 0,
        "without_approved_association": 1,
        "invalid_public_objects": 0,
        "duplicate_public_objects": 0, "associations_without_object": 0, "objects_without_association": 0,
        "unique_public_contents": 2, "shared_public_content_groups": 0}
    # Lose BOTH actual registration and retained asset edges. Losing only the
    # canonical content-asset pointer leaves the exercise registration reachable.
    row = db.query(ExerciseLibrary).filter_by(exercise_id="OWNER_A").one()
    asset = db.query(MediaAsset).filter_by(content_sha256=row.video_content_sha256).one()
    asset.managed_object_id = None
    lost_object_id = row.video_managed_object_id
    row.video_managed_object_id = None
    db.flush()
    found = _bound_media_verification(db, (2, 1))
    assert found["associations_without_object"] == 1 and found["associations_without_object_sample"] == ["OWNER_A"]
    assert found["objects_without_association"] == 1
    assert found["objects_without_association_sample"] == [lost_object_id]
    db.rollback()


def test_without_a_catalogue_principal_the_object_counts_are_unmeasured_never_zero(registry):
    """ROOT V5. managed_media_objects admits no bypass read, so a reader without a
    verified catalogue principal saw 0 of 959 registered objects on a clone of live
    staging (2026-10-12) and reported them unresolvable, with vacuous zero
    duplicate/orphan counts. Without a principal nothing about objects is claimed."""
    from app.features.plan_generation.infrastructure.library_media import (
        configured_principal,
        library_media_readiness,
        library_media_verification,
    )

    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    _register(db, store_double, apply=True)
    state = library_media_readiness(db, principal=None, alert=False)
    assert (state["state"], state["reason"], state["resolvable"], state["unresolvable"]) == (
        "UNMEASURED", "no_library_media_principal", None, None)
    audit = library_media_verification(db, principal=None)
    assert [audit[k] for k in ("public_objects", "duplicate_public_objects", "objects_without_association")] == [
        None, None, None]
    # A principal that is not a verified member of that clinic is refused, never borrowed.
    # A principal that is named but not bound by the operator command measures nothing.
    from app.scripts.library_media import _bound

    with _bound((3, 1)):
        assert library_media_readiness(db, principal=(2, 1), alert=False)["reason"] == "library_media_principal_not_bound"
    assert _bound_media_readiness(db, (2, 99), alert=False)["reason"] == "library_media_principal_refused"
    assert _bound_media_readiness(db, (2, 1), alert=False)["resolvable"] == 2
    assert configured_principal({"LIBRARY_MEDIA_ACTOR": "2:1"}) == (2, 1)
    assert [configured_principal({"LIBRARY_MEDIA_ACTOR": v}) for v in ("", "1", "0:1", "a:b", "1:2:3")] == [
        None] * 5


def _bound_media_readiness(db, principal, **kwargs):
    """The operator command binds the catalogue principal (app/scripts/library_media._bound)."""
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_readiness(db, principal=principal, **kwargs)


def _bound_media_verification(db, principal, **kwargs):
    from app.features.plan_generation.infrastructure.library_media import library_media_verification
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_verification(db, principal=principal, **kwargs)
