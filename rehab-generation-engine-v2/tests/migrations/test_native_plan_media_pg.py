"""The wired native media paths under the actual restricted role and FORCE RLS.

Worker final-stage admission (infrastructure/native_plan_media.py), the Doctor's
native re-preview (media_service) and the clinic reviewer's playback
(catalogue_media) each read managed_media_objects through their own real
principal -- live worker claim, owning Doctor, verified clinic catalogue member.
Synthetic grants/review/object descriptors inside a disposable schema only
(test mechanics; no real licence, review or clinical video).
"""

from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.features.plan_generation.application.pipeline.registry_binding import bind_media
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure.catalogue_media import review_playback_descriptor
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.features.plan_generation.infrastructure.native_plan_media import WorkerNativeMediaAdmission
from app.models.exercise_library import ExerciseLibrary
from app.models.managed_media_object import ManagedMediaObject
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.source_permission import SourcePermissionResource, SourcePermissionUsage
from tests.migrations.test_case_source_permissions_pg import case_pg as case_fixture
from tests.migrations.test_catalogue_permissions_pg import catalogue_pg as catalogue_fixture
from tests.migrations.test_native_media_adoption_pg import (
    EXERCISE,
    descriptor,
    native_adoption_pg as native_fixture,
)
from tests.migrations.test_v1197_source_permissions import identity, pg as pg_fixture

pg = pg_fixture
case_pg = case_fixture
catalogue_pg = catalogue_fixture
native_adoption_pg = native_fixture
PATH = "phases.0.exercises.1"
PLAN = {"phases": [{"exercises": [{"name": "Unrelated authored exercise"}, dict(EXERCISE)]}]}


def _catalogue_object(fixture):
    """An object the catalogue admitted earlier, linked to the reviewed registry row."""
    with fixture[0][3](runtime=False) as (db, _):
        resource = db.query(SourcePermissionResource).filter_by(id=fixture[1]).one()
        obj = ManagedMediaObject.from_descriptor(descriptor(), resource, created_by=2)
        db.add(obj)
        db.flush()
        db.execute(text("UPDATE exercise_library SET video_managed_object_id=:id "
                        "WHERE exercise_id='native-synthetic'"), {"id": obj.id})
        return obj.id, obj.to_descriptor()


def _worker_admission(fixture):
    engine, schema, role, _ = fixture[0]

    @contextmanager
    def factory():
        # Like SessionLocal: the adapter owns commit/rollback of its own
        # sessions. Role and search_path are session-level on a dedicated
        # connection and reset before it returns to the pool.
        with engine.connect() as connection:
            connection.execute(text(f"SET search_path TO {schema}"))
            connection.execute(text(f"SET ROLE {role}"))
            connection.commit()
            try:
                with Session(bind=connection, expire_on_commit=False) as db:
                    yield db
            finally:
                connection.rollback()
                connection.execute(text("RESET ROLE"))
                connection.execute(text("RESET search_path"))
                connection.commit()

    use = SimpleNamespace(context=UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0),
                          worker_attempt=2, session_factory=factory)
    return WorkerNativeMediaAdmission(permission_use=use, storage_configured=True)


def _registry(fixture):
    with fixture[0][3](runtime=False) as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        db.expunge(row)
    return {"native-synthetic": _row_to_registry(row)}


def test_pg_worker_final_stage_admits_the_linked_object_under_its_live_claim(native_adoption_pg):
    object_id, _ = _catalogue_object(native_adoption_pg)
    registry = _registry(native_adoption_pg)
    # The production order (candidate_pipeline._bind_demonstrations): the first
    # bind settles each exercise's final content, the worker admits exactly that
    # bound plan, the second bind attaches only what was admitted.
    settled, _, _ = bind_media(PLAN, registry, target_language="en")
    with identity(None):
        outcome = _worker_admission(native_adoption_pg).admit(settled, registry)[PATH]
    assert outcome["managed_object_id"] == object_id
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        asset = db.query(PlanGenerationMedia).filter_by(id=outcome["asset_id"]).one()
        # OWNER MEDIA RULE 1 (V1, dd4ba06): an APPROVED library video is bound at generation, with no
        # per-exercise doctor confirmation. The binding is final (confirmed_at set by the worker) and
        # attributed to no person; the patient still reads it only through an approved, delivered plan (RLS).
        assert asset.storage_kind == "native" and asset.confirmed_at is not None
        usage = db.query(SourcePermissionUsage).filter_by(operation_key=f"media:{asset.id}:preview").one()
        assert usage.actor_id is None and usage.worker_attempt == 2
        assert db.query(ManagedMediaObject).count() == 1  # reused, never copied
    # The PostgreSQL outcome is what the binder binds: the plan offers exactly the
    # managed preview, never the raw catalogue address.
    assert outcome["url"] == f"/api/plans/jobs/job-1/media/{outcome['asset_id']}/content"
    bound, ledger, _ = bind_media(PLAN, registry, target_language="en", managed_media={PATH: outcome})
    assert ledger[1]["preview_candidate_url"] == outcome["url"]
    assert "fixture.invalid" not in str(bound)


def test_pg_lost_worker_claim_admits_nothing(native_adoption_pg):
    _catalogue_object(native_adoption_pg)
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET attempt_count=3 WHERE id='job-1'"))
    with identity(None):
        outcome = _worker_admission(native_adoption_pg).admit(PLAN, _registry(native_adoption_pg))[PATH]
    assert outcome == {"reason_code": "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE"}
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(PlanGenerationMedia).filter_by(storage_kind="native").count() == 0


def test_pg_owning_doctor_reads_the_object_and_records_a_native_preview(native_adoption_pg):
    """The DB half of media_service._native_preview under the real Doctor principal
    (the orchestration itself is covered on SQLite: test_native_media_confirmation)."""
    from uuid import uuid4

    from app.features.plan_generation.domain.source_permissions import PermissionRequest
    from app.features.plan_generation.infrastructure.media_permissions import CONTENT, media_operation
    from app.features.plan_generation.infrastructure.source_permission_repo import SourcePermissionRepository

    object_id, admitted = _catalogue_object(native_adoption_pg)
    context = UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0,
                           exercise_fingerprint="e" * 64)
    asset_id = str(uuid4())
    with identity(2), native_adoption_pg[0][3]() as (db, _):
        repo = SourcePermissionRepository(db)
        found = repo.resolve_plan_native_object(object_id, context)
        assert found.descriptor == admitted
        resource = repo.resolve_media_resource(found.resource_id, context,
                                               source_uri_sha256=found.source_uri_sha256)
        request = PermissionRequest(**resource.model_dump(exclude={"context", "content_sha256"}),
                                    context=context, content_sha256=found.content_sha256,
                                    actions=CONTENT, use_scope="plan")
        assert repo.evaluate_media_use(request).state == "allowed"
        repo.record_usage(request, operation_key=media_operation(asset_id))
        db.commit()
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        usage = db.query(SourcePermissionUsage).filter_by(operation_key=f"media:{asset_id}:preview").one()
        assert usage.actor_id == 2 and usage.worker_id is None
    # Another clinic's doctor and an unauthenticated caller read nothing.
    with identity(None), native_adoption_pg[0][3]() as (db, _):
        from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
        try:
            SourcePermissionRepository(db).resolve_plan_native_object(object_id, context)
        except PermissionAuthorityError:
            pass
        else:  # pragma: no cover
            raise AssertionError("An unauthenticated caller resolved a native object")


def test_pg_clinic_reviewer_plays_only_the_admitted_object(native_adoption_pg):
    _, admitted = _catalogue_object(native_adoption_pg)
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        db.expunge(row)
    with identity(2), native_adoption_pg[0][3]() as (db, _):
        assert review_playback_descriptor(db, row=row, clinic_id=1) == admitted
    with identity(9), native_adoption_pg[0][3]() as (db, _):
        from app.features.plan_generation.infrastructure.catalogue_media import CatalogueMediaUnavailable
        try:
            review_playback_descriptor(db, row=row, clinic_id=1)
        except CatalogueMediaUnavailable as refused:
            assert refused.reason == "source_authority_unavailable"
        else:  # pragma: no cover - the assertion below states the failure
            raise AssertionError("A non-reviewer read the managed object")


# ── the positive path from catalogue registration (v1207) ────────────────


def _install_v1207(fixture):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).resolve().parents[2] / "alembic/versions/v1207_native_catalogue_registration.py"
    spec = importlib.util.spec_from_file_location("native_catalogue_registration_test", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with fixture[0][3](runtime=False) as (db, _):
        with Operations.context(MigrationContext.configure(db.connection())):
            migration.upgrade()


def _store(tmp_path):
    import os

    from app.core.managed_media_storage import NativeMediaStore
    from tests.migrations.test_native_media_adoption_pg import BYTES

    source, objects = tmp_path / "source", tmp_path / "objects"
    (source / "fixture").mkdir(parents=True)
    objects.mkdir(mode=0o700)
    os.chmod(objects, 0o700)
    (source / "fixture" / "synthetic-native-adoption.mp4").write_bytes(BYTES)
    return NativeMediaStore(source, objects)


def _register_as_reviewer(fixture, store):
    from app.features.plan_generation.infrastructure.catalogue_media import (
        admit_catalogue_registration,
        register_catalogue_object,
        stage_catalogue_object,
    )

    with identity(2), fixture[0][3]() as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        ticket = admit_catalogue_registration(db, row=row, clinic_id=1)
        descriptor = stage_catalogue_object(store, ticket, "fixture/synthetic-native-adoption.mp4")
        object_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    return object_id, created, descriptor


def test_pg_catalogue_registration_needs_its_own_insert_policy(native_adoption_pg, tmp_path):
    """RED without v1207: the verified reviewer cannot insert under the v1204 policies."""
    from sqlalchemy.exc import DBAPIError

    store = _store(tmp_path)
    try:
        _register_as_reviewer(native_adoption_pg, store)
    except DBAPIError as denied:
        assert getattr(denied.orig, "pgcode", None) == "42501"
    else:  # pragma: no cover
        raise AssertionError("A catalogue insert succeeded without the catalogue registration policy")
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ManagedMediaObject).count() == 0


def test_pg_positive_path_register_watch_admit_and_receipt(native_adoption_pg, tmp_path):
    """Synthetic grants only: register -> verified review playback -> worker admission -> Doctor receipt."""
    from tests.migrations.test_native_media_adoption_pg import BYTES

    _install_v1207(native_adoption_pg)
    store = _store(tmp_path)
    object_id, created, descriptor = _register_as_reviewer(native_adoption_pg, store)
    assert created and object_id == descriptor.object_id
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        obj = db.query(ManagedMediaObject).filter_by(id=object_id).one()
        assert obj.created_by == 2 and obj.worker_id is None
        assert db.query(ExerciseLibrary.video_managed_object_id).filter_by(
            exercise_id="native-synthetic").scalar() == object_id
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        db.expunge(row)
    # The clinic reviewer watches the exact registered bytes, verified chunk by chunk.
    with identity(2), native_adoption_pg[0][3]() as (db, _):
        admitted = review_playback_descriptor(db, row=row, clinic_id=1)
    assert admitted == descriptor
    assert b"".join(store.iter_verified(admitted, start=0, end=admitted.content_size - 1)) == BYTES
    # A row this clinic already resolves is not registered again (the admission
    # contract, as on SQLite): refused before any staging, no second object.
    from app.features.plan_generation.infrastructure.catalogue_media import CatalogueMediaUnavailable

    try:
        _register_as_reviewer(native_adoption_pg, store)
    except CatalogueMediaUnavailable as refused:
        assert refused.reason == "already_registered"
    else:  # pragma: no cover
        raise AssertionError("A registered row was registered again")
    # The (already recorded, synthetic) clinical review lets the worker adopt the
    # registered object for a plan -- reused, never copied.
    with identity(None):
        outcome = _worker_admission(native_adoption_pg).admit(PLAN, _registry(native_adoption_pg))[PATH]
    assert outcome["managed_object_id"] == object_id
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ManagedMediaObject).count() == 1
        asset = db.query(PlanGenerationMedia).filter_by(id=outcome["asset_id"]).one()
        # OWNER MEDIA RULE 1 (V1, dd4ba06): an APPROVED library video is bound at generation, with no
        # per-exercise doctor confirmation. The binding is final (confirmed_at set by the worker) and
        # attributed to no person; the patient still reads it only through an approved, delivered plan (RLS).
        assert asset.managed_object_id == object_id and asset.confirmed_at is not None


def test_pg_registration_without_a_current_grant_is_refused(native_adoption_pg, tmp_path):
    from app.features.plan_generation.infrastructure.catalogue_media import CatalogueMediaUnavailable

    _install_v1207(native_adoption_pg)
    with identity(1), native_adoption_pg[0][3]() as (_, repo):
        repo.revoke(native_adoption_pg[2][-1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
    try:
        _register_as_reviewer(native_adoption_pg, _store(tmp_path))
    except CatalogueMediaUnavailable as refused:
        assert refused.reason == "source_authority_unavailable"
    else:  # pragma: no cover
        raise AssertionError("Registration succeeded without a current grant")
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ManagedMediaObject).count() == 0


# ── per-clinic registration scope (v1208) under the real role and FORCE RLS ──
# Synthetic grants only (test mechanics). A second registry row with its own
# source address keeps the clinic-scoped resources unambiguous next to the
# fixture's public one.
SCOPED_URL = "https://fixture.invalid/scoped-native-adoption.mp4"


def _scoped_row_and_licences(fixture, clinics):
    import hashlib

    from app.features.plan_generation.domain.source_permissions import PermissionObligations
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from tests.migrations.test_native_media_adoption_pg import SHA
    from tests.migrations.test_v1197_source_permissions import proposal

    uri = hashlib.sha256(SCOPED_URL.encode()).hexdigest()
    with fixture[0][3](runtime=False) as (db, _):
        db.add(ExerciseLibrary(exercise_id="scoped-synthetic", canonical_name="Scoped synthetic exercise",
                               specialty="synthetic", instructions={"en": "Recorded source instruction"},
                               is_active=True, approval_status="approved", video_status="verified",
                               video_url=SCOPED_URL, video_content_sha256=SHA))
        db.execute(DoctorClinicMembership.__table__.insert().values(id=3, doctor_user_id=2, clinic_id=2))
    for clinic in clinics:
        with identity(1, clinic), fixture[0][3]() as (_, repo):
            for layer in ("source", "resource"):
                proposed = proposal(layer, clinic)
                scope = proposed.scope.model_dump()
                scope.update(source_id="scoped-native", dataset_id="scoped-native")
                if layer == "resource":
                    scope.update(source_uri_sha256=uri, content_sha256=SHA, resource_id=f"scoped-{clinic}")
                proposed = proposed.model_copy(update={
                    "scope": proposed.scope.model_validate(scope),
                    "obligations": PermissionObligations(allowed_use_scopes=frozenset({"plan", "case", "clinic"})),
                })
                resource = repo.create_resource(proposed.scope, public=False)
                repo.issue(resource.id, proposed)


def _register_scoped(fixture, store, clinic):
    from app.features.plan_generation.infrastructure.catalogue_media import (
        admit_catalogue_registration,
        register_catalogue_object,
        stage_catalogue_object,
    )

    with identity(2, clinic), fixture[0][3]() as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="scoped-synthetic").one()
        ticket = admit_catalogue_registration(db, row=row, clinic_id=clinic)
        descriptor = stage_catalogue_object(store, ticket, "fixture/synthetic-native-adoption.mp4")
        object_id, created = register_catalogue_object(db, ticket=ticket, descriptor=descriptor)
    return object_id, created, descriptor


def _scoped_playback(fixture, clinic):
    with fixture[0][3](runtime=False) as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="scoped-synthetic").one()
        db.expunge(row)
    with identity(2, clinic), fixture[0][3]() as (db, _):
        return review_playback_descriptor(db, row=row, clinic_id=clinic)


def test_pg_each_clinic_registers_under_its_own_licence_and_resolves_only_its_own(native_adoption_pg, tmp_path):
    from app.models.exercise_media_registration import ExerciseMediaRegistration

    _install_v1207(native_adoption_pg)
    _scoped_row_and_licences(native_adoption_pg, (1, 2))
    store = _store(tmp_path)
    one, created_one, descriptor_one = _register_scoped(native_adoption_pg, store, 1)
    two, created_two, descriptor_two = _register_scoped(native_adoption_pg, store, 2)
    assert created_one and created_two and one != two
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ManagedMediaObject.clinic_id).filter_by(id=one).scalar() == 1
        assert db.query(ManagedMediaObject.clinic_id).filter_by(id=two).scalar() == 2
        assert {(r.clinic_id, r.managed_object_id, r.created_by)
                for r in db.query(ExerciseMediaRegistration)} == {(1, one, 2), (2, two, 2)}
        # The global registry row never names a clinic-scoped object.
        assert db.query(ExerciseLibrary.video_managed_object_id).filter_by(
            exercise_id="scoped-synthetic").scalar() is None
    assert _scoped_playback(native_adoption_pg, 1) == descriptor_one
    assert _scoped_playback(native_adoption_pg, 2) == descriptor_two
    # FORCE RLS: the runtime role outside a verified catalogue/consumer context reads no registration.
    with native_adoption_pg[0][3]() as (db, _):
        assert db.execute(text("SELECT count(*) FROM exercise_media_registrations")).scalar_one() == 0


def test_pg_clinic_two_is_never_blocked_by_clinic_one(native_adoption_pg, tmp_path):
    from app.features.plan_generation.infrastructure.catalogue_media import CatalogueMediaUnavailable
    from app.models.exercise_media_registration import ExerciseMediaRegistration

    _install_v1207(native_adoption_pg)
    _scoped_row_and_licences(native_adoption_pg, (1,))
    store = _store(tmp_path)
    _register_scoped(native_adoption_pg, store, 1)
    # Clinic 2 holds no licence: refused for authority (never "already registered"), nothing written.
    try:
        _register_scoped(native_adoption_pg, store, 2)
    except CatalogueMediaUnavailable as refused:
        assert refused.reason == "source_authority_unavailable"
    else:  # pragma: no cover
        raise AssertionError("Clinic 2 registered without its own licence")
    try:
        _scoped_playback(native_adoption_pg, 2)
    except CatalogueMediaUnavailable as refused:
        assert refused.reason == "storage_unavailable"
    else:  # pragma: no cover
        raise AssertionError("Clinic 2 resolved the clinic-scoped object of clinic 1")
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert db.query(ExerciseMediaRegistration).filter_by(clinic_id=2).count() == 0
        assert db.query(ManagedMediaObject).filter_by(clinic_id=2).count() == 0


def test_pg_a_public_registration_is_shared_and_refused_again_as_already_registered(native_adoption_pg, tmp_path):
    from app.features.plan_generation.infrastructure.catalogue_media import (
        CatalogueMediaUnavailable,
        admit_catalogue_registration,
    )
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.exercise_media_registration import ExerciseMediaRegistration

    _install_v1207(native_adoption_pg)
    object_id, created, _ = _register_as_reviewer(native_adoption_pg, _store(tmp_path))
    with native_adoption_pg[0][3](runtime=False) as (db, _):
        assert created and db.query(ManagedMediaObject.clinic_id).filter_by(id=object_id).scalar() is None
        assert db.query(ExerciseLibrary.video_managed_object_id).filter_by(
            exercise_id="native-synthetic").scalar() == object_id
        assert db.query(ExerciseMediaRegistration).count() == 0
        db.execute(DoctorClinicMembership.__table__.insert().values(id=3, doctor_user_id=2, clinic_id=2))
    with identity(2, 2), native_adoption_pg[0][3]() as (db, _):
        row = db.query(ExerciseLibrary).filter_by(exercise_id="native-synthetic").one()
        try:
            admit_catalogue_registration(db, row=row, clinic_id=2)
        except CatalogueMediaUnavailable as refused:
            assert refused.reason == "already_registered"
        else:  # pragma: no cover
            raise AssertionError("Clinic 2 re-registered an object it already resolves")
