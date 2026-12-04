"""HX CC, D-21: the doctor's media answer is a confirmed asset or the acceptance, never a bare URL.

Root: candidate_delivery._is_media_answer accepted any string starting with
http:// or https:// as the doctor's answer to a media question, and
plan_writer.media_confirmations_from_plan wrote the exercise's `video_url` as
that answer whether or not anyone had confirmed it. A URL names no confirmed
asset: the approval record could say "answered with a video" for an address no
doctor previewed (and the writer did not even persist it on the patient's row).

The answer is now `confirmed-asset:<asset id>` - the asset this plan's
__meta.confirmed_media records for that exercise (same URL, same exercise
fingerprint) - or the acceptance token.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_delivery import (
    ACCEPTED_WITHOUT_VIDEO,
    DoctorApproval,
    _unconfirmed_media,
    confirmed_asset_answer,
    deliverable_exercises,
)
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.infrastructure.plan_writer import media_confirmations_from_plan

PATH = "phases.0.exercises.0"
URL = "https://api-staging.uzcure.com/api/plans/jobs/j1/media/a1/content"
ASKED = [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]


def _approval(answer: str) -> DoctorApproval:
    return DoctorApproval(7, "sig", "2026-10-05T00:00:00Z", {PATH: answer})


def _artifact(video: str = URL) -> dict:
    return {
        "media_bindings": list(ASKED),
        "plan": {"phases": [{"exercises": [{"name": "Walk", "video_url": video}]}]},
    }


def test_a_bare_url_is_not_a_media_answer():
    reasons = _unconfirmed_media(_artifact(), _approval("https://media.example/any.mp4"))
    assert len(reasons) == 1 and PATH in reasons[0]


def test_a_confirmed_asset_or_the_acceptance_answers():
    assert _unconfirmed_media(_artifact(), _approval(confirmed_asset_answer("a1"))) == []
    assert _unconfirmed_media(_artifact(""), _approval(ACCEPTED_WITHOUT_VIDEO)) == []


def _result(*, confirmed: bool) -> dict:
    exercise = {"name": "Walk", "sets": 2, "video_url": URL, "has_video": True}
    result = {"phases": [{"exercises": [exercise]}], "__meta": {"safety": {"media_bindings": list(ASKED)}}}
    if confirmed:
        result["__meta"]["confirmed_media"] = {
            PATH: {"asset_id": "a1", "url": URL, "exercise_fingerprint": exercise_fingerprint(exercise)}
        }
    return result


def test_the_approval_records_the_confirmed_asset_not_the_address():
    assert media_confirmations_from_plan(_result(confirmed=True), ASKED) == {PATH: "confirmed-asset:a1"}


def test_an_address_nobody_confirmed_is_no_answer():
    assert media_confirmations_from_plan(_result(confirmed=False), ASKED) == {}


def test_the_patient_receives_the_confirmed_assets_video():
    [row] = deliverable_exercises(_artifact(), _approval(confirmed_asset_answer("a1")))
    assert (row["media_state"], row["video"]) == ("DOCTOR_SUPPLIED", URL)
