"""EXERCISE != VIDEO. Missing optional media must never fail a plan.

Owner architecture (2026-08-30). UzCure has videos for exercises where a
movement demonstration is useful AND a validated asset exists. Other registry
exercises legitimately have none: they are not movement-demonstration
exercises, a video adds no instructional value, or no validated asset has been
added yet.

Therefore `video = null` is a COMPLETE, VALID exercise state. The system must
never:

    * remove a clinically appropriate exercise because video is absent;
    * mark generation failed solely because optional media is unavailable;
    * fabricate a video URL or attach an unrelated video;
    * substitute a visually similar exercise to obtain media.

The correct behaviour is what these tests pin: absence of optional media is
REPORTED to the doctor (who may add a link during review), never enforced.

The separation this protects:
    evidence answers "why is this appropriate and safe for this patient?"
    video answers  "how do I perform it?"
Video availability must never influence exercise selection.
"""

from __future__ import annotations


def test_doctor_added_media_stays_distinguishable_from_registry_media() -> None:
    """Owner architecture: the two must never be conflated.

    A doctor-attached video already WINS over the registry lookup, but
    `plan_exercises.video_source` existed and was never written, so a link one
    doctor pasted onto one patient's plan was indistinguishable from canonical
    UzCure media downstream — and could silently acquire canonical status.

    Absent media stays NULL: "no video" is a valid, complete exercise state and
    must not be dressed up as a sourced one.
    """
    from copy import deepcopy
    import app.features.plan_generation.infrastructure.plan_writer as pw
    from app.features.plan_generation.application.media_binding import exercise_fingerprint
    from app.features.plan_generation.application.candidate_pipeline import bind_media
    from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
    from app.core.registry_media_authority import registry_media_review
    from tests.unit.test_registry_media_content_authority import reviewed_row, URL

    library = reviewed_row()
    writer = pw.SqlPlanWriter(None)
    path = "phases.0.exercises.0"
    result, bindings, _ = bind_media({'phases':[{'exercises':[{'exercise_id':library.exercise_id}]}]},
        {library.exercise_id: _row_to_registry(library)}, target_language='en')
    result['__meta'] = {'safety': {'media_bindings': bindings}}
    exercise = result['phases'][0]['exercises'][0]
    # A reviewed catalogue video is never published by its address (P3 root).
    assert registry_media_review(library) is not None and URL not in str(exercise)
    assert writer._media_for_exercise(result, path, library.exercise_id, exercise) == (None, None, None)
    attached = deepcopy(exercise)
    attached.update(video_url='https://doctor.example/video.mp4', video_source='registry')
    assert writer._media_for_exercise({}, path, library.exercise_id, attached) == (None, None, None)
    result['__meta']['confirmed_media'] = {path: {'asset_id':'confirmed-fixture',
        'url':attached['video_url'], 'exercise_fingerprint':exercise_fingerprint(attached)}}
    assert writer._media_for_exercise(result, path, library.exercise_id, attached)[2] == 'doctor_added'


def test_no_domain_error_exists_for_missing_media() -> None:
    """There must be no failure mode whose cause is 'no video'.

    Guards the architecture directly: if someone later introduces a
    video-related DomainError, generation could fail on optional media.
    """
    from app.features.plan_generation.domain import errors as plan_errors

    offenders = [
        name
        for name in dir(plan_errors)
        if "video" in name.lower() or "media" in name.lower()
    ]
    assert offenders == [], f"video/media must never be a failure mode: {offenders}"
