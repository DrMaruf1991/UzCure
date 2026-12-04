"""Native identity must be representable without fake inline bytes or patient."""

from sqlalchemy import CheckConstraint

from app.models.exercise_library import ExerciseLibrary
from app.models.plan_generation_media import PlanGenerationMedia


def test_native_binding_retains_separate_source_and_transport_identity():
    asset = PlanGenerationMedia(
        id="native-asset", job_id="actual-case-job", clinic_id=1, doctor_id=2,
        patient_id=None, storage_kind="native", managed_object_id="actual-object",
        registry_exercise_id="actual-registry-exercise",
        registry_content_review={"status": "approved", "video_url": "https://source.example/video.mp4"},
        source_url="https://source.example/video.mp4", content_base64=None,
    )
    assert asset.patient_id is None and asset.content_base64 is None
    assert asset.source_url == asset.registry_content_review["video_url"]
    assert asset.managed_object_id == "actual-object"
    assert PlanGenerationMedia.__table__.c.content_base64.nullable
    assert PlanGenerationMedia.__table__.c.patient_id.nullable


def test_registry_native_reference_does_not_overwrite_clinical_review_source():
    row = ExerciseLibrary(
        exercise_id="registry-exercise", video_url="https://source.example/video.mp4",
        video_managed_object_id="native-object",
    )
    assert row.video_url == "https://source.example/video.mp4"
    assert row.video_managed_object_id == "native-object"


def test_storage_representation_has_a_database_xor_constraint():
    constraints = {
        value.name: str(value.sqltext)
        for value in PlanGenerationMedia.__table__.constraints
        if isinstance(value, CheckConstraint)
    }
    assert "ck_plan_media_storage_representation" in constraints
    sql = constraints["ck_plan_media_storage_representation"]
    assert "content_base64 IS NULL" in sql and "content_base64 IS NOT NULL" in sql
    assert "managed_object_id IS NULL" in sql and "managed_object_id IS NOT NULL" in sql
