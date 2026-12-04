"""Exact review decisions survive media fallback and combined clinical edits."""

# ruff: noqa: F401, F811
import asyncio
import copy
from types import SimpleNamespace

from app.core import config
from app.features.plan_generation.application.approval_use_case import (
    EditPlanUseCase,
    _answer_media_questions,
    open_media_questions,
)
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
from app.features.plan_generation.infrastructure import plan_writer as pw
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.exercise_library import _playable_video_url
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_media_origin import DatabaseSpy, CANONICAL, PATH
from tests.unit.test_confirmed_plan_media import db, preview, opened, confirm, SCOPE
from tests.features.plan_generation.api.current_plan_fixture import edit_fields


def test_actual_writer_preserves_explicit_absence_despite_a_verified_registry_fallback(monkeypatch):
    db = DatabaseSpy()
    writer = pw.SqlPlanWriter(db, commit_on_write=False)
    monkeypatch.setattr(
        pw, "get_encryptor", lambda: SimpleNamespace(encrypt=lambda text: b"test-ciphertext")
    )
    monkeypatch.setattr(pw, "blind_index_field", lambda *args, **kwargs: "test-hash")
    monkeypatch.setattr(writer, "_resolve_patient_id", lambda **kwargs: 1)
    monkeypatch.setattr(writer, "_resolve_output_language", lambda **kwargs: "en")
    monkeypatch.setattr(writer, "_next_version", lambda *args: 1.0)
    # The writer has no registry fallback at all since the P3 fix.
    exercise = {
        "name": "Registry fixture",
        "exercise_id": "REG-1",
        "video_url": "",
        "media_state": "unavailable",
    }
    result = {
        "plan_metadata": {},
        "phases": [{"phase_number": 1, "duration": "2 weeks", "exercises": [exercise]}],
        "__meta": {
            "safety": {"media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]}
        },
    }
    assert _answer_media_questions(result, {PATH}) == ([], [PATH])
    writer._write_sync(
        job_id="fixture", doctor_id=7, clinic_id=1, approved_by_id=7, result_json=result
    )
    assert db.exercises[0]["video_url"] is None
    assert db.exercises[0]["video_source"] is None
    assert (
        result["__meta"]["safety"]["media_bindings"][0]["reason"]
        == "the doctor accepted this without a video"
    )


def test_historical_governed_registry_binding_survives_token_rotation(monkeypatch):
    # Imported consumers may retain get_settings itself. Replace only the two
    # values under test so a late router import cannot capture a partial fake
    # provider and leak it into subsequent tests after monkeypatch teardown.
    settings = config.get_settings()
    monkeypatch.setattr(settings, "VIDEO_URL_QUERY", "sig=old-fixture")
    monkeypatch.setattr(settings, "VIDEO_BASE_URL", "https://catalog.example")
    previous = _playable_video_url(CANONICAL, "verified")
    monkeypatch.setattr(settings, "VIDEO_URL_QUERY", "sig=new-fixture")
    writer = pw.SqlPlanWriter(None)
    exercise = {"name": "Fixture", "video_url": previous}
    # A real late consumer must still receive the complete settings contract
    # while the transport token is rotated (the previous partial fake escaped
    # into this imported router and broke its next job read).
    from app.features.plan_generation.api.routes import _job_etag
    assert _job_etag("succeeded", None, None, 0)
    from tests.unit.test_registry_media_content_authority import reviewed_row
    from app.core.registry_media_authority import registry_media_review
    from tests.media_review_helpers import review_fixture_row
    library = reviewed_row()
    library.video_url = CANONICAL
    review_fixture_row(library)
    review = registry_media_review(library)
    result = {
        "__meta": {
            "safety": {
                "media_bindings": [
                    {
                        "claim_path": PATH,
                        "registry_id": "REG-1",
                        "media_state": "BOUND",
                        "video": previous,
                        "registry_content_review": review,
                        "bound_exercise_fingerprint": exercise_fingerprint(exercise),
                    }
                ]
            }
        }
    }
    # P3 native gateway root: a historical BOUND catalogue address is never
    # published, however its transport token rotates.
    assert writer._media_for_exercise(result, PATH, "REG-1", exercise) == (None, None, None)
    # Matching only the resource path or an authored source label is not enough.
    assert writer._media_for_exercise({}, PATH, "REG-1", exercise) == (None, None, None)
    altered = {**exercise, "video_url": CANONICAL + "?untrusted=resource"}
    assert writer._media_for_exercise(result, PATH, "REG-1", altered) == (None, None, None)
    assert (
        writer._media_for_exercise(result, "phases.0.exercises.1", "REG-1", exercise)
        == (None, None, None)
    )
    assert writer._media_for_exercise(result, PATH, "DIFFERENT", exercise) == (None, None, None)
    result["__meta"]["confirmed_media"] = {
        PATH: {
            "asset_id": "explicit",
            "url": previous,
            "exercise_fingerprint": exercise_fingerprint(exercise),
        }
    }
    assert writer._media_for_exercise(result, PATH, "REG-1", exercise) == (
        previous,
        None,
        "doctor_added",
    )


def _edit(db, edited):
    asyncio.run(
        EditPlanUseCase(SqlJobRepo(db)).execute(
            ApprovalDecision(
                job_id=SCOPE["job_id"],
                doctor_id=7,
                clinic_id=1,
                kind=ApprovalDecisionKind.EDIT,
                expected_edit_count=1,
                edited_result=edited,
                **edit_fields(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json),
            )
        )
    )
    return db.get(PlanGenerationJob, SCOPE["job_id"]).result_json


def test_actual_combined_move_and_dose_edit_reopens_confirmation(db):
    asset = preview(db)
    opened(db, asset)
    confirm(db, asset)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    original = copy.deepcopy(job.result_json)
    original["phases"][0]["exercises"].append({"name": "Other movement"})
    job.result_json = original
    db.commit()
    edited = copy.deepcopy(original)
    moved = edited["phases"][0]["exercises"].pop(0)
    moved["reps"] += 1
    edited["phases"][0]["exercises"].append(moved)
    persisted = _edit(db, edited)
    assert persisted["phases"][0]["exercises"][1]["video_url"] == ""
    assert persisted["__meta"]["confirmed_media"] == {}
    assert any(
        value["claim_path"] == "phases.0.exercises.1"
        for value in persisted["__meta"]["safety"]["media_bindings"]
    )
    assert open_media_questions(copy.deepcopy(persisted))  # RG-5: open, never answered by the edit


def test_actual_duplicate_row_does_not_copy_one_confirmation_twice(db):
    asset = preview(db)
    opened(db, asset)
    confirm(db, asset)
    edited = copy.deepcopy(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    edited["phases"][0]["exercises"].append(copy.deepcopy(edited["phases"][0]["exercises"][0]))
    persisted = _edit(db, edited)
    assert len(persisted["__meta"]["confirmed_media"]) == 1
    assert persisted["phases"][0]["exercises"][0]["video_url"]
    assert persisted["phases"][0]["exercises"][1]["video_url"] == ""
    assert open_media_questions(copy.deepcopy(persisted))  # RG-5: open, never answered by the edit


def test_patient_endpoint_preserves_exact_approved_absence_over_live_registry(monkeypatch):
    from app.api.endpoints import patient_exercises as api
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.daily_task import DailyTask
    from app.models.plan_exercise import PlanExercise
    from app.models.exercise_library import ExerciseLibrary

    plan = SimpleNamespace(
        id=77,
        clinic_id=1,
        is_approved=True,
        status="active",
        ai_raw_response={
            "phases": [{"phase_number": 1, "exercises": [{"name": "Fixture", "video_url": ""}]}],
            "__meta": {
                "safety": {
                    "media_bindings": [
                        {
                            "claim_path": PATH,
                            "media_state": "NOT_REQUIRED",
                            "reason": "the doctor accepted this without a video",
                        }
                    ]
                }
            },
        },
    )
    row = SimpleNamespace(
        id=50,
        plan_id=77,
        clinic_id=1,
        phase_number=1,
        sort_order=100,
        exercise_id="REG-1",
        exercise_name="Fixture",
        video_url=None,
        video_source=None,
    )
    task = SimpleNamespace(
        id=60,
        plan_exercise_id=50,
        completed_at=None,
        prescribed_duration_minutes=5,
        prescribed_sets=2,
        prescribed_reps=3,
        exercise_name="Fixture",
    )
    library = SimpleNamespace(
        exercise_id="REG-1",
        video_url=CANONICAL,
        video_status="verified",
        thumbnail_url="https://catalog.example/thumb.jpg",
        canonical_name="Fixture",
        description=None,
        body_region=None,
    )
    rows = {
        Patient: [SimpleNamespace(id=1)],
        RehabPlan: [plan],
        DailyTask: [task],
        PlanExercise: [row],
        ExerciseLibrary: [library],
    }

    class Query:
        def __init__(self, values):
            self.values = values

        def filter(self, *args):
            return self

        def order_by(self, *args):
            return self

        def all(self):
            return self.values

        def first(self):
            return self.values[0] if self.values else None

    database = SimpleNamespace(query=lambda model: Query(rows[model]))
    monkeypatch.setattr(api, "get_user_id_as_int", lambda value: 1)
    response = api.get_patient_exercises(token_data={}, db=database, clinic_id=1)
    assert response.exercises[0].video_url is None
    assert response.exercises[0].thumbnail_url is None
    # Explicit absence is scoped to exact identity. Losing that identity never
    # grants authority to insert catalogue media into an empty prescribed row.
    assert api._approved_without_video(plan, row)
    for attribute, changed in [
        ("plan_id", 88),
        ("clinic_id", 2),
        ("sort_order", 101),
        ("exercise_name", "Different"),
    ]:
        original = getattr(row, attribute)
        setattr(row, attribute, changed)
        assert not api._approved_without_video(plan, row)
        assert (
            api.get_patient_exercises(token_data={}, db=database, clinic_id=1)
            .exercises[0]
            .video_url
            is None
        )
        setattr(row, attribute, original)
    import json

    plan.ai_raw_response["phases"][0].pop("phase_number")
    plan.ai_raw_response["phases"][0]["exercises"][0]["video_url"] = " "
    plan.ai_raw_response = json.dumps(plan.ai_raw_response)
    assert (
        api.get_patient_exercises(token_data={}, db=database, clinic_id=1).exercises[0].video_url
        is None
    )
