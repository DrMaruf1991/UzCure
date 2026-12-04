"""Real Postgres/API media lifecycle; remote importer stubbed, no LLM calls."""

# ruff: noqa: F401, F811
# The imported pytest fixtures are discovered by name and injected as arguments.
import copy
import os
from types import SimpleNamespace

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields

from tests.features.plan_generation.api.test_approval import (
    _disable_rate_limit,
    _seed_fk_targets,
    _seed_current_job,
    client as approval_client,
    db_session,
)
from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
from app.models.doctor_patient import DoctorPatient
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_media_import import PlanMediaImport

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"),
        reason="Requires dedicated Postgres",
    ),
]
PATH = "phases.0.exercises.0"
CONTENT = b"\x00\x00\x00\x18ftypisom" + b"test-media-content" * 30


def authenticated_fixture(actor, role):
    async def authenticated():
        from app.db.rls_session import set_current_user, set_current_clinic

        set_current_user(actor)
        set_current_clinic(1)
        return SimpleNamespace(id=actor, role=role, is_active=True,
                               is_verified=True, is_verified_doctor=role=="doctor")
    return authenticated


@pytest.fixture
def client(approval_client):
    """Keep the real request context required by the permission repository."""
    from app.main import app
    from app.api.deps import get_current_user, require_verified_doctor
    previous = dict(app.dependency_overrides)
    authenticated_doctor = authenticated_fixture(7,"doctor")
    app.dependency_overrides[get_current_user] = authenticated_doctor
    app.dependency_overrides[require_verified_doctor()] = authenticated_doctor
    try:
        yield approval_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def setup(db, monkeypatch, assignment=True):
    job_id = _seed_current_job(db)
    # Since P2-T10 (job routes re-check the current assignment) `_seed_fk_targets`
    # assigns doctor 7 to patient 1 itself; an unassigned doctor has no row.
    if not assignment:
        db.query(DoctorPatient).filter_by(clinic_id=1, patient_id=1, doctor_id=7).delete()
    job = db.get(PlanGenerationJob, job_id)
    result = copy.deepcopy(job.result_json)
    result["__meta"]["safety"] = {
        "media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]
    }
    job.result_json = result
    db.commit()
    from tests.unit.media_permission_fixture import grant_media_url
    for suffix in ("direct", "sixth", "0", "1", "2", "3", "4"):
        grant_media_url(db,url=f"https://video.example/{suffix}.mp4",content=CONTENT)
    imports = []

    def importer(url, **_permission):
        imports.append(url)
        return ImportedMedia(CONTENT, "video/mp4")

    monkeypatch.setattr("app.features.plan_generation.api.media_routes.import_video", importer)
    return job_id, imports


def preview_body(**changes):
    return {
        "source_url": "https://video.example/direct.mp4",
        "exercise_path": PATH,
        "expected_patient_id": 1,
        "expected_edit_count": 0,
        **changes,
    }


def confirm_body(value, **changes):
    return {
        "preview_token": value["preview_token"],
        "exercise_path": PATH,
        "expected_patient_id": 1,
        "expected_edit_count": 0,
        **changes,
    }


def test_six_concurrent_http_previews_admit_only_five_importers(client, db_session, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    job_id, _ = setup(db_session, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    calls = []
    def importer(url, **_permission):
        with lock:
            calls.append(url)
            if len(calls) == 5:
                entered.set()
        assert release.wait(10), "Test did not release its controlled importer"
        return ImportedMedia(CONTENT, "video/mp4")
    monkeypatch.setattr("app.features.plan_generation.api.media_routes.import_video", importer)
    endpoint = f"/api/plans/jobs/{job_id}/media/preview"
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(client.post, endpoint, json=preview_body(source_url=f"https://video.example/{index}.mp4")) for index in range(5)]
        try:
            assert entered.wait(8), "Five independent HTTP imports did not reach the controlled downloader"
            refused = client.post(endpoint, json=preview_body(source_url="https://video.example/sixth.mp4"))
            assert refused.status_code == 429, refused.text
            assert len(calls) == 5
        finally:
            release.set()
        results = [future.result(timeout=10) for future in futures]
    assert [response.status_code for response in results] == [201] * 5
    db_session.expire_all()
    assert db_session.query(PlanGenerationMedia).filter_by(job_id=job_id).count() == 5
    assert db_session.query(PlanMediaImport).filter_by(job_id=job_id).count() == 0


def test_quota_lock_allows_the_approval_foreign_key_after_job_lock(db_session, monkeypatch):
    """Real lock graph: reservation clinician→job versus approval job→FK."""
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from sqlalchemy import text
    from app.db.database import SessionLocal
    from app.models.rehab_plan import RehabPlan
    from app.features.plan_generation.infrastructure import media_capacity

    job_id = _seed_current_job(db_session)
    quota_locked = threading.Event()
    original = media_capacity.owned_job

    def owned_after_quota(*args, **kwargs):
        quota_locked.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(media_capacity, "owned_job", owned_after_quota)

    def reserve():
        with SessionLocal() as db:
            db.execute(text("SET LOCAL lock_timeout = '4s'"))
            try:
                lease = media_capacity.reserve_import(db, job_id=job_id, doctor_id=7, clinic_id=1, patient_id=1, revision=0)
                media_capacity.release_import(db, lease)
            except BaseException:
                db.rollback()
                raise

    with SessionLocal() as approval_db, ThreadPoolExecutor(max_workers=1) as pool:
        approval_db.execute(text("SET LOCAL lock_timeout = '4s'"))
        approval_db.query(PlanGenerationJob).filter_by(id=job_id).with_for_update().one()
        other = pool.submit(reserve)
        try:
            assert quota_locked.wait(2)
            approval_db.add(RehabPlan(clinic_id=1, patient_id=1, doctor_id=7, approved_by_id=7,
                diagnosis="Local lock fixture", diagnosis_hash="fixture", is_current_version=False))
            approval_db.flush()
        finally:
            approval_db.rollback()
        other.result(timeout=6)


def test_http_preview_decode_confirm_reload_activate_patient_scope_and_range(
    client, db_session, monkeypatch
):
    job_id, imports = setup(db_session, monkeypatch)
    base = f"/api/plans/jobs/{job_id}"
    preview = client.post(base + "/media/preview", json=preview_body())
    assert preview.status_code == 201, preview.text
    value = preview.json()
    content_url = "/api" + value["preview_path"]
    assert len(imports) == 1
    confirm_url = base + f"/media/{value['asset_id']}/confirm"
    assert client.post(confirm_url, json=confirm_body(value)).status_code == 409
    # A new HTTP request/session reads durable stored bytes; no browser URL is
    # trusted as a completed preview. Range is still authenticated.
    partial = client.get(content_url, headers={"Range": "bytes=4-11"})
    assert partial.status_code == 206 and partial.content == CONTENT[4:12]
    assert client.post(confirm_url, json=confirm_body(value)).status_code == 409
    assert client.get(content_url).content == CONTENT
    # Reading the whole object is not the Doctor's inspection; the explicit
    # inspection action is (media_service.record_inspection).
    assert client.post(confirm_url, json=confirm_body(value)).status_code == 409
    inspected = client.post(base + f"/media/{value['asset_id']}/inspect", json=confirm_body(value))
    assert inspected.status_code == 200, inspected.text
    saved = client.post(confirm_url, json=confirm_body(value))
    assert saved.status_code == 200 and saved.json()["edit_count"] == 1, saved.text
    assert client.post(confirm_url, json=confirm_body(value)).json()["replayed"] is True
    read = client.get(base).json()
    assert read["edit_count"] == 1
    assert value["asset_id"] in read["result"]["phases"][0]["exercises"][0]["video_url"]
    assert read["result"]["__meta"]["confirmed_media"][PATH]["asset_id"] == value["asset_id"]
    db_session.expire_all()
    assert db_session.query(PlanGenerationMedia).count() == 1
    from app.main import app
    from app.api.deps import get_current_user
    from app.models.user import User
    from app.models.patient import Patient

    db_session.add(User(id=11,role="patient",is_active=True))
    db_session.get(Patient,1).user_id = 11
    db_session.commit()
    app.dependency_overrides[get_current_user] = authenticated_fixture(11,"patient")
    assert (
        client.get(content_url).status_code == 404
    )  # a doctor confirmation alone is not publication
    app.dependency_overrides[get_current_user] = authenticated_fixture(7,"doctor")
    activated = client.post(
        base + "/approve-activate",
        json={**review_fields(client, job_id), **{
            "expected_patient_id": 1,
            "expected_edit_count": 1,
            "note": "Reviewed exact exercise demonstration",
        }},
    )
    assert activated.status_code == 201, activated.text
    app.dependency_overrides[get_current_user] = authenticated_fixture(11,"patient")
    final = client.get(content_url, headers={"Range": "bytes=-10"})
    assert final.status_code == 206 and final.content == CONTENT[-10:]
    assert final.headers["cache-control"] == "private, no-store"
    monkeypatch.setattr("app.features.plan_generation.infrastructure.media_service.get_settings", lambda: SimpleNamespace(APP_BASE_URL="https://new-domain.example"))
    assert client.get(content_url, headers={"Range": "bytes=-10"}).content == CONTENT[-10:]
    app.dependency_overrides[get_current_user] = authenticated_fixture(99,"patient")
    assert client.get(content_url).status_code == 404


@pytest.mark.parametrize("change", [{"expected_patient_id": 2}, {"expected_edit_count": 9}])
def test_cross_patient_and_stale_revision_are_refused_before_remote_import(
    client, db_session, monkeypatch, change
):
    job_id, imports = setup(db_session, monkeypatch)
    response = client.post(f"/api/plans/jobs/{job_id}/media/preview", json=preview_body(**change))
    assert response.status_code in (403, 404, 409), response.text
    assert imports == [] and db_session.query(PlanGenerationMedia).count() == 0


def test_unassigned_doctor_cannot_trigger_media_ingestion(client, db_session, monkeypatch):
    job_id, imports = setup(db_session, monkeypatch, assignment=False)
    response = client.post(f"/api/plans/jobs/{job_id}/media/preview", json=preview_body())
    assert response.status_code == 403, response.text
    assert imports == []


def test_plain_edit_cannot_attach_an_unpreviewed_video(client, db_session, monkeypatch):
    job_id, imports = setup(db_session, monkeypatch)
    job = db_session.get(PlanGenerationJob, job_id)
    edited = copy.deepcopy(job.result_json)
    edited["phases"][0]["exercises"][0]["video_url"] = "https://video.example/unpreviewed.mp4"
    response = client.post(
        f"/api/plans/jobs/{job_id}/edit", json={**review_fields(client, job_id, editing=True), **{"expected_edit_count": 0, "edited_result": edited}}
    )
    assert response.status_code == 409, response.text
    db_session.expire_all()
    assert db_session.get(PlanGenerationJob, job_id).edit_count == 0 and imports == []
