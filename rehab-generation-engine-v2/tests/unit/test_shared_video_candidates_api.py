"""Existing drafts can discover actual shared videos without new generation.

ROOT V4 (staging, read-only, 2026-10-11): shared videos used to be found by EXACT
name equality over exercise_library and the legacy exercise_videos table (0 rows),
and each candidate carried its raw public address. Candidates now come only from
reviewed exercise-media ASSOCIATIONS (media_assets + exercise_media_associations):
an approved association of the exercise itself, or of a namesake registry identity
(canonical name or maintained alias, parenthetical qualifiers removed) offered as a
preview candidate, never as a binding. No candidate carries a source address."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import ARRAY, JSON, MetaData
from tests.unit.test_confirmed_plan_media import db, PATH, SCOPE  # noqa: F401
from app.features.plan_generation.api import media_routes as routes
from app.models.exercise_library import ExerciseLibrary
from app.models.media_asset import ExerciseMediaAssociation, MediaAsset, asset_id_for
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from tests.fixture_schema import copy_tables


@pytest.fixture
def client(db):  # noqa: F811
    metadata = MetaData()
    copy_tables(metadata, ExerciseLibrary)
    copy_tables(metadata, MediaAsset)
    copy_tables(metadata, ExerciseMediaAssociation)
    for column in metadata.tables["exercise_library"].columns:
        if isinstance(column.type, ARRAY):
            column.type = JSON()
    metadata.create_all(db.get_bind())
    db.add_all([
        ExerciseLibrary(exercise_id="OCC_WHEELCHAIR_012", canonical_name="Wheelchair Propulsion Training", specialty="test", approval_status="approved", is_active=True, video_status="unavailable"),
        ExerciseLibrary(exercise_id="NEURO_SCI_UL_WC_PROP_001", canonical_name="Wheelchair propulsion training", specialty="test", approval_status="approved", is_active=True, video_status="verified", video_url="https://staging.uzcure.com/media/exercise-videos/0573_NEURO_SCI_UL_WC_PROP_001/0573_NEURO_SCI_UL_WC_PROP_001.mp4"),
    ])
    db.flush()
    _associate(db, "NEURO_SCI_UL_WC_PROP_001", "approved")
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    result = deepcopy(job.result_json)
    result["phases"][0]["exercises"][0]["exercise_id"] = "OCC_WHEELCHAIR_012"
    job.result_json = result
    db.commit()
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = lambda: db
    app.dependency_overrides[routes.get_current_clinic_id] = lambda: 1
    app.dependency_overrides[routes.require_verified_doctor()] = lambda: SimpleNamespace(id=7, role="doctor")
    with TestClient(app) as value:
        yield value


def _associate(db, exercise_id, state, sha="b" * 64):  # noqa: F811
    from datetime import datetime, timezone

    if db.get(MediaAsset, asset_id_for(sha)) is None:
        db.add(MediaAsset(id=asset_id_for(sha), content_sha256=sha, content_type="video/mp4",
                          origin="registry_library", created_at=datetime.now(timezone.utc)))
        db.flush()
    db.add(ExerciseMediaAssociation(exercise_id=exercise_id, exercise_version=1, asset_id=asset_id_for(sha),
                                    review_state=state, created_at=datetime.now(timezone.utc)))
    db.flush()


def request(client, **changes):
    return client.get("/jobs/media-job/media/candidates", params={"exercise_path": PATH, "expected_patient_id": 1, "expected_edit_count": 0, **changes})


def test_real_registry_identity_candidate_is_visible_but_never_bound(client, db):  # noqa: F811
    before = deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    response = request(client)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["state"] == "CANDIDATES_AVAILABLE"
    assert len(result["candidates"]) == 1
    candidate = result["candidates"][0]
    assert candidate["source_registry_id"] == "NEURO_SCI_UL_WC_PROP_001"
    # REWRITTEN for V4: reviewed for its own exercise, a candidate (never a binding) for this one.
    assert candidate["association"] == "reviewed_for_namesake_exercise"
    assert candidate["clinical_review_state"] == "UNREVIEWED_FOR_THIS_EXERCISE"
    assert candidate["asset_id"] == asset_id_for("b" * 64)
    from app.features.plan_generation.infrastructure.catalogue_candidate_admission import candidate_identity
    association = db.query(ExerciseMediaAssociation).filter_by(exercise_id=candidate["source_registry_id"]).one()
    asset = db.get(MediaAsset, association.asset_id)
    assert candidate["candidate_id"] == candidate_identity(association, asset)
    assert candidate["association_id"] == association.id
    assert candidate["source_exercise_version"] == association.exercise_version == 1
    assert candidate["content_sha256"] == asset.content_sha256 == "b" * 64
    assert candidate["content_type"] == "video/mp4" and candidate["segment"] is None
    assert candidate["review_state"] == "approved"
    assert candidate["state"] == "QUARANTINED" and candidate["target_match"] == "doctor_confirmation_required"
    assert candidate["preview_endpoint"] == f"/plans/jobs/media-job/media/candidates/{candidate['candidate_id']}/preview"
    assert "preview_path" not in candidate and "preview_token" not in candidate
    from app.features.plan_generation.application.presentation_authority import active_contract
    target = active_contract(before)
    assert result["master_revision"] == (target[0]["revision"] if target else None)
    # This pinned the raw public alias (/media/exercise-videos/..., anonymously downloadable on staging).
    assert "source_url" not in candidate and "/media/exercise-videos/" not in response.text
    assert db.get(PlanGenerationJob, SCOPE["job_id"]).result_json == before
    assert db.query(PlanGenerationMedia).count() == 0


@pytest.mark.parametrize("changes,status", [({"expected_patient_id": 99}, 404), ({"expected_edit_count": 1}, 409), ({"exercise_path": "phases.9.exercises.0"}, 409)])
def test_candidate_read_is_patient_revision_and_exercise_bound(client, changes, status):
    assert request(client, **changes).status_code == status


def test_retired_shared_source_is_not_offered(client, db):  # noqa: F811
    db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == "NEURO_SCI_UL_WC_PROP_001").one().is_active = False
    db.commit()
    response = request(client)
    assert response.status_code == 200
    assert response.json()["state"] == "NOT_FOUND"
    assert response.json()["candidates"] == []


def test_canonical_master_read_shows_explicitly_confirmed_media_and_invalidates_derived_views(client, db):  # noqa: F811
    from tests.unit.test_confirmed_plan_media import preview, opened, confirm
    from app.features.plan_generation.application.plan_presentations import make_master, empty_presentations
    from app.features.plan_generation.application.presentation_authority import master_body, active_contract
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    original = deepcopy(job.result_json)
    body = {k: deepcopy(v) for k, v in original.items() if k != "__meta"}
    master = make_master(body)
    original["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": empty_presentations(master, "ru")}
    job.result_json = original
    db.commit()
    asset = preview(db)
    opened(db, asset)
    result = confirm(db, asset)
    stored = db.get(PlanGenerationJob, SCOPE["job_id"]).result_json
    # Canonical internal comparison is independent of the public reading choice.
    projected = master_body(stored)
    assert projected["phases"][0]["exercises"][0]["video_url"] == result["video_url"]
    revised, views = active_contract(stored)
    assert revised["revision"] != master["revision"]
    assert revised["registry_text_bindings"] == master["registry_text_bindings"]
    assert views["presentations"]["ru"]["state"] == "STALE"
    assert stored["__meta"]["artifact"] == original["__meta"]["artifact"]
    assert confirm(db, asset)["replayed"] is True
    assert active_contract(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)[0]["revision"] == revised["revision"]


def test_source_maintained_alias_can_supply_a_candidate_without_fuzzy_matching(client, db):  # noqa: F811
    row = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == "NEURO_SCI_UL_WC_PROP_001").one()
    row.canonical_name = "Manual wheelchair training"
    row.aliases = ["Wheelchair Propulsion Training"]
    db.commit()
    response = request(client)
    assert response.status_code == 200
    assert response.json()["state"] == "CANDIDATES_AVAILABLE"
    assert response.json()["candidates"][0]["source_registry_id"] == row.exercise_id


def test_known_current_rejection_is_not_reoffered(client, db):  # noqa: F811
    """REWRITTEN for V4: the rejection is the association's recorded review state."""
    db.query(ExerciseMediaAssociation).filter_by(exercise_id="NEURO_SCI_UL_WC_PROP_001").one().review_state = "rejected"
    db.commit()
    assert request(client).json()["candidates"] == []


def test_an_exact_name_without_a_reviewed_association_is_not_a_shared_video(client, db):  # noqa: F811
    """V4: a namesake row with a video address but no reviewed association offers nothing."""
    db.query(ExerciseMediaAssociation).delete()
    db.commit()
    body = request(client).json()
    assert body["state"] == "NOT_FOUND" and body["candidates"] == []


@pytest.mark.parametrize("changed", ["doctor", "clinic"])
def test_shared_candidate_read_never_crosses_job_owner_or_clinic(client, changed):
    if changed == "doctor":
        client.app.dependency_overrides[routes.require_verified_doctor()] = lambda: SimpleNamespace(id=8, role="doctor")
    else:
        client.app.dependency_overrides[routes.get_current_clinic_id] = lambda: 2
    assert request(client).status_code == 404
