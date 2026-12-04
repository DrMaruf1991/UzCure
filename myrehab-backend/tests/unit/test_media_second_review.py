"""Executable regressions from the second independent media review; no providers."""

# ruff: noqa: F401, F811
import asyncio
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.unit.test_confirmed_plan_media import db, preview, opened, confirm, SCOPE, PATH, MP4
from tests.unit.test_media_review_boundaries import publish
from app.features.plan_generation.application.approval_use_case import _answer_media_questions
from app.features.plan_generation.application.media_binding import (
    validate_video_edits,
    rebind_confirmed_media,
    rebind_positional_metadata,
)
from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.infrastructure import media_service as service
from app.features.plan_generation.infrastructure.media_capacity import reserve_import
from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia


def test_client_not_required_label_cannot_answer_server_media_question(db):
    result = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    result["phases"][0]["exercises"][0]["media_state"] = "not_required"
    unanswered, accepted = _answer_media_questions(result, set())
    assert unanswered and accepted == []
    assert _answer_media_questions(result, {PATH}) == ([], [PATH])
    assert (
        result["__meta"]["safety"]["media_bindings"][0]["reason"]
        == "the doctor accepted this without a video"
    )


def test_renaming_unconfirmed_exercise_cannot_erase_its_open_media_question(db):
    original = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    question = original["__meta"]["safety"]["media_bindings"][0]
    question.update(
        repreview_url="https://host.example/prior.mp4",
        repreview_expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    )
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0]["name"] = "A revised movement"
    rebind_positional_metadata(original, edited)
    rebind_confirmed_media(original, edited)
    assert _answer_media_questions(copy.deepcopy(edited), set())[0]
    remaining = edited["__meta"]["safety"]["media_bindings"]
    assert len(remaining) == 1 and remaining[0]["claim_path"] == PATH
    assert "repreview_url" not in remaining[0]
    assert "repreview_expires_at" not in remaining[0]
    assert not any(
        entry["phase_number"] == 1 and entry["index"] == 0
        for entry in edited["__meta"]["exercise_provenance"]
    )
    assert original["__meta"]["safety"]["media_bindings"][0]["repreview_url"]


def test_actual_edit_cannot_bypass_approval_with_a_not_required_label(db):
    from app.features.plan_generation.application.approval_use_case import (
        EditPlanUseCase,
        ApprovePlanUseCase,
    )
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.features.plan_generation.domain import (
        ApprovalDecision,
        ApprovalDecisionKind,
        JobNotApprovable,
    )
    from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _Writer

    edited = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    edited["phases"][0]["exercises"][0]["media_state"] = "not_required"
    repo = SqlJobRepo(db)
    writer = _Writer()
    asyncio.run(
        EditPlanUseCase(repo).execute(
            ApprovalDecision(
                job_id=SCOPE["job_id"],
                doctor_id=7,
                clinic_id=1,
                kind=ApprovalDecisionKind.EDIT,
                expected_edit_count=0,
                edited_result=edited,
            )
        )
    )
    with pytest.raises(JobNotApprovable, match="video"):
        asyncio.run(
            ApprovePlanUseCase(repo, writer).execute(
                ApprovalDecision(
                    job_id=SCOPE["job_id"],
                    doctor_id=7,
                    clinic_id=1,
                    kind=ApprovalDecisionKind.APPROVE,
                    expected_edit_count=1,
                )
            )
        )
    assert writer.written is None
    assert db.get(PlanGenerationJob, SCOPE["job_id"]).status == "succeeded"


def test_prefixed_host_replay_patient_read_and_cleanup_keep_published_media(db, monkeypatch):
    monkeypatch.setattr(
        service, "get_settings", lambda: SimpleNamespace(APP_BASE_URL="https://host.example/prefix")
    )
    value = preview(db)
    opened(db, value)
    saved = confirm(db, value)
    publish(db, saved)
    assert confirm(db, value)["replayed"] is True
    response = routes.read_content(
        db,
        job_id=SCOPE["job_id"],
        asset_id=value["asset_id"],
        user=SimpleNamespace(id=1, role="patient"),
        clinic_id=1,
        range_header="bytes=-8",
    )
    assert response.body == MP4[-8:]
    reserve_import(db, **{**SCOPE, "revision": 1})
    assert db.get(PlanGenerationMedia, value["asset_id"]) is not None


@pytest.mark.parametrize("field,value", [("name", "Renamed exercise"), ("reps", 22)])
def test_changed_confirmed_exercise_retains_only_bounded_repreview_candidate(db, field, value):
    old = preview(db)
    opened(db, old)
    saved = confirm(db, old)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    original = job.result_json
    edited = copy.deepcopy(original)
    exercise = edited["phases"][0]["exercises"][0]
    exercise[field] = value
    validate_video_edits(original, edited)
    rebind_confirmed_media(original, edited)
    assert exercise["video_url"] == ""
    assert _answer_media_questions(copy.deepcopy(edited), set())[0]
    question = edited["__meta"]["safety"]["media_bindings"][0]
    assert question["repreview_url"] == saved["video_url"]
    assert datetime.fromisoformat(question["repreview_expires_at"]) > datetime.now(timezone.utc)
    job.result_json = edited
    job.edit_count = 2
    db.commit()
    reserve_import(db, **{**SCOPE, "revision": 2})
    assert db.get(PlanGenerationMedia, old["asset_id"]) is not None
    existing, _, imported = service.prepare_preview(
        db, source_url=question["repreview_url"], exercise_path=PATH, **{**SCOPE, "revision": 2}
    )
    assert existing is None and imported.content == MP4
    expired = copy.deepcopy(job.result_json)
    expired["__meta"]["safety"]["media_bindings"][0]["repreview_expires_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    ).isoformat()
    job.result_json = expired
    db.commit()
    service.cleanup_unused_media(db, job)
    assert db.get(PlanGenerationMedia, old["asset_id"]) is None


def test_import_lease_includes_persistence_allowance_after_network_budget(db, monkeypatch):
    # Deterministic elapsed-time boundary, not a claim that SQLite proves locks.
    before = datetime.now(timezone.utc)
    lease = reserve_import(db, **SCOPE)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return before + timedelta(seconds=50)

    monkeypatch.setattr(service, "datetime", Later)
    _, fingerprint, _ = service.prepare_preview(
        db, source_url="https://video.example/later.mp4", exercise_path=PATH, **SCOPE
    )
    value = service.persist_preview(
        db,
        source_url="https://video.example/later.mp4",
        exercise_path=PATH,
        fingerprint=fingerprint,
        imported=ImportedMedia(MP4, "video/mp4"),
        lease_id=lease,
        **SCOPE,
    )
    assert value["asset_id"]
