"""RG-6, OM-73, D-20: a registry video is shown to the doctor as awaiting confirmation.

Measured on the 2026-10-04 live v2 milestone runs: 22 of 28 bound exercises
carried `preview_candidate_url` to an existing registry video, yet the
delivered `media_state` read "unavailable" - the same word as "there is no
video" - and the binding's reason printed the registry's internal
`video_status` ('placeholder', 'verified') to the doctor.

Root: pipeline/registry_binding._DELIVERED_MEDIA_STATE mapped every
DOCTOR_MAY_ADD binding to "unavailable", and domain/entities.Exercise.media_state
had no state for "a registry video awaits your confirmation".

Decided (ARCHITECTURE-DECISIONS, "Registry videos: show the existing 959"): the
delivered state says "registry video awaiting your confirmation" in four
languages; the doctor previews and confirms it for THIS patient's plan (the Add
Video preview/confirm flow), never a global registry review; the patient
receives a video only after that confirmation (video_url stays empty).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.media_binding import project_media_authority
from app.features.plan_generation.application.pipeline.registry_binding import (
    AWAITING_CONFIRMATION,
    registry_binding_problems,
)
from app.features.plan_generation.application.review_localization import (
    localized_review_result,
    review_detail,
)
from app.features.plan_generation.domain.entities import Exercise
from tests.unit.test_registry_media_candidates import OURS, deliver, library_row

LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


def test_a_registry_video_awaiting_review_is_delivered_as_awaiting_confirmation():
    [exercise], [binding] = deliver(library_row(status="verified"))
    assert exercise["media_state"] == AWAITING_CONFIRMATION == "awaiting_confirmation"
    # Never presented to the patient before the doctor confirms it.
    assert not exercise["video_url"] and exercise["has_video"] is False
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["preview_candidate_url"] == OURS


@pytest.mark.parametrize("status", ["verified", "placeholder", "pending"])
def test_the_doctor_is_never_shown_the_registrys_internal_video_status(status):
    _, [binding] = deliver(library_row(status=status))
    assert status not in str(binding.get("reason"))


def test_no_registry_video_is_still_unavailable():
    [exercise], [binding] = deliver(library_row(status=None, url=None))
    assert exercise["media_state"] == "unavailable"
    assert "preview_candidate_url" not in binding


def test_the_delivered_contract_accepts_the_state():
    assert Exercise.model_validate(
        {"name": "x", "media_state": "awaiting_confirmation"}
    ).media_state == "awaiting_confirmation"
    plan = {
        "phases": [
            {
                "exercises": [
                    {"exercise_id": "A_1", "origin": "registry", "media_state": "awaiting_confirmation"}
                ]
            }
        ]
    }
    assert registry_binding_problems(plan) == []


def _stored(state: str = "unavailable", **binding) -> dict:
    return {
        "output_language": "ru",
        "phases": [
            {"exercises": [{"name": "Ходьба", "video_url": "", "has_video": False, "media_state": state}]}
        ],
        "__meta": {
            "safety": {
                "media_bindings": [
                    {
                        "claim_path": "phases.0.exercises.0",
                        "registry_id": "A_1",
                        "media_state": "DOCTOR_MAY_ADD",
                        "reason_code": "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED",
                        "preview_candidate_url": OURS,
                        **binding,
                    }
                ]
            }
        },
    }


def test_a_stored_plan_from_before_the_state_reads_as_awaiting_confirmation():
    projected = project_media_authority(_stored())
    assert projected["phases"][0]["exercises"][0]["media_state"] == "awaiting_confirmation"
    assert projected["phases"][0]["exercises"][0]["video_url"] == ""


def test_an_answered_question_is_not_reopened():
    projected = project_media_authority(_stored(accepted_without_video=True))
    assert projected["phases"][0]["exercises"][0]["media_state"] == "unavailable"


def test_a_reopened_historical_registry_url_awaits_confirmation_without_playing():
    stored = _stored()
    stored["phases"][0]["exercises"][0].update(video_url=OURS, has_video=True, media_state="available")
    stored["__meta"]["safety"]["media_bindings"][0]["video"] = OURS
    projected = project_media_authority(stored)
    exercise = projected["phases"][0]["exercises"][0]
    assert (exercise["video_url"], exercise["has_video"]) == ("", False)
    assert exercise["media_state"] == "awaiting_confirmation"


def test_the_state_is_explained_in_every_plan_language():
    texts = [review_detail("REGISTRY_VIDEO_AWAITING_CONFIRMATION", lang) for lang in LANGUAGES]
    assert all(texts) and len(set(texts)) == 4


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_doctor_reads_it_on_the_binding_in_the_plans_language(language):
    stored = _stored()
    stored["output_language"] = language
    projected = localized_review_result(stored)
    [binding] = projected["__meta"]["safety"]["media_bindings"]
    assert binding["message_key"] == "media.REGISTRY_VIDEO_AWAITING_CONFIRMATION"
    assert binding["detail"] == review_detail("REGISTRY_VIDEO_AWAITING_CONFIRMATION", language)
    assert binding["detail_language"] == language
