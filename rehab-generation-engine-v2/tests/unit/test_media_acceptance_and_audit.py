"""A Doctor decision about missing media is not a change in clinical need."""
# ruff: noqa: F401, F811
import asyncio
import copy

from tests.unit.test_confirmed_plan_media import db, preview, opened, confirm, SCOPE, PATH
from tests.features.plan_generation.api.current_plan_fixture import edit_fields
from app.features.plan_generation.application.approval_use_case import _answer_media_questions, open_media_questions
from app.features.plan_generation.application.media_binding import rebind_confirmed_media
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.plan_writer import media_confirmations_from_plan
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia


def test_accept_without_video_preserves_need_and_records_separate_answer(db):
    result = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    original_bindings = copy.deepcopy(result["__meta"]["safety"]["media_bindings"])
    assert _answer_media_questions(result, {PATH}) == ([], [PATH])
    binding = result["__meta"]["safety"]["media_bindings"][0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["accepted_without_video"] is True
    assert result["phases"][0]["exercises"][0]["media_state"] == "unavailable"
    assert PATH in media_confirmations_from_plan(result, original_bindings)


def test_confirmation_has_exactly_one_durable_doctor_edit_entry(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    confirm(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    history = job.result_json["__meta"].get("edit_history", [])
    assert [(entry["revision"], entry["doctor_id"]) for entry in history] == [(1, 7)]
    assert any(change["path"] == PATH + ".video_url" for change in history[0]["changes"])


def test_removal_clears_provenance_and_collects_unpublished_bytes_on_save(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    original = copy.deepcopy(job.result_json)
    edited = copy.deepcopy(original)
    exercise = edited["phases"][0]["exercises"][0]
    exercise.update(video_url="", has_video=False, media_state="unavailable")
    rebind_confirmed_media(original, edited)
    assert "video_source" not in exercise and "media_asset_id" not in exercise
    assert asyncio.run(SqlJobRepo(db).update_result(job_id=job.id, doctor_id=7, clinic_id=1,
        result=edited, expected_edit_count=1)) == 2
    assert db.query(PlanGenerationMedia).count() == 0


def test_failed_edit_rolls_back_media_collection_with_the_plan(db, monkeypatch):
    import pytest
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    original = copy.deepcopy(job.result_json)
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0].update(video_url="", has_video=False, media_state="unavailable")
    rebind_confirmed_media(original, edited)
    repo = SqlJobRepo(db)
    def fail_commit():
        assert db.query(PlanGenerationMedia).count() == 0
        raise RuntimeError("injected commit failure")
    monkeypatch.setattr(repo, "_finish_approval_write", fail_commit)
    with pytest.raises(RuntimeError, match="injected commit failure"):
        asyncio.run(repo.update_result(job_id=job.id, doctor_id=7, clinic_id=1,
            result=edited, expected_edit_count=1))
    db.rollback()
    assert db.query(PlanGenerationMedia).count() == 1
    restored = db.get(PlanGenerationJob, SCOPE["job_id"])
    assert restored.edit_count == 1 and restored.result_json == original


def test_prior_media_acceptance_cannot_answer_a_fresh_approval(db):
    result = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    assert _answer_media_questions(result, {PATH}) == ([], [PATH])
    # RG-5: a label or a prior acceptance answers nothing; the question is open.
    assert open_media_questions(result)


def test_public_doctor_roundtrip_keeps_confirmed_video_and_bytes(db):
    from app.features.plan_generation.api.routes import operator_free_result
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    stored = db.get(PlanGenerationJob, SCOPE["job_id"]).result_json
    url = stored["phases"][0]["exercises"][0]["video_url"]
    asyncio.run(EditPlanUseCase(SqlJobRepo(db)).execute(ApprovalDecision(
        job_id=SCOPE["job_id"], doctor_id=7, clinic_id=1, kind=ApprovalDecisionKind.EDIT,
        expected_edit_count=1, edited_result=operator_free_result(stored), **edit_fields(stored))))
    actual = db.get(PlanGenerationJob, SCOPE["job_id"])
    assert actual.result_json["phases"][0]["exercises"][0]["video_url"] == url
    assert db.query(PlanGenerationMedia).count() == 1
