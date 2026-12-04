"""Synthetic cross-boundary review controls; no real media or credentials.

The raw registry URL contract (a reviewed registry URL stored on the plan and served with the
configured transport query) was retired by engine 15f304e: reviewed registry video reaches a patient
only as a server-managed native object. The engine owns that guarantee in
tests/unit/test_native_plan_media_binding.py (e.g. test_pipeline_without_server_admission_never_binds_
the_raw_registry_url) and tests/migrations/test_native_plan_media_pg.py.
"""

from types import SimpleNamespace as S

import pytest

from app.models.rehab_plan import RehabPlan
from app.services.delivered_media_authority import plan_media_urls
from tests.unit.test_registry_media_content_authority import URL


def test_legacy_doctor_added_label_without_confirmation_is_not_authority():
    exercise = S(
        id=10,
        plan_id=20,
        clinic_id=3,
        exercise_id="FIXTURE_MOVEMENT",
        video_url=URL,
        video_source="doctor_added",
    )
    plan = S(id=20, ai_raw_response={"__meta": {"safety": {"media_bindings": []}}})

    class Query:
        def filter(self, *_):
            return self

        def populate_existing(self):
            return self

        def all(self):
            return [plan]

    class DB:
        def query(self, model):
            assert model is RehabPlan
            return Query()

    assert plan_media_urls(DB(), [exercise])[10] is None


@pytest.mark.parametrize(
    "mutation", ["none", "url", "fingerprint", "clinic", "ordinal", "unapproved", "missing"]
)
def test_only_exact_approved_plan_doctor_confirmation_survives(mutation):
    from app.features.plan_generation.application.media_binding import exercise_fingerprint

    source = {"name": "Fixture movement", "video_url": URL}
    raw = {
        "phases": [{"exercises": [source]}],
        "__meta": {
            "confirmed_media": {
                "phases.0.exercises.0": {
                    "asset_id": "fixture-confirmed",
                    "url": URL,
                    "exercise_fingerprint": exercise_fingerprint(source),
                }
            }
        },
    }
    exercise = S(
        id=10,
        plan_id=20,
        clinic_id=3,
        exercise_id="FIXTURE_MOVEMENT",
        phase_number=1,
        sort_order=100,
        exercise_name=source["name"],
        video_url=URL,
        video_source="doctor_added",
    )
    plan = S(id=20, clinic_id=3, is_approved=True, ai_raw_response=raw)
    binding = raw["__meta"]["confirmed_media"]["phases.0.exercises.0"]
    if mutation == "url":
        binding["url"] += "?different=1"
    if mutation == "fingerprint":
        binding["exercise_fingerprint"] = "b" * 64
    if mutation == "clinic":
        exercise.clinic_id = 99
    if mutation == "ordinal":
        exercise.sort_order = 101
    if mutation == "unapproved":
        plan.is_approved = False
    if mutation == "missing":
        raw["__meta"]["confirmed_media"] = {}

    class Query:
        def filter(self, *_):
            return self

        def populate_existing(self):
            return self

        def all(self):
            return [plan]

    class DB:
        def query(self, model):
            assert model is RehabPlan
            return Query()

    assert plan_media_urls(DB(), [exercise])[10] == (URL if mutation == "none" else None)
