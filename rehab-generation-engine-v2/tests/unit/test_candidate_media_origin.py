"""Server-owned exercise/media origins survive generation and SQL projection."""

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.domain import Exercise
from app.features.plan_generation.infrastructure import plan_writer as pw

CANONICAL = "https://catalog.example/verified.mp4"
PATH = "phases.0.exercises.0"


@pytest.mark.parametrize(
    "status,has_video", [("verified", True), ("not_required", False), ("placeholder", False)]
)
def test_registry_identity_does_not_depend_on_video_availability(status, has_video):
    row = SimpleNamespace(
        exercise_id="REG-1",
        canonical_name="Registry fixture",
        display_name_en="Registry fixture",
        display_name_ru="Тестовое упражнение",
        display_name_uz_latn="Sinov mashqi",
        display_name_uz_cyrl="Синов машқи",
        video_status=status,
        has_verified_video=has_video,
        video_url=CANONICAL if has_video else None,
    )
    plan, _, _ = bind_media(
        {
            "phases": [
                {
                    "exercises": [
                        {"name": "Fixture", "registry_id": "REG-1", "origin": "ai_suggested"}
                    ]
                }
            ]
        },
        {"REG-1": row},
    )
    exercise = Exercise.model_validate(plan["phases"][0]["exercises"][0])
    assert (
        exercise.exercise_id == "REG-1"
        and exercise.origin == "registry"
        and not exercise.ai_suggested
    )


def test_authored_exercise_is_not_promoted_by_a_registry_default():
    plan, _, _ = bind_media(
        {"phases": [{"exercises": [{"name": "Authored fixture", "origin": "registry"}]}]}, {}
    )
    exercise = Exercise.model_validate(plan["phases"][0]["exercises"][0])
    assert (
        exercise.origin == "ai_suggested" and exercise.ai_suggested and exercise.exercise_id is None
    )
    assert exercise.media_state == "unavailable"


class DatabaseSpy:
    def __init__(self):
        self.exercises = []

    def execute(self, statement, params):
        sql = str(statement)
        if "INSERT INTO plan_exercises" in sql:
            self.exercises.append(dict(params))
        return SimpleNamespace(first=lambda: (77,) if "INSERT INTO rehab_plans" in sql else (88, 1))

    def flush(self):
        pass

    def rollback(self):
        pass


@pytest.mark.parametrize(
    "source,confirmed,expected",
    [
        # A reviewed catalogue address with a historical BOUND binding is never
        # published (P3 native gateway root); only a Doctor confirmation is.
        (CANONICAL, False, None),
        (CANONICAL, True, "doctor_added"),
        ("https://doctor.example/other.mp4", False, None),
        ("", False, None),
    ],
)
def test_actual_writer_insert_uses_verified_resource_and_confirmation_not_client_label(
    monkeypatch, source, confirmed, expected
):
    db = DatabaseSpy()
    writer = pw.SqlPlanWriter(db, commit_on_write=False)
    def expected_publication_scope(result, *, job_id, doctor_id, clinic_id):
        assert (job_id, doctor_id, clinic_id) == ('fixture', 7, 1)
    monkeypatch.setattr(writer, "_prepare_media_authority", expected_publication_scope)
    monkeypatch.setattr(
        pw, "get_encryptor", lambda: SimpleNamespace(encrypt=lambda text: b"test-ciphertext")
    )
    monkeypatch.setattr(pw, "blind_index_field", lambda *args, **kwargs: "test-hash")
    monkeypatch.setattr(writer, "_resolve_patient_id", lambda **kwargs: 1)
    monkeypatch.setattr(writer, "_resolve_output_language", lambda **kwargs: "en")
    monkeypatch.setattr(writer, "_next_version", lambda *args: 1.0)
    exercise = {
        "name": "Registry fixture",
        "exercise_id": "REG-1",
        "video_url": source,
        "video_source": "registry",
    }
    result = {
        "plan_metadata": {},
        "phases": [{"phase_number": 1, "duration": "2 weeks", "exercises": [exercise]}],
    }
    review = {"status":"approved", "reviewed_by":"fixture-doctor", "reviewed_at":"2026-10-01T00:00:00Z",
              "video_url":CANONICAL,"content_sha256":"a"*64,"exercise_fingerprint":"b"*64}
    if source == CANONICAL and not confirmed:
        result["__meta"]={"safety":{"media_bindings":[{"claim_path":PATH,"registry_id":"REG-1",
            "media_state":"BOUND","video":source,"registry_content_review":review,
            "bound_exercise_fingerprint":exercise_fingerprint(exercise)}]}}
    if confirmed:
        result["__meta"] = {
            "confirmed_media": {
                PATH: {
                    "asset_id": "fixture",
                    "url": source,
                    "exercise_fingerprint": exercise_fingerprint(exercise),
                }
            }
        }
    writer._write_sync(
        job_id="fixture", doctor_id=7, clinic_id=1, approved_by_id=7, result_json=result
    )
    assert db.exercises[0]["video_source"] == expected
    assert db.exercises[0]["video_url"] == (source if expected else None)


def test_missing_video_is_an_unsourced_valid_state():
    writer = pw.SqlPlanWriter(None)
    assert writer._media_for_exercise({}, PATH, "", {"name": "Fixture"}) == (None, None, None)


def test_a_signed_registry_url_is_never_published_as_registry_media(monkeypatch):
    """It used to be persisted as its canonical catalogue resource. A catalogue
    address (signed or not) is not a demonstration (P3 native gateway root)."""
    from app.core import config
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(VIDEO_URL_QUERY="sig=local-fixture", VIDEO_BASE_URL="https://catalog.example"))
    writer = pw.SqlPlanWriter(None)
    review={"status":"approved","reviewed_by":"fixture-doctor","reviewed_at":"2026-10-01T00:00:00Z",
            "video_url":CANONICAL,"content_sha256":"a"*64,"exercise_fingerprint":"b"*64}
    exercise={"name":"Registry fixture","video_url":CANONICAL + "?sig=local-fixture"}
    plan={"__meta":{"safety":{"media_bindings":[{"claim_path":PATH,"registry_id":"REG-1",
        "media_state":"BOUND","video":exercise['video_url'],"registry_content_review":review,
        "bound_exercise_fingerprint":exercise_fingerprint(exercise)}]}}}
    result = writer._media_for_exercise(plan, PATH, "REG-1", exercise)
    assert result == (None, None, None)
    # An arbitrary query is not silently promoted to governed registry media.
    assert writer._media_for_exercise({}, PATH, "REG-1", {"video_url": CANONICAL + "?different=resource"}) == (None,None,None)
