"""Admin review must not turn cache popularity into registry publication."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import ARRAY, JSON, MetaData, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.endpoints import admin_registry
from app.models.exercise_cache import ExerciseCache
from app.models.exercise_library import ExerciseLibrary
from tests.conftest import PG_TEST_URL
from tests.fixture_schema import copy_tables


@pytest.fixture
def review_store():
    # Copy DDL only: production ORM columns retain their PostgreSQL types.
    metadata = MetaData()
    copy_tables(metadata, ExerciseCache, ExerciseLibrary)
    for table in metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, ARRAY):
                column.type = JSON()
    if PG_TEST_URL:
        # The root conftest guards this disposable PostgreSQL target, builds
        # its schema, and truncates it between tests. Exercise real row locks.
        from app.db.database import engine
    else:
        engine = create_engine(
            "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )
        metadata.create_all(engine)
    with Session(engine) as db:
        app = FastAPI()
        app.include_router(admin_registry.router)
        app.dependency_overrides[admin_registry.get_db] = lambda: db
        for route in admin_registry.router.routes:
            if route.endpoint in {
                admin_registry.approve_cached_exercise,
                admin_registry.list_cached_exercises,
            }:
                auth = next(d.call for d in route.dependant.dependencies if d.name == "current_user")
                app.dependency_overrides[auth] = lambda: SimpleNamespace(id=7)
        with TestClient(app) as client:
            yield db, client
    if not PG_TEST_URL:
        engine.dispose()


def candidate(db, **overrides):
    values = dict(
        exercise_id="source-exercise",
        canonical_name="Source exercise",
        specialty="msk",
        quality_score=99,
        times_used=100,
        evidence_source="https://source.example/document",
        exercise_data={
            "instructions": {"en": "Supplied instructions"},
            "contraindications": ["Supplied precaution"],
        },
    )
    values.update(overrides)
    row = ExerciseCache(**values)
    db.add(row)
    db.commit()
    return row


def approve(client):
    response = client.post("/exercise-cache/source-exercise/approve")
    assert response.status_code == 200, response.text
    return response.json()


def test_popular_reviewed_candidate_is_not_published_and_keeps_its_source(review_store):
    db, client = review_store
    row = candidate(db)
    original = deepcopy(row.exercise_data)
    result = approve(client)
    assert result["status"] == "approved"  # review is recorded, publication is separate
    assert result["promoted"] is False
    assert result["promotion_status"] == "pending"
    assert "candidate_publication_workflow_required" in result["unmet_prerequisites"]
    assert "usage_permission_review_required" in result["unmet_prerequisites"]
    assert "registry_clinical_approval_required" in result["unmet_prerequisites"]
    assert db.query(ExerciseLibrary).count() == 0
    db.refresh(row)
    assert row.exercise_data == original
    assert row.evidence_source == "https://source.example/document"
    assert row.approved_by == 7 and row.times_approved == 1
    assert row.promoted_to_library is False


def library_for(db, cached, **overrides):
    values = dict(
        exercise_id=cached.exercise_id,
        canonical_name=cached.canonical_name,
        specialty=cached.specialty,
        evidence_source=cached.evidence_source,
        source_registry="llm_cache",
        instructions=cached.exercise_data["instructions"],
        contraindications=cached.exercise_data["contraindications"],
        approval_status="approved",
        is_active=True,
    )
    values.update(overrides)
    row = ExerciseLibrary(**values)
    db.add(row)
    db.commit()
    return row


def test_replay_does_not_increment_reviews_or_replace_reviewer(review_store):
    db, client = review_store
    row = candidate(db)
    first = approve(client)
    row.approved_by = 42  # historical reviewer, distinct from the current admin
    db.commit()
    second = approve(client)
    assert first == second
    db.refresh(row)
    assert row.times_approved == 1 and row.approved_by == 42
    assert db.query(ExerciseLibrary).count() == 0


def test_missing_content_and_provenance_are_explicit_not_manufactured(review_store):
    db, client = review_store
    row = candidate(
        db,
        exercise_data=None,
        evidence_source=None,
        specialty=None,
        quality_score=None,
        times_used=None,
    )
    result = approve(client)
    assert result["promoted"] is False
    assert {"source_instructions_required", "source_provenance_required"} <= set(
        result["unmet_prerequisites"]
    )
    assert db.query(ExerciseLibrary).count() == 0
    db.refresh(row)
    assert row.exercise_data is None and row.evidence_source is None


def test_existing_reviewed_content_is_never_overwritten(review_store):
    db, client = review_store
    cached = candidate(
        db, status="promoted", promoted_to_library=True, approved_by=42, times_approved=3
    )
    library = library_for(db, cached, instructions={"en": "Different reviewed content"})
    result = approve(client)
    assert result["promotion_status"] == "conflict"
    assert result["status"] == "approved"
    assert result["existing_library_eligible"] is True
    assert result["promoted"] is False
    assert "exercise_data.instructions" in result["conflicting_fields"]
    db.refresh(library)
    db.refresh(cached)
    assert library.instructions == {"en": "Different reviewed content"}
    assert library.approval_status == "approved"
    assert cached.promoted_to_library is True and cached.status == "promoted"
    assert cached.approved_by == 42 and cached.times_approved == 3


@pytest.mark.parametrize(
    "approval_status,is_active", [("pending_review", True), ("approved", False)]
)
def test_historical_link_is_not_current_availability(review_store, approval_status, is_active):
    db, client = review_store
    cached = candidate(db, status="promoted", promoted_to_library=True)
    library = library_for(db, cached, approval_status=approval_status, is_active=is_active)
    result = approve(client)
    assert result["historical_promotion_recorded"] is True
    assert result["promoted"] is False and result["existing_library_eligible"] is False
    assert result["promotion_status"] == "pending"
    assert result["status"] == "approved"
    db.refresh(library)
    assert library.approval_status == approval_status and library.is_active is is_active


def test_legitimate_historical_availability_and_unattributed_review_are_preserved(review_store):
    db, client = review_store
    cached = candidate(
        db, status="promoted", promoted_to_library=True, times_approved=4, approved_by=None
    )
    library_for(db, cached)
    result = approve(client)
    assert result["promoted"] is True
    assert result["promotion_status"] == "already_available"
    assert result["review_status"] == "legacy_unattributed"
    assert result["unmet_prerequisites"] == []
    db.refresh(cached)
    assert cached.approved_by is None and cached.times_approved == 4
    assert cached.status == "promoted"


def test_same_content_without_historical_link_does_not_prove_promotion(review_store):
    db, client = review_store
    cached = candidate(db)
    library_for(db, cached)
    result = approve(client)
    assert result["existing_library_eligible"] is True
    assert result["promoted"] is False
    assert "candidate_library_link_unverified" in result["unmet_prerequisites"]


def test_unknown_candidate_fields_cannot_establish_reviewed_content_identity(review_store):
    db, client = review_store
    cached = candidate(db, status="promoted", promoted_to_library=True)
    library_for(db, cached)
    cached.exercise_data = dict(cached.exercise_data, usage_permission="VERIFIED")
    db.commit()
    result = approve(client)
    assert result["promoted"] is False
    assert "exercise_data.usage_permission" in result["conflicting_fields"]


def test_unknown_candidate_is_404_without_side_effects(review_store):
    db, client = review_store
    response = client.post("/exercise-cache/missing/approve")
    assert response.status_code == 404
    assert db.query(ExerciseCache).count() == db.query(ExerciseLibrary).count() == 0


@pytest.mark.parametrize("registry_state", ["missing", "pending_review", "conflict", "approved"])
def test_list_and_review_agree_without_rewriting_historical_promotion(review_store, registry_state):
    db, client = review_store
    cached = candidate(db, status="promoted", promoted_to_library=True, approved_by=42)
    if registry_state != "missing":
        library_for(
            db, cached,
            approval_status="pending_review" if registry_state == "pending_review" else "approved",
            instructions={"en": "Different content"} if registry_state == "conflict" else cached.exercise_data["instructions"],
        )
    response = client.get("/exercise-cache")
    assert response.status_code == 200, response.text
    listed = response.json()["exercises"][0]
    reviewed = approve(client)
    assert listed["status"] == reviewed["status"]
    assert listed["promotion_status"] == reviewed["promotion_status"]
    assert listed["promoted"] == reviewed["promoted"]
    assert listed["recorded_status"] == "promoted"
    db.refresh(cached)
    assert cached.status == "promoted" and cached.approved_by == 42


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_listing_unreviewed_candidates_does_not_record_a_review(review_store, status):
    db, client = review_store
    cached = candidate(db, status=status)
    response = client.get("/exercise-cache", params={"status": status})
    assert response.status_code == 200, response.text
    listed = response.json()["exercises"][0]
    assert listed["status"] == listed["recorded_status"] == status
    assert listed["review_status"] == ("rejected" if status == "rejected" else "not_reviewed")
    assert listed["promoted"] is False
    db.refresh(cached)
    assert cached.status == status and cached.approved_by is None and cached.times_approved == 0


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_historical_flag_cannot_promote_pending_or_rejected_review(review_store, status):
    db, client = review_store
    cached = candidate(db, status=status, promoted_to_library=True)
    library_for(db, cached)
    response = client.get("/exercise-cache")
    assert response.status_code == 200, response.text
    listed = response.json()["exercises"][0]
    assert listed["status"] == status
    assert listed["promoted"] is False and listed["existing_library_eligible"] is True
    assert listed["historical_promotion_recorded"] is True
