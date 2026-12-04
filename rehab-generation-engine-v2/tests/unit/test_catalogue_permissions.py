"""Real ORM clinic review authority; no fabricated patient/job or external IO."""

import pytest
from sqlalchemy import text

from app.db.rls_session import set_current_user, reset_current_user
from app.features.plan_generation.domain.source_permissions import (
    PermissionObligations, PermissionRequest, UsageContext,
)
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.models.doctor import Doctor
from app.models.doctor_review import DoctorReview
from app.models.doctor_clinic_membership import DoctorClinicMembership
from tests.unit.test_source_permission_repository import store as base_store, draft, NOW
from tests.fixture_schema import create_tables

store = base_store


def request(**updates):
    return PermissionRequest(
        **dict(source_id="source", dataset_id="dataset", resource_id="record",
               resource_version="v1", source_uri_sha256="a"*64, content_sha256="b"*64,
               actions=frozenset(p.action for p in draft().permissions), use_scope="clinic",
               context=UsageContext(clinic_id=1), **updates)
    )


def seed(repo, *, scopes=frozenset({"clinic"})):
    issued = []
    for layer in ("source", "resource"):
        proposal = draft(layer).model_copy(update={
            "scope": draft(layer).scope.model_copy(update={"context": UsageContext(clinic_id=1)}),
            "obligations": PermissionObligations(allowed_use_scopes=scopes),
        })
        row = repo.create_resource(proposal.scope.model_copy(update={"context": UsageContext()}), public=True)
        issued.append(repo.issue(row.id, proposal))
    return issued


@pytest.fixture
def catalogue(store, monkeypatch):
    db, repo = store
    from app.features.plan_generation.infrastructure.catalogue_permissions import CatalogueSourcePermissions

    # THE SYNTHETIC CATALOGUE'S CLOCK IS NOW. Its grants are valid NOW +/- 1 day
    # (test_source_permission_repository.draft), and the production registration
    # path builds its own evaluator without a clock (catalogue_media.
    # admit_catalogue_registration), i.e. on the wall clock: every test through it
    # expired at 2026-10-09T00:00Z (permission_expired), a date bomb, not a fact
    # about the code under test. Only an evaluator built without a clock is pinned.
    original = CatalogueSourcePermissions.__init__

    def on_the_catalogue_clock(self, db, *, clock=None):
        original(self, db, clock=clock or (lambda: NOW))

    monkeypatch.setattr(CatalogueSourcePermissions, "__init__", on_the_catalogue_clock)
    db.execute(text("ALTER TABLE clinics ADD COLUMN is_active boolean DEFAULT TRUE"))
    create_tables(db.connection(), Doctor)
    create_tables(db.connection(), DoctorReview)
    create_tables(db.connection(), DoctorClinicMembership)
    db.execute(Doctor.__table__.insert().values(user_id=2, is_verified=True))
    db.execute(DoctorClinicMembership.__table__.insert().values(doctor_user_id=2, clinic_id=1))
    grants = seed(repo)
    adapter = CatalogueSourcePermissions(db, clock=lambda: NOW)
    token = set_current_user(2)
    try:
        yield db, repo, adapter, grants
    finally:
        reset_current_user(token)


def test_actual_catalogue_review_uses_clinic_grants_without_fabricated_job(catalogue):
    db, _, adapter, _ = catalogue
    scope = adapter.resolve_resource(None, clinic_id=1, source_uri_sha256="a"*64)
    assert scope.resource_id == "record" and scope.content_sha256 == "b"*64
    assert adapter.evaluate_use(request()).state == "allowed"
    assert db.execute(text("SELECT count(*) FROM source_permission_usage")).scalar_one() == 0


@pytest.mark.parametrize("mutation", [
    "UPDATE users SET is_active=FALSE WHERE id=2",
    "UPDATE users SET role='admin' WHERE id=2",
    "UPDATE doctors SET is_verified=FALSE WHERE user_id=2",
    "DELETE FROM doctors WHERE user_id=2",
    "UPDATE doctor_clinic_memberships SET status='left',left_at=CURRENT_TIMESTAMP WHERE doctor_user_id=2",
    "UPDATE doctor_clinic_memberships SET status='suspended' WHERE doctor_user_id=2",
    "UPDATE doctor_clinic_memberships SET clinic_id=2 WHERE doctor_user_id=2",
    "UPDATE clinics SET is_active=FALSE WHERE id=1",
])
def test_catalogue_rechecks_actual_actor_membership_and_clinic(catalogue, mutation):
    db, _, adapter, _ = catalogue
    assert adapter.evaluate_use(request()).state == "allowed"
    db.execute(text(mutation))
    with pytest.raises(PermissionAuthorityError):
        adapter.evaluate_use(request())


@pytest.mark.parametrize("actor", [None, 999, 3])
def test_catalogue_never_accepts_missing_or_non_doctor_principal(catalogue, actor):
    _, _, adapter, _ = catalogue
    token = set_current_user(actor)
    try:
        with pytest.raises(PermissionAuthorityError):
            adapter.evaluate_use(request())
    finally:
        reset_current_user(token)


@pytest.mark.parametrize("context", [
    UsageContext(clinic_id=2), UsageContext(clinic_id=1, patient_id=10),
    UsageContext(clinic_id=1, job_id="job-1"), UsageContext(clinic_id=1, plan_revision=0),
    UsageContext(clinic_id=1, exercise_fingerprint="f"*64),
])
def test_catalogue_does_not_borrow_job_patient_or_other_clinic_authority(catalogue, context):
    _, _, adapter, _ = catalogue
    with pytest.raises(PermissionAuthorityError):
        adapter.evaluate_use(request().model_copy(update={"context": context}))


def test_catalogue_rechecks_revoked_grant_even_in_same_session(catalogue):
    _, repo, adapter, grants = catalogue
    assert adapter.evaluate_use(request()).state == "allowed"
    token = set_current_user(1)
    try:
        repo.revoke(grants[-1].grant_id, expected_revision=1, reason_reference="synthetic-withdrawal")
    finally:
        reset_current_user(token)
    with pytest.raises(PermissionAuthorityError, match="revoked"):
        adapter.evaluate_use(request())


def test_catalogue_measured_bytes_and_nonempty_actions_are_mandatory(catalogue):
    _, _, adapter, _ = catalogue
    for update in ({"content_sha256":"f"*64}, {"actions":frozenset()}, {"content_sha256":None}):
        with pytest.raises(PermissionAuthorityError):
            adapter.evaluate_use(request().model_copy(update=update))


def test_plan_only_authority_does_not_silently_expand_to_catalogue(store):
    db, repo = store
    seed(repo, scopes=frozenset({"plan"}))
    with pytest.raises(PermissionAuthorityError):
        repo._current_decision(request())
