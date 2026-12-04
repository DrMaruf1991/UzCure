"""C7-9 / CB§9 (not_required): a display state on the exercise never answers a media question.

`media_confirmations_from_plan` (the approval record's `media_confirmations`, which delivery reads)
answered a DOCTOR_MAY_ADD question with ACCEPTED_WITHOUT_VIDEO whenever the exercise's public
`media_state` read "not_required". No server path writes that state onto an asked exercise (an
approved acceptance writes `accepted_without_video` on the binding and `media_state="unavailable"`
on the exercise, approval_use_case._answer_media_questions), so the branch was dead for the real
approval and a back door for any other writer: a plain display field standing in for the doctor's
recorded answer. Only a confirmed asset (D-21) or the binding's recorded acceptance answers the question.
"""
from __future__ import annotations

from app.features.plan_generation.infrastructure.plan_writer import (
    ACCEPTED_WITHOUT_VIDEO,
    media_confirmations_from_plan,
)

PATH = "phases.0.exercises.0"


def _plan(exercise: dict) -> dict:
    return {"phases": [{"exercises": [exercise]}], "__meta": {"safety": {"media_bindings": []}}}


def _asked(**extra) -> list[dict]:
    return [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD", **extra}]


def test_a_not_required_display_state_is_no_answer():
    plan = _plan({"name": "x", "media_state": "not_required"})
    assert media_confirmations_from_plan(plan, _asked()) == {}


def test_the_recorded_acceptance_is_an_answer():
    bindings = _asked(accepted_without_video=True)
    plan = _plan({"name": "x", "media_state": "unavailable"})
    plan["__meta"]["safety"]["media_bindings"] = bindings
    assert media_confirmations_from_plan(plan, bindings) == {PATH: ACCEPTED_WITHOUT_VIDEO}


def test_a_video_url_is_an_answer_only_as_its_confirmed_asset():
    """HX CC, D-21: the answer names the confirmed asset, never the address."""
    from app.features.plan_generation.application.media_binding import exercise_fingerprint

    exercise = {"name": "x", "video_url": "https://media.example/v.mp4"}
    plan = _plan(exercise)
    assert media_confirmations_from_plan(plan, _asked()) == {}
    plan["__meta"]["confirmed_media"] = {
        PATH: {"asset_id": "a1", "url": exercise["video_url"], "exercise_fingerprint": exercise_fingerprint(exercise)}
    }
    assert media_confirmations_from_plan(plan, _asked()) == {PATH: "confirmed-asset:a1"}
