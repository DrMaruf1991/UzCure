"""Adversarial regressions for the independent media audit findings."""
# ruff: noqa: F401, F811
from tests.unit.media_permission_fixture import media_actor, grant_media_url
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi import HTTPException

from tests.unit.test_confirmed_plan_media import db, preview, opened, confirm, SCOPE, PATH, MP4
from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.infrastructure import media_service as service
from app.features.plan_generation.infrastructure.media_capacity import reserve_import, cleanup_expired_media
from app.features.plan_generation.application.media_binding import rebind_confirmed_media, rebind_positional_metadata
from app.features.plan_generation.application.approval_use_case import _answer_media_questions, open_media_questions
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_media_import import PlanMediaImport
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise


def publish(db, value):
    plan = RehabPlan(id=10, clinic_id=1, patient_id=1, doctor_id=7, diagnosis="fixture", diagnosis_hash="fixture", is_approved=True, status="active")
    db.add(plan)
    db.add(PlanExercise(plan_id=10, clinic_id=1, exercise_name="Quad sets", exercise_id="fixture", video_url=value["video_url"]))
    db.get(PlanGenerationJob, SCOPE["job_id"]).plan_id = 10
    db.commit()


def test_published_asset_and_confirmation_replay_survive_a_domain_change(db, monkeypatch):
    value = preview(db)
    opened(db, value)
    saved = confirm(db, value)
    publish(db, saved)
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(APP_BASE_URL="https://new-host.example"))
    with media_actor(1):
        response = routes.read_content(db, job_id=SCOPE["job_id"], asset_id=value["asset_id"], user=SimpleNamespace(id=1, role="patient"), clinic_id=1, range_header="bytes=-8")
    assert response.status_code == 206 and response.body == MP4[-8:]
    assert confirm(db, value)["replayed"] is True
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    assert _answer_media_questions(copy.deepcopy(job.result_json), set()) == ([], [])


def test_one_byte_fetch_does_not_satisfy_the_complete_preview_gate(db):
    value = preview(db)
    routes.read_content(db, job_id=SCOPE["job_id"], asset_id=value["asset_id"], user=SimpleNamespace(id=7, role="doctor"), clinic_id=1, range_header="bytes=0-0")
    with pytest.raises(service.MediaBindingError, match="Open the demonstration"):
        confirm(db, value)
    opened(db, value)
    assert confirm(db, value)["status"] == "confirmed"


def test_dose_change_removes_stale_confirmation_and_exposes_an_unresolved_question(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    original = db.get(PlanGenerationJob, SCOPE["job_id"]).result_json
    edited = copy.deepcopy(original)
    exercise = edited["phases"][0]["exercises"][0]
    exercise["reps"] += 1
    rebind_positional_metadata(original, edited)
    rebind_confirmed_media(original, edited)
    assert exercise["video_url"] == "" and exercise["has_video"] is False
    assert exercise["media_state"] == "unavailable" and "media_asset_id" not in exercise
    assert open_media_questions(copy.deepcopy(edited))  # RG-5: open, never answered by the edit
    assert _answer_media_questions(copy.deepcopy(edited), {PATH}) == ([], [PATH])
    assert db.query(PlanGenerationMedia).count() == 1  # edit never copies bytes


def test_unused_confirmation_does_not_permanently_consume_the_job_quota(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    edited = copy.deepcopy(job.result_json)
    edited["phases"][0]["exercises"][0]["video_url"] = ""
    job.result_json = edited
    db.get(PlanGenerationMedia, value["asset_id"]).content_size = 200 * 1024 * 1024
    db.commit()
    next_preview = preview(db, revision=1)
    assert next_preview["asset_id"] != value["asset_id"]
    assert db.get(PlanGenerationMedia, value["asset_id"]) is None
    assert db.query(PlanGenerationMedia).count() == 1


def test_capacity_is_reserved_before_download_and_recovers_expired_worker_leases(db):
    leases = [reserve_import(db, **SCOPE) for _ in range(5)]
    assert len(set(leases)) == 5
    with pytest.raises(service.MediaBindingError) as error:
        reserve_import(db, **SCOPE)
    assert error.value.status == 429
    db.rollback()
    db.query(PlanMediaImport).update({"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
    db.commit()
    assert reserve_import(db, **SCOPE)
    assert db.query(PlanMediaImport).count() == 1


def test_cancelling_the_http_await_does_not_free_capacity_for_a_still_running_import(db, monkeypatch):
    import asyncio
    import threading
    from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
    entered, release = threading.Event(), threading.Event()
    grant_media_url(db,url="https://video.example/cancelled.mp4",content=MP4)
    def downloader(_url, **_permission):
        entered.set()
        assert release.wait(2)
        return ImportedMedia(MP4, "video/mp4")
    monkeypatch.setattr(routes, "import_video", downloader)
    async def exercise():
        body = routes.PreviewRequest(source_url="https://video.example/cancelled.mp4", exercise_path=PATH, expected_patient_id=1, expected_edit_count=0)
        task = asyncio.create_task(routes.preview_video(SCOPE["job_id"], body, user=SimpleNamespace(id=7, role="doctor"), clinic_id=1, db=db))
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert db.query(PlanMediaImport).count() == 1
            assert db.query(PlanGenerationMedia).count() == 0
        finally:
            release.set()
    asyncio.run(exercise())


def test_expiry_sweep_does_not_need_another_import_or_remove_confirmed_bytes(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    pending = preview(db, revision=1)
    db.get(PlanGenerationMedia, pending["asset_id"]).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.add(PlanMediaImport(id="expired", job_id=SCOPE["job_id"], doctor_id=7, clinic_id=1, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
    db.commit()
    assert cleanup_expired_media(db) == {"expired_previews": 1, "expired_imports": 1, "unused_confirmed": 0}
    assert db.get(PlanGenerationMedia, value["asset_id"]) is not None
    assert db.get(PlanGenerationJob, SCOPE["job_id"]) is not None


def test_unauthorized_asset_existence_uses_a_uniform_not_found_response(db, monkeypatch):
    value = preview(db)
    def reject(*_args):
        raise HTTPException(403, "not assigned")
    monkeypatch.setattr(routes, "assert_patient_access", reject)
    for asset_id in (value["asset_id"], "absent"):
        with pytest.raises(HTTPException) as error:
            routes.read_content(db, job_id=SCOPE["job_id"], asset_id=asset_id, user=SimpleNamespace(id=99, role="doctor"), clinic_id=1, range_header="bytes=0-0")
        assert error.value.status_code == 404


def test_job_retention_preserves_a_published_demonstration_parent(db):
    from app.services.plan_job_retention import cleanup_plan_generation_jobs
    value = preview(db)
    opened(db, value)
    saved = confirm(db, value)
    publish(db, saved)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    job.status = "approved"
    job.approved_at = datetime.now(timezone.utc) - timedelta(days=300)
    db.commit()
    result = cleanup_plan_generation_jobs(db, terminal_days=30, abandoned_draft_days=90)
    assert result["deleted_total"] == 0
    assert db.get(PlanGenerationJob, SCOPE["job_id"]) is not None
    with media_actor(1):
        response = routes.read_content(db, job_id=SCOPE["job_id"], asset_id=value["asset_id"], user=SimpleNamespace(id=1, role="patient"), clinic_id=1, range_header=None)
    assert response.body == MP4
