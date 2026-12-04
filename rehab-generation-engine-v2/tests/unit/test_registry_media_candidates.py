"""A selected registry exercise arrives with its registry video, and only a reviewed one binds.

Owner requirement (2026-10-01): every registry exercise selected for a plan comes
with its related registry video whenever the registry holds one, and an
unreviewed video is never presented as reviewed. The generation path runs the
real repository conversion (`_row_to_registry`) and the real binder
(`bind_media`), so these tests assert what a doctor receives:

  reviewed video                 BOUND, playable, carries its recorded review
  available, unreviewed video    DOCTOR_MAY_ADD with `preview_candidate_url`
                                 (the deployed web reads exactly this field)
  no registry video              DOCTOR_MAY_ADD, no candidate

and that nothing the registry cannot play, or that a reviewer rejected, is
offered as a candidate. Measured on staging 2026-10-01: 55 active rows are
`unavailable` with a disabled Azure blob URL (HTTP 403); the deployed binder
offered each of them as "Internal video awaits Doctor content review".
"""

from __future__ import annotations

import pytest

from app.core.registry_media_authority import (
    exercise_content_fingerprint,
    registry_media_candidate_url,
    registry_media_review,
)
from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.models.exercise_library import ExerciseLibrary

OURS = "https://staging.uzcure.com/media/exercise-videos/0610_SCI_LOCOMOTOR_001/0610_SCI_LOCOMOTOR_001.mp4"
DEAD = "https://myrehabvideos.blob.core.windows.net/exercise-videos/0034_ANKLE_MIDFOOT_MOB_001/0034_ANKLE_MIDFOOT_MOB_001.mp4"
SHA = "c" * 64


def library_row(exercise_id: str = "SCI_LOCOMOTOR_001", *, status: str | None = "verified", url: str | None = OURS):
    return ExerciseLibrary(
        exercise_id=exercise_id,
        canonical_name=f"{exercise_id} movement",
        display_name={
            "en": f"{exercise_id} movement",
            "ru": f"{exercise_id} движение",
            "uz-Latn": f"{exercise_id} harakat",
            "uz-Cyrl": f"{exercise_id} ҳаракат",
        },
        instructions={
            "en": "Stand tall and step forward.",
            "ru": "Встаньте прямо и шагните вперёд.",
            "uz-Latn": "Tik turing va oldinga qadam qo'ying.",
            "uz-Cyrl": "Тик туринг ва олдинга қадам қўйинг.",
        },
        specialty="neuro",
        video_status=status,
        video_url=url,
        is_active=True,
    )


def decided(row, status: str, reason: str | None = None):
    row.video_content_sha256 = SHA
    review = {
        "status": status,
        "reviewed_by": "41",
        "reviewed_at": "2026-10-01T10:00:00Z",
        "video_url": row.video_url,
        "content_sha256": SHA,
        "exercise_fingerprint": exercise_content_fingerprint(row),
    }
    if reason:
        review["reason"] = reason
    row.video_content_review = review
    return row


def deliver(*rows, language: str = "en"):
    """The real conversion and binder, as the generation pipeline runs them."""
    registry = {row.exercise_id: _row_to_registry(row) for row in rows}
    plan = {"phases": [{"exercises": [{"exercise_id": row.exercise_id} for row in rows]}]}
    output, bindings, _ = bind_media(plan, registry, target_language=language)
    return output["phases"][0]["exercises"], bindings


def assert_not_presented_as_reviewed(exercise, binding):
    assert exercise["video_url"] is None
    assert exercise["has_video"] is False
    # RG-6: a registry video offered for the doctor's confirmation is
    # "awaiting_confirmation"; no video at all is "unavailable". Neither plays.
    assert exercise["media_state"] == (
        "awaiting_confirmation" if binding.get("preview_candidate_url") else "unavailable"
    )
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["video"] is None
    assert "registry_content_review" not in binding
    assert "canonical_video_url" not in binding


@pytest.mark.parametrize("status", ["verified", "pending_review"])
def test_selected_exercise_with_an_available_unreviewed_video_is_delivered_with_that_video(status):
    exercises, bindings = deliver(library_row(status=status))
    assert bindings[0]["preview_candidate_url"] == OURS
    assert bindings[0]["reason_code"] == "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED"
    assert_not_presented_as_reviewed(exercises[0], bindings[0])


def test_a_reviewed_registry_video_is_never_bound_by_its_address():
    """It used to bind directly (BOUND, raw address). The review is the
    association; only the server's native admission makes it plan media."""
    row = decided(library_row(), "approved")
    assert registry_media_review(row) is not None
    exercises, bindings = deliver(row)
    assert bindings[0]["media_state"] == "DOCTOR_MAY_ADD"
    assert bindings[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert exercises[0]["has_video"] is False and exercises[0]["media_state"] == "unavailable"
    assert OURS not in str(exercises) + str(bindings)
    assert "preview_candidate_url" not in bindings[0]


def test_an_exercise_without_a_registry_video_stays_doctor_may_add_without_a_candidate():
    # NEURO_FUNC_HAND_001 and NEURO_COG_REHAB_TBI_001 on staging: unavailable, no URL.
    exercises, bindings = deliver(library_row("NEURO_FUNC_HAND_001", status="unavailable", url=None))
    assert "preview_candidate_url" not in bindings[0]
    assert "reason_code" not in bindings[0]
    assert_not_presented_as_reviewed(exercises[0], bindings[0])


@pytest.mark.parametrize("status", ["unavailable", "placeholder", "not_required", None])
def test_a_video_the_registry_cannot_play_is_never_offered_as_a_candidate(status):
    row = library_row("ANKLE_MIDFOOT_MOB_001", status=status, url=DEAD)
    assert registry_media_candidate_url(row) is None
    assert _row_to_registry(row).video_review_candidate_url is None
    exercises, bindings = deliver(row)
    assert "preview_candidate_url" not in bindings[0]
    assert "reason_code" not in bindings[0]
    assert DEAD not in str(exercises) + str(bindings)


def test_a_rejected_video_is_not_offered_again_until_its_content_changes():
    row = decided(library_row(), "rejected", reason="Shows a seated variation, not stepping.")
    assert registry_media_candidate_url(row) is None
    exercises, bindings = deliver(row)
    assert "preview_candidate_url" not in bindings[0]
    assert_not_presented_as_reviewed(exercises[0], bindings[0])
    # The rejection named the old exercise text. A changed exercise is a new
    # question, so its video is offered for review again.
    row.instructions = {**row.instructions, "en": "Walk with support for ten metres."}
    assert registry_media_candidate_url(row) == OURS


def test_a_stale_approval_is_not_a_binding_and_the_video_returns_as_a_candidate():
    row = decided(library_row(), "approved")
    row.video_content_sha256 = "d" * 64  # the stored file was replaced
    assert registry_media_review(row) is None
    exercises, bindings = deliver(row)
    assert bindings[0]["preview_candidate_url"] == OURS
    assert_not_presented_as_reviewed(exercises[0], bindings[0])


def test_a_reference_job_shape_delivers_one_candidate_one_absence_and_one_binding():
    """2403fc0e selected SCI_LOCOMOTOR_001 (verified, unreviewed) and
    NEURO_FUNC_HAND_001 (unavailable, no video); a reviewed row binds beside them."""
    reviewed = decided(library_row("ACL_HEEL_SLIDE_001", url=OURS.replace("0610_SCI_LOCOMOTOR_001", "0005_ACL_HEEL_SLIDE_001")), "approved")
    exercises, bindings = deliver(
        library_row(),
        library_row("NEURO_FUNC_HAND_001", status="unavailable", url=None),
        reviewed,
    )
    states = [(b["registry_id"], b["media_state"], bool(b.get("preview_candidate_url"))) for b in bindings]
    assert states == [
        ("SCI_LOCOMOTOR_001", "DOCTOR_MAY_ADD", True),
        ("NEURO_FUNC_HAND_001", "DOCTOR_MAY_ADD", False),
        ("ACL_HEEL_SLIDE_001", "DOCTOR_MAY_ADD", False),
    ]
    assert bindings[2]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert [e["has_video"] for e in exercises] == [False, False, False]
