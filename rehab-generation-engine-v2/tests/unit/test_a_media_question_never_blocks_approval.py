"""RG-5, OM-72, F18, RL manifest 55x404, HX L-30 (decided): a media question never blocks approval.

ledger/decisions.md: "Media questions never block approval per item; no video is presented without
content review; the doctor can attach/confirm a video (Add Video flow); video binding stays after
verify." Reproduced on v2: every exercise whose registry video awaits content review (0 of 959 reviewed)
is a DOCTOR_MAY_ADD question, and the approval gate refuses the plan until each one is answered
(staging milestone: approval waited on 76/76 media questions).

Root (fixed by wave b1): approval_use_case._answer_media_questions returned every unanswered question
and approval raised JobNotApprovable for it; candidate_delivery._unconfirmed_media refused delivery
likewise. An unanswered question now closes at approval as approved without a video (recorded on the
binding; the exercise carries no video), and delivery no longer refuses it. No unreviewed or
unconfirmed video is presented (registry_media_authority; an unconfirmed URL is removed at approval).
"""

from app.features.plan_generation.application.approval_use_case import _answer_media_questions
from app.features.plan_generation.application.candidate_delivery import unresolved_media_questions

def _awaiting_review_plan():
    return {
        "phases": [{"phase_number": 1, "exercises": [
            {"name": "Qz movement", "video_url": "", "has_video": False, "media_state": "unavailable"},
        ]}],
        "__meta": {"safety": {"media_bindings": [{
            "claim_path": "phases.0.exercises.0", "registry_id": "QZ_001", "media_state": "DOCTOR_MAY_ADD",
            "reason_code": "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED",
            "preview_candidate_url": "https://media.example/qz.mp4",
        }]}},
    }


def test_an_unanswered_media_question_does_not_stop_approval():
    unanswered, _accepted = _answer_media_questions(_awaiting_review_plan(), set())
    assert unanswered == []


def test_an_unanswered_media_question_does_not_stop_delivery():
    plan = _awaiting_review_plan()
    assert unresolved_media_questions({"media_bindings": plan["__meta"]["safety"]["media_bindings"]}) == ()


def test_the_unreviewed_registry_video_is_not_presented():
    plan = _awaiting_review_plan()
    exercise = plan["phases"][0]["exercises"][0]
    assert exercise["video_url"] == "" and exercise["has_video"] is False


def test_the_unanswered_question_is_closed_without_a_video_and_says_so():
    plan = _awaiting_review_plan()
    _answer_media_questions(plan, set())
    [binding] = plan["__meta"]["safety"]["media_bindings"]
    exercise = plan["phases"][0]["exercises"][0]
    assert binding["closed_at_approval_without_video"] is True
    assert binding.get("accepted_without_video") is not True, "no answer is not an explicit acceptance"
    assert binding["reason"]
    assert (exercise["video_url"], exercise["has_video"], exercise["media_state"]) == ("", False, "unavailable")


def test_an_unconfirmed_video_url_never_reaches_the_patient_and_never_blocks():
    plan = _awaiting_review_plan()
    plan["phases"][0]["exercises"][0].update(video_url="https://media.example/qz.mp4", has_video=True)
    unanswered, _ = _answer_media_questions(plan, set())
    assert unanswered == []
    exercise = plan["phases"][0]["exercises"][0]
    assert (exercise["video_url"], exercise["has_video"]) == ("", False)


def test_an_unanswered_question_does_not_refuse_the_delivery_decision():
    from app.features.plan_generation.application.candidate_delivery import _unconfirmed_media

    plan = _awaiting_review_plan()
    assert _unconfirmed_media({"media_bindings": plan["__meta"]["safety"]["media_bindings"]}, None) == []
