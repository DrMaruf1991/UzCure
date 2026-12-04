"""Real ORM persistence and authenticated-context boundary; no network."""

from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import Column, Integer, MetaData, String, Boolean, Table, DateTime, create_engine
from sqlalchemy.orm import Session
from app.db.rls_session import (
    set_current_user,
    set_current_clinic,
    reset_current_user,
    reset_current_clinic,
)
from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    GrantScope,
    PermissionAction,
    PermissionObligations,
    UsageContext,
    PermissionRequest,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionDraft,
    SourcePermissionRepository,
    PermissionAuthorityError,
    PermissionRevisionConflict,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from sqlalchemy import text
from app.models.source_permission import (
    SourcePermissionResource,
    SourcePermissionGrant,
    SourcePermissionRevision,
    SourcePermissionEvent,
    SourcePermissionUsage,
    SourcePermissionDependency,
)
from tests.fixture_schema import copy_tables

NOW = datetime(2026, 10, 8, tzinfo=timezone.utc)
MODELS = (
    SourcePermissionResource,
    SourcePermissionGrant,
    SourcePermissionRevision,
    SourcePermissionEvent,
    SourcePermissionUsage,
    SourcePermissionDependency,
)


@pytest.fixture
def store():
    metadata = MetaData()
    Table("clinics", metadata, Column("id", Integer, primary_key=True))
    Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("role", String),
        Column("is_active", Boolean),
    )
    Table(
        "patients", metadata, Column("id", Integer, primary_key=True), Column("clinic_id", Integer),
        Column("source_permission_erased_at", DateTime(timezone=True))
    )
    Table(
        "plan_generation_jobs",
        metadata,
        Column("id", String, primary_key=True),
        Column("doctor_id", Integer),
        Column("patient_id", Integer),
        Column("clinic_id", Integer),
        Column("edit_count", Integer),
        Column("status", String),
        Column("worker_id", String),
        Column("attempt_count", Integer),
        Column("heartbeat_at", DateTime(timezone=True)),
        Column("updated_at", DateTime(timezone=True)),
    )
    for model in MODELS:
        copy_tables(metadata, model)
    engine = create_engine("sqlite://")
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(metadata.tables["clinics"].insert(), [{"id": 1}, {"id": 2}])
        connection.execute(
            metadata.tables["users"].insert(),
            [
                {"id": 1, "role": "admin", "is_active": True},
                {"id": 2, "role": "doctor", "is_active": True},
                {"id": 3, "role": "clinic_admin", "is_active": True},
            ],
        )
        connection.execute(metadata.tables["patients"].insert(), [{"id": 10, "clinic_id": 1}])
        connection.execute(
            metadata.tables["plan_generation_jobs"].insert(),
            [
                dict(
                    id="job-1",
                    doctor_id=2,
                    patient_id=10,
                    clinic_id=1,
                    edit_count=0,
                    status="succeeded",
                    worker_id=None,
                    attempt_count=1,
                    heartbeat_at=NOW,
                )
            ],
        )
    user = set_current_user(1)
    clinic = set_current_clinic(1)
    with Session(engine) as db:
        yield db, SourcePermissionRepository(db, clock=lambda: NOW)
    reset_current_user(user)
    reset_current_clinic(clinic)
    engine.dispose()


def _window():
    """The synthetic grant's validity: it contains both the fixed reference instant NOW
    (repositories built with clock=NOW) and the moment the test RUNS (product code that
    builds its own repository reads the real clock: catalogue media, registration,
    review playback). Anchoring it to NOW alone expired every such fixture at
    2026-10-09T00:00Z and turned 14 catalogue tests red with permission_expired. The
    clock is read here, when the test runs, never at import (test_no_clock_is_read_at_import).
    """
    current = datetime.now(timezone.utc)
    return min(NOW, current) - timedelta(days=1), max(NOW, current) + timedelta(days=1)


def draft(layer="resource", *, private=False):
    context = (
        UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)
        if private
        else UsageContext()
    )
    return PermissionDraft(
        layer=layer,
        scope=GrantScope(
            source_id="source",
            dataset_id="dataset",
            context=context,
            **(
                dict(
                    resource_id="record",
                    resource_version="v1",
                    source_uri_sha256="a" * 64,
                    content_sha256="b" * 64,
                )
                if layer == "resource"
                else {}
            ),
        ),
        state="approved",
        valid_from=_window()[0],
        expires_at=_window()[1],
        permissions=tuple(ActionPermission(action=a, effect="allow") for a in PermissionAction),
        obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
        authority_basis="reviewed_terms",
        evidence_reference="controlled-evidence",
        evidence_sha256="c" * 64,
        reason_reference="controlled-review-reason",
    )


def test_actual_admin_records_durable_identity_without_fabricating_a_reviewer(store):
    db, repo = store
    proposal = draft()
    resource = repo.create_resource(proposal.scope, public=True)
    issued = repo.issue(resource.id, proposal)
    db.commit()
    row = db.query(SourcePermissionRevision).one()
    assert row.grant_id == issued.grant_id and row.revision == 1
    assert row.reviewed_by == 1 and row.snapshot.get("authority") is None
    assert row.evidence_reference == "controlled-evidence"
    assert db.query(SourcePermissionEvent).one().actor_id == 1


@pytest.mark.parametrize("clinical", [
    {"patient_id":10}, {"job_id":"job-1"}, {"plan_revision":0},
    {"exercise_fingerprint":"f"*64},
])
def test_resource_registration_never_silently_discards_patient_ownership(store, clinical):
    db, repo = store
    scope = draft().scope.model_copy(update={
        "context":UsageContext(clinic_id=1,**clinical),
    })
    with pytest.raises(PermissionAuthorityError,match="Resource registration"):
        repo.create_resource(scope,public=False)
    assert db.query(SourcePermissionResource).count() == 0


def test_private_catalogue_resource_keeps_clinic_ownership_without_patient_scope(store):
    _, repo = store
    scope = draft().scope.model_copy(update={"context":UsageContext(clinic_id=1)})
    row = repo.create_resource(scope,public=False)
    assert row.clinic_id == 1 and row.scope_key == "clinic:1"
    assert row.resource_id == scope.resource_id


def test_admin_read_returns_current_revision_without_changing_history(store):
    db, repo = store
    issued = seed(repo, private=True)[1]
    assert repo.read_grant(issued.grant_id) == issued
    revoked = repo.revoke(issued.grant_id, expected_revision=1, reason_reference="withdrawal")
    assert repo.read_grant(issued.grant_id) == revoked
    assert db.query(SourcePermissionRevision).count() == 3
    assert db.query(SourcePermissionEvent).count() == 3


@pytest.mark.parametrize("actor", [None, 2, 3, 999])
def test_admin_read_rechecks_actual_authenticated_actor(store, actor):
    _, repo = store
    grant = seed(repo)[1]
    token = set_current_user(actor)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.read_grant(grant.grant_id)
    finally:
        reset_current_user(token)


def request(**changes):
    return PermissionRequest(
        source_id="source",
        dataset_id="dataset",
        resource_id="record",
        resource_version="v1",
        source_uri_sha256="a" * 64,
        content_sha256="b" * 64,
        actions=frozenset({PermissionAction.STORAGE}),
        use_scope="plan",
        context=UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0),
    ).model_copy(update=changes)


def seed(repo, *, private=False):
    grants = []
    for layer in ("source", "resource"):
        proposed = draft(layer, private=private)
        resource_scope = proposed.scope.model_copy(update={
            "context":UsageContext(clinic_id=1) if private else UsageContext(),
        })
        resource = repo.create_resource(resource_scope, public=not private)
        grants.append(repo.issue(resource.id, proposed))
    return grants


@pytest.mark.parametrize("actor", [None, 2, 3, 999, True])
def test_only_actual_active_platform_admin_can_create_authority(store, actor):
    db, repo = store
    token = set_current_user(actor)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.create_resource(draft().scope, public=True)
        assert db.query(SourcePermissionResource).count() == 0
    finally:
        reset_current_user(token)


def test_disabled_admin_is_not_authority(store):
    db, repo = store
    db.execute(text("UPDATE users SET is_active=FALSE WHERE id=1"))
    with pytest.raises(PermissionAuthorityError):
        repo.create_resource(draft().scope, public=True)


def test_no_default_or_partial_evidence_is_promoted_to_approved(store):
    db, repo = store
    proposed = draft().model_copy(
        update=dict(authority_basis=None, evidence_reference=None, evidence_sha256=None)
    )
    resource = repo.create_resource(proposed.scope, public=True)
    with pytest.raises(PermissionAuthorityError):
        repo.issue(resource.id, proposed)
    assert db.query(SourcePermissionGrant).count() == 0


def test_missing_permissions_are_unknown_and_leave_no_receipt(store):
    db, repo = store
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="permission_missing"):
            repo.record_usage(request(), operation_key="fetch")
        assert db.query(SourcePermissionUsage).count() == 0
    finally:
        reset_current_user(token)


def test_current_doctor_use_is_durable_exact_and_replay_is_idempotent(store):
    db, repo = store
    grants = seed(repo)
    token = set_current_user(2)
    try:
        row = repo.record_usage(request(), operation_key="store")
        db.commit()
        repeated = repo.record_usage(request(), operation_key="store")
        assert row.id == repeated.id and row.actor_id == 2 and row.worker_id is None
        assert {(d.grant_id, d.grant_revision) for d in db.query(SourcePermissionDependency)} == {
            (g.grant_id, 1) for g in grants
        }
        assert db.query(SourcePermissionUsage).count() == 1
        raw = db.execute(text("SELECT request_snapshot FROM source_permission_usage")).scalar()
        assert "job-1" not in raw and "record" not in raw
    finally:
        reset_current_user(token)


@pytest.mark.parametrize(
    "changes",
    [
        {"content_sha256": "d" * 64},
        {"resource_version": "v2"},
        {"source_id": "unreviewed"},
        {"context": UsageContext(clinic_id=2, patient_id=10, job_id="job-1", plan_revision=0)},
        {"context": UsageContext(clinic_id=1, patient_id=11, job_id="job-1", plan_revision=0)},
        {"context": UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=1)},
        {"actions": frozenset()},
        {"use_scope": "shared"},
    ],
)
def test_usage_cannot_change_bytes_source_clinic_patient_or_revision(store, changes):
    db, repo = store
    seed(repo)
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(**changes), operation_key="store")
        assert db.query(SourcePermissionUsage).count() == 0
    finally:
        reset_current_user(token)


def test_same_operation_cannot_change_requested_actions(store):
    _, repo = store
    seed(repo)
    token = set_current_user(2)
    try:
        repo.record_usage(request(), operation_key="store")
        with pytest.raises(PermissionRevisionConflict):
            repo.record_usage(
                request(actions=frozenset({PermissionAction.AI_RAG})), operation_key="store"
            )
    finally:
        reset_current_user(token)


def test_revocation_appends_history_and_invalidates_replay(store):
    db, repo = store
    grants = seed(repo)
    token = set_current_user(2)
    original = repo.record_usage(request(), operation_key="store")
    reset_current_user(token)
    revoked = repo.revoke(grants[1].grant_id, expected_revision=1, reason_reference="withdrawal")
    assert revoked.revision == 2 and revoked.state == "revoked"
    assert db.query(SourcePermissionRevision).count() == 3
    assert db.query(SourcePermissionUsage).one().id == original.id
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="revoked"):
            repo.record_usage(request(), operation_key="store")
    finally:
        reset_current_user(token)


def test_new_deny_grant_is_in_complete_snapshot(store):
    db, repo = store
    seed(repo)
    proposed = draft().model_copy(
        update={"permissions": (ActionPermission(action=PermissionAction.STORAGE, effect="deny"),)}
    )
    resource = repo.create_resource(proposed.scope, public=True)
    repo.issue(resource.id, proposed)
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(), operation_key="store")
    finally:
        reset_current_user(token)


def test_stale_revision_cannot_revoke_twice(store):
    db, repo = store
    grant = seed(repo)[1]
    repo.revoke(grant.grant_id, expected_revision=1, reason_reference="withdrawal")
    with pytest.raises(PermissionRevisionConflict):
        repo.revoke(grant.grant_id, expected_revision=1, reason_reference="again")
    assert db.query(SourcePermissionRevision).count() == 3


def test_private_grant_on_public_resource_stays_private(store):
    db, repo = store
    resource = repo.create_resource(draft().scope, public=True)
    grant = repo.issue(resource.id, draft(private=True))
    assert grant.scope.context.clinic_id == 1
    assert db.query(SourcePermissionGrant).one().scope_key == "clinic:1"
    assert db.query(SourcePermissionRevision).one().clinic_id == 1
    assert db.query(SourcePermissionEvent).one().clinic_id == 1


def test_public_resource_rejects_patient_scope(store):
    _, repo = store
    with pytest.raises(PermissionAuthorityError):
        repo.create_resource(draft(private=True).scope, public=True)


def test_grant_cannot_move_from_private_to_public(store):
    _, repo = store
    resource = repo.create_resource(draft().scope.model_copy(update={
        "context":UsageContext(clinic_id=1),
    }), public=False)
    with pytest.raises(PermissionAuthorityError):
        repo.issue(resource.id, draft())


def test_supersession_cannot_extend_scope_or_change_tenant(store):
    db, repo = store
    resource = repo.create_resource(draft().scope, public=True)
    grant = repo.issue(resource.id, draft(private=True))
    with pytest.raises(PermissionAuthorityError):
        repo.issue(resource.id, draft(), grant_id=grant.grant_id, expected_revision=1)
    assert db.query(SourcePermissionRevision).count() == 1


def test_revoker_is_recorded_without_inventing_original_rights_reviewer(store):
    db, repo = store
    grant = seed(repo)[1]
    db.execute(text("INSERT INTO users (id,role,is_active) VALUES (4,'admin',TRUE)"))
    token = set_current_user(4)
    try:
        revoked = repo.revoke(grant.grant_id, expected_revision=1, reason_reference="withdrawal")
    finally:
        reset_current_user(token)
    assert revoked.authority.reviewed_by == "1"
    row = db.query(SourcePermissionRevision).filter_by(grant_id=grant.grant_id, revision=2).one()
    assert row.reviewed_by == 1 and row.recorded_by == 4
    assert (
        db.query(SourcePermissionEvent)
        .filter_by(grant_id=grant.grant_id, revision=2)
        .one()
        .actor_id
        == 4
    )


def configure_worker(db, **changes):
    values = dict(status="running", worker_id=get_worker_id(), attempt_count=2, heartbeat_at=NOW)
    values.update(changes)
    from app.models.plan_generation_job import PlanGenerationJob

    db.execute(
        PlanGenerationJob.__table__.update().where(PlanGenerationJob.id == "job-1").values(**values)
    )


def test_current_claimed_worker_can_record_receipt_without_admin(store):
    db, repo = store
    seed(repo, private=True)
    configure_worker(db)
    token = set_current_user(None)
    try:
        row = repo.record_usage(request(), operation_key="worker-store", worker_attempt=2)
        assert row.actor_id is None and row.worker_attempt == 2 and row.worker_id == get_worker_id()
    finally:
        reset_current_user(token)


@pytest.mark.parametrize(
    "changes",
    [
        {"worker_id": "another-process"},
        {"status": "queued"},
        {"attempt_count": 3},
        {"heartbeat_at": NOW - timedelta(seconds=40)},
        {"heartbeat_at": None},
        {"heartbeat_at": NOW + timedelta(seconds=1)},
    ],
)
def test_worker_receipt_fails_when_claim_attempt_or_lease_is_lost(store, changes):
    db, repo = store
    seed(repo)
    configure_worker(db, **changes)
    token = set_current_user(None)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(), operation_key="worker-store", worker_attempt=2)
        assert db.query(SourcePermissionUsage).count() == 0
    finally:
        reset_current_user(token)


def test_authenticated_request_cannot_impersonate_worker(store):
    db, repo = store
    seed(repo)
    configure_worker(db)
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(), operation_key="worker-store", worker_attempt=2)
    finally:
        reset_current_user(token)


def test_expiry_is_exclusive_and_no_naive_server_clock_is_accepted(store):
    db, repo = store
    grants = seed(repo)
    token = set_current_user(2)
    try:
        # Exactly at the earliest seeded expiry: expiry is exclusive.
        expiry = min(_aware(g.expires_at) for g in grants)
        repo.clock = lambda: expiry
        with pytest.raises(PermissionAuthorityError):
            repo.record_usage(request(), operation_key="expired")
        repo.clock = lambda: NOW.replace(tzinfo=None)
        with pytest.raises(PermissionAuthorityError, match="Timezone"):
            repo.record_usage(request(), operation_key="naive")
    finally:
        reset_current_user(token)


def _aware(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def test_a_synthetic_grant_is_valid_at_the_reference_instant_and_when_the_test_runs():
    """Recurrence guard for the 2026-10-09 time bomb: a fixture grant window anchored to
    a fixed date expires on the calendar, and every consumer that reads the real
    clock then fails with permission_expired although nothing in the product changed."""
    proposed = draft()
    current = datetime.now(timezone.utc)
    assert proposed.valid_from <= NOW < proposed.expires_at
    assert proposed.valid_from <= current < proposed.expires_at


# ROOT PERM-N (2026-10-11): one decision read every grant of its dataset, one revision query
# each (the owner's ~970 video rights: 977 queries and 552 ms per call on SQLite, 989 queries
# and 2.0 s on PostgreSQL). Only the grants that can bear on the record are read, in one
# query, and every denial that applies is still among them.

def _unrelated(repo, count):
    for i in range(count):
        proposed = draft()
        proposed = proposed.model_copy(update={"scope": proposed.scope.model_copy(update={
            "resource_id": f"other-{i}", "content_sha256": f"{i:064x}"})})
        repo.issue(repo.create_resource(proposed.scope, public=True).id, proposed)


def _queries_per_decision(db, repo):
    from sqlalchemy import event

    seen = []
    engine = db.get_bind()
    listener = lambda *args, **kwargs: seen.append(1)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    token = set_current_user(2)
    try:
        repo.evaluate_plan_use(request())
    finally:
        reset_current_user(token)
        event.remove(engine, "before_cursor_execute", listener)
    return len(seen)


def test_a_decision_reads_a_bounded_number_of_queries_whatever_the_dataset_holds(store):
    db, repo = store
    seed(repo)
    alone = _queries_per_decision(db, repo)
    _unrelated(repo, 60)
    assert _queries_per_decision(db, repo) == alone


def _deny(repo, *, layer="resource", clinic=None, **scope_changes):
    proposed = draft(layer)
    scope = proposed.scope.model_copy(update=scope_changes)
    proposed = proposed.model_copy(update={
        "scope": scope.model_copy(update={"context": UsageContext(clinic_id=clinic)}),
        "permissions": (ActionPermission(action=PermissionAction.STORAGE, effect="deny"),),
    })
    resource = repo.create_resource(scope.model_copy(update={"context": UsageContext()}), public=True)
    return repo.issue(resource.id, proposed)


@pytest.mark.parametrize("deny", [
    pytest.param(dict(layer="source"), id="dataset-wide"),
    pytest.param(dict(layer="source", clinic=1), id="dataset-wide-in-this-clinic"),
    pytest.param(dict(clinic=1), id="this-record-in-this-clinic"),
    pytest.param(dict(content_sha256=None), id="this-record-any-bytes"),
])
def test_every_denial_that_applies_is_read_among_unrelated_grants(store, deny):
    db, repo = store
    seed(repo)
    _unrelated(repo, 30)
    token = set_current_user(2)
    try:
        assert repo.evaluate_plan_use(request()).state == "allowed"
    finally:
        reset_current_user(token)
    _deny(repo, **deny)
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="storage:deny"):
            repo.evaluate_plan_use(request())
    finally:
        reset_current_user(token)


@pytest.mark.parametrize("deny", [
    pytest.param(dict(resource_id="other-record"), id="another-record"),
    pytest.param(dict(content_sha256="d" * 64), id="other-bytes"),
    pytest.param(dict(layer="source", clinic=2), id="another-clinic"),
    pytest.param(dict(layer="source", dataset_id="other-dataset"), id="another-dataset"),
])
def test_a_denial_of_another_record_scope_or_clinic_does_not_refuse(store, deny):
    _, repo = store
    seed(repo)
    _deny(repo, **deny)
    token = set_current_user(2)
    try:
        assert repo.evaluate_plan_use(request()).state == "allowed"
    finally:
        reset_current_user(token)


def test_a_batch_reads_its_dataset_once_and_decides_each_record_on_its_own_grants(store):
    db, repo = store
    seed(repo)
    other = draft()
    other = other.model_copy(update={"scope": other.scope.model_copy(update={"resource_id": "second"})})
    repo.issue(repo.create_resource(other.scope, public=True).id, other)
    _deny(repo, resource_id="second")
    db.commit()
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="storage:deny"):
            repo.evaluate_and_record_plan_uses(
                [request(), request(resource_id="second")], operation_key_for=lambda r, d: r.resource_id)
        db.rollback()
        rows = repo.evaluate_and_record_plan_uses([request()], operation_key_for=lambda r, d: r.resource_id)
        assert len(rows) == 1 and rows[0][0].state == "allowed"
    finally:
        reset_current_user(token)


def test_a_stored_revision_whose_scope_is_not_its_resource_refuses(store):
    db, repo = store
    grants = seed(repo)
    row = db.query(SourcePermissionRevision).filter_by(grant_id=grants[1].grant_id).one()
    snapshot = dict(row.snapshot)
    snapshot["scope"] = dict(snapshot["scope"], resource_version="v0")
    row.snapshot = snapshot
    db.flush()
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="inconsistent"):
            repo.evaluate_plan_use(request())
    finally:
        reset_current_user(token)


def test_a_head_without_its_current_revision_refuses(store):
    db, repo = store
    grants = seed(repo)
    db.query(SourcePermissionGrant).filter_by(id=grants[0].grant_id).update({"current_revision": 9})
    db.flush()
    token = set_current_user(2)
    try:
        with pytest.raises(PermissionAuthorityError, match="revision unavailable"):
            repo.evaluate_plan_use(request())
    finally:
        reset_current_user(token)
