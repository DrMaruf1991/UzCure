"""D-3 (decided: video binding stays after verify): the author never sees a video, the server binds it last.

The decision (ledger/decisions.md, RG-5/OM-72/F18/D-3/HX L-30) keeps media out of Call 2 and binds the
registry's demonstration after the clinical content is verified, so media availability can neither steer
exercise selection nor be judged as clinical content. Pinned on the two seams that decide it: the offered
registry row the author reads, and the progress order in which the pipeline binds.
"""

from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.ports import RegistryExercise
from app.features.plan_generation.domain.progress_steps import PROGRESS_STEPS

MEDIA_KEYS = {"video_url", "video_status", "has_verified_video", "video_review_candidate_url",
              "video_content_review", "media_state", "video"}


def test_the_row_offered_to_the_author_carries_no_media():
    row = RegistryExercise(
        exercise_id="QZ_001", canonical_name="Qz movement", display_name_uz=None, display_name_ru=None,
        display_name_en=None, specialty="neuro", body_region="KNEE",
        category="strength", default_sets=2, default_reps="10", contraindications=[],
        has_verified_video=True, video_url="https://media.example/qz.mp4", video_status="verified",
        video_review_candidate_url="https://media.example/qz.mp4",
        video_content_review={"status": "approved"}, instructions={"en": "Stand."},
    )
    payload = SourcesMixin._candidate_row(row, "en")
    assert not (MEDIA_KEYS & set(payload)), sorted(MEDIA_KEYS & set(payload))
    assert "media.example" not in repr(payload)


def test_demonstrations_are_bound_after_every_verification_step():
    order = {step: index for index, step in enumerate(PROGRESS_STEPS)}
    for step in ("author_grounded_rehabilitation_plan", "verify_complete_artifact",
                 "repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"):
        assert order[step] < order["bind_demonstrations"], step
