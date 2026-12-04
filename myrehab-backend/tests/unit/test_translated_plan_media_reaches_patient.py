"""An approved managed demonstration reaches the patient in every plan language.

The plan row keeps the patient-language presentation (`ai_raw_response`); the
library binding's fingerprint belongs to the English master in the approving
job's `result_json`. Staging job 8cc7fcb0 / plan #8 (uz) delivered no videos.
"""

from datetime import datetime, timezone
from types import SimpleNamespace as S

import pytest

from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.application.pipeline.registry_binding import (
    LIBRARY_VIDEO_BOUND,
    RELEASED_BY_PLAN_APPROVAL,
    registry_review_digest,
)
from app.models.exercise_library import ExerciseLibrary
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.services import delivered_media_authority as dma
from app.services.delivered_media_authority import patient_video, plan_media_urls

JOB = "8cc7fcb0-0000-4000-8000-000000000000"
UZ_NAME = "Qisqa yoy boʻylab son toʻrt boshli mushagi mashqi"
REVIEW = {"status": "approved", "reviewed_by": "synthetic-doctor", "video_url": "https://registry.example.test/sarc.mp4"}


def managed(job=JOB):
    return f"/api/plans/jobs/{job}/media/a1/content"


@pytest.fixture
def reviews(monkeypatch):
    """The registry's current reviews by exercise id; a test revokes one by removing it."""
    from tests.unit.test_localized_media_authority import example

    current = {"SHORT_ARC_QUAD": dict(REVIEW), **example()[1]}
    monkeypatch.setattr(dma, "registry_media_review", lambda row: current.get(getattr(row, "exercise_id", None)))
    return current


class Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *_):
        return self

    def populate_existing(self):
        return self

    def all(self):
        return self.rows


class DB:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def query(self, model):
        self.calls.append(model)
        return Query(self.rows.get(model, []))


def fixture(*, presented_name=UZ_NAME, url_job=JOB, fingerprint=None):
    url = managed(url_job)
    master = {"name": "Short Arc Quadriceps", "sets": 2, "reps": 10, "video_url": url}
    result = {
        "output_language": "en",
        "phases": [{"phase_number": 1, "exercises": [master]}],
        "__meta": {
            "safety": {
                "media_bindings": [
                    {
                        "claim_path": "phases.0.exercises.0",
                        "media_state": "BOUND",
                        "release": RELEASED_BY_PLAN_APPROVAL,
                        "reason_code": LIBRARY_VIDEO_BOUND,
                        "media_asset_id": "a1",
                        "registry_id": "SHORT_ARC_QUAD",
                        "registry_review_digest": registry_review_digest(REVIEW),
                        "preview_candidate_url": url,
                        "bound_exercise_fingerprint": fingerprint or exercise_fingerprint(master),
                    }
                ]
            }
        },
    }
    presented = {**master, "name": presented_name}
    plan = S(
        id=8,
        clinic_id=3,
        is_approved=True,
        ai_raw_response={
            "output_language": "uz" if presented_name == UZ_NAME else "en",
            "phases": [{"phase_number": 1, "exercises": [presented]}],
        },
    )
    job = S(
        id=JOB,
        plan_id=8,
        approved_at=datetime(2026, 10, 22, tzinfo=timezone.utc),
        result_json=result,
    )
    exercise = S(
        id=40,
        plan_id=8,
        clinic_id=3,
        exercise_id="SHORT_ARC_QUAD",
        phase_number=1,
        sort_order=100,
        exercise_name=presented_name,
        video_url=url,
        video_source="registry",
    )
    db = DB({ExerciseLibrary: [S(exercise_id="SHORT_ARC_QUAD")], RehabPlan: [plan], PlanGenerationJob: [job]})
    return db, exercise


def test_library_video_on_a_uz_plan_reaches_the_patient(reviews):
    db, ex = fixture()
    assert plan_media_urls(db, [ex])[ex.id] == managed()


def test_managed_video_whose_master_fingerprint_differs_is_withheld(reviews):
    db, ex = fixture(fingerprint="0" * 64)
    assert plan_media_urls(db, [ex])[ex.id] is None


def test_managed_video_of_another_job_is_withheld(reviews):
    # Master, binding and exercise agree with each other but name a job
    # other than the plan's approving job.
    db, ex = fixture(url_job="0ther-job")
    assert plan_media_urls(db, [ex])[ex.id] is None


def test_english_plan_managed_video_reaches_the_patient(reviews):
    db, ex = fixture(presented_name="Short Arc Quadriceps")
    assert plan_media_urls(db, [ex])[ex.id] == managed()


def test_registry_url_rules_are_unchanged(monkeypatch):
    # test_patient_visible_video.test_registry_media_gets_the_sas_suffix_so_a_private_container_plays,
    # through the batch authority with its plan review record.
    import app.core.config as cfg
    from app.core.registry_media_authority import registry_media_review
    from tests.unit.test_patient_visible_video import _Lib

    class _S:
        VIDEO_BASE_URL = "https://blob"
        VIDEO_URL_QUERY = "sv=2024&sig=SECRET"

    monkeypatch.setattr(cfg, "get_settings", lambda: _S())
    library = _Lib("https://blob/registry.mp4", "verified")
    ex = S(
        id=41,
        plan_id=9,
        clinic_id=3,
        exercise_id=library.exercise_id,
        video_url="https://blob/registry.mp4",
        video_source="registry",
    )
    plan = S(
        id=9,
        clinic_id=3,
        is_approved=True,
        ai_raw_response={
            "__meta": {
                "safety": {
                    "media_bindings": [
                        {
                            "registry_id": library.exercise_id,
                            "registry_content_review": registry_media_review(library),
                            "canonical_video_url": ex.video_url,
                        }
                    ]
                }
            }
        },
    )
    db = DB({ExerciseLibrary: [library], RehabPlan: [plan]})
    assert plan_media_urls(db, [ex])[ex.id] == patient_video(ex, library)
    assert plan_media_urls(db, [ex])[ex.id] == "https://blob/registry.mp4?sv=2024&sig=SECRET"
    assert PlanGenerationJob not in db.calls


def generated(language="uz", *, stale=False):
    """A fresh generated plan: the job body is the projected presentation and the
    English master lives in `__meta.artifact` (engine test_localized_media_authority)."""
    from app.features.plan_generation.application.presentation_authority import (
        active_contract,
        project_presentation,
    )
    from tests.unit.test_localized_media_authority import URL, example

    result, _ = example()
    displayed, info = project_presentation(result, language)
    assert info["displayed_language"] == language
    if stale:
        active_contract(displayed)[1]["master_revision"] = "stale"
    occurrence = displayed["phases"][0]["exercises"][0]
    plan = S(id=8, clinic_id=3, is_approved=True, ai_raw_response=displayed)
    job = S(
        id=URL.split("/")[4],
        plan_id=8,
        approved_at=datetime(2026, 10, 22, tzinfo=timezone.utc),
        result_json=displayed,
    )
    exercise = S(
        id=42,
        plan_id=8,
        clinic_id=3,
        exercise_id="synthetic-one",
        phase_number=1,
        sort_order=100,
        exercise_name=occurrence["name"],
        video_url=occurrence["video_url"],
        video_source="registry",
    )
    db = DB({ExerciseLibrary: [S(exercise_id="synthetic-one")], RehabPlan: [plan], PlanGenerationJob: [job]})
    return db, exercise, plan, URL


def test_generated_uz_plan_library_video_reaches_the_patient(reviews):
    db, ex, _, url = generated()
    assert ex.exercise_name == "Sunʼiy harakat"
    assert plan_media_urls(db, [ex])[ex.id] == url


def test_stale_uz_presentation_releases_nothing(reviews):
    db, ex, _, _ = generated(stale=True)
    assert plan_media_urls(db, [ex])[ex.id] is None


def test_plan_no_longer_approved_releases_nothing(reviews):
    db, ex, plan, _ = generated()
    plan.is_approved = False
    assert plan_media_urls(db, [ex])[ex.id] is None


def test_a_revoked_or_changed_library_review_withholds_the_video(reviews):
    # Owner media rule 1 holds on the job-body path too (native_library_video's rule).
    db, ex = fixture()
    reviews.pop("SHORT_ARC_QUAD")
    assert plan_media_urls(db, [ex])[ex.id] is None
    reviews["SHORT_ARC_QUAD"] = {**REVIEW, "reviewed_by": "someone-else"}
    assert plan_media_urls(db, [ex])[ex.id] is None
    db, ex, _, _ = generated()
    reviews.pop("synthetic-one")
    assert plan_media_urls(db, [ex])[ex.id] is None
