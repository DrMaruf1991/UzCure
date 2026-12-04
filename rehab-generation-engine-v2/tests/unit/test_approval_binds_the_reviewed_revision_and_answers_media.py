"""Approval is of the revision the doctor reviewed, and every media question
the server asked has an answer before a plan is approved.

Astra challenge 2026-09-05 (P1s): approval sent no revision, so a late edit
could be approved unseen; and a DOCTOR_MAY_ADD exercise with no video could be
approved, after which candidate_delivery refused delivery and the doctor had
no control left. Both now refuse at approval time, by name, and the doctor's
acceptance of an exercise without a video is written into the plan.
"""
from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    _answer_media_questions,
)
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from app.features.plan_generation.domain.findings import finding_id
from app.features.plan_generation.infrastructure.plan_writer import (
    media_confirmations_from_plan,
)


ALERT = {"alert": "Stop if the knee swells", "detail": "New swelling ends the session."}
# A three-layer plan always carries a safety alert (NON_EMPTY_PLAN_SECTIONS), and
# approval needs a disposition for each one: the acknowledgement of ALERT.
ACK = ({"finding_id": finding_id(ALERT["alert"], ALERT["detail"]), "disposition": "acknowledged"},)


def _plan(*, video_url: str = "", media_state: str = "") -> dict:
    """A three-layer result with every required leaf written (P2-T16's gate)."""
    exercise = {"name": "Seated knee extension", "sets": 3, "reps": 12, "days_per_week": 5}
    if video_url:
        exercise["video_url"] = video_url
    if media_state:
        exercise["media_state"] = media_state
    plan = {
        "plan_metadata": {"patient_id": "1", "diagnosis_short": "Knee osteoarthritis", "start_date": "2026-09-21"},
        "verdict": "proceed",
        "phases": [{"phase_name": "Early", "goal": "Reduce pain", "exercises": [exercise]}],
        "drug_interactions": [],
        "safety_alerts": [dict(ALERT)],
        "__meta": {
            "safety": {
                "pipeline": "three-layer",
                "media_bindings": [
                    {
                        "claim_path": "phases.0.exercises.0",
                        "registry_id": "EX-1",
                        "media_state": "DOCTOR_MAY_ADD",
                        "reason": "a demonstration would help and the catalog has none",
                    }
                ],
            }
        },
    }
    # Approval/revision tests start from a server-confirmed demonstration.
    # The unconfirmed-URL bypass is covered in test_confirmed_plan_media.
    if video_url:
        plan["__meta"]["confirmed_media"] = {"phases.0.exercises.0": {
            "asset_id": "confirmed-fixture", "url": video_url,
            "exercise_fingerprint": exercise_fingerprint(exercise),
        }}
    return plan


class _Repo:
    def __init__(self, result: dict, edit_count: int = 2):
        self.rec = JobRecord(
            job_id="job1", status="succeeded", progress_step="done", result=result,
            error_code=None, error_message=None, created_at="2026-09-05T00:00:00Z",
            started_at=None, completed_at=None, edit_count=edit_count,
        )
        self.updated: dict | None = None
        self.claimed = False

    async def get(self, *, job_id, doctor_id, clinic_id):
        return self.rec

    async def update_result(
        self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True
    ):
        self.updated = result
        # The real repository only moves the revision when the write is an EDIT.
        if counts_as_edit:
            self.rec.edit_count += 1
        return self.rec.edit_count

    async def claim_for_approval(self, *, job_id, doctor_id, clinic_id, expected_edit_count=None):
        self.claimed = True
        return True

    async def release_approval_claim(self, *, job_id, doctor_id, clinic_id):
        pass

    async def mark_approved(self, *, job_id, doctor_id, clinic_id, plan_id):
        pass


class _Write:
    plan_id = 7
    patient_id = 1
    phase_count = 1
    exercise_count = 1
    medication_count = 0
    daily_task_count = 0
    output_language = "en"


class _Writer:
    def __init__(self):
        self.written: dict | None = None

    async def write_approved_plan(self, *, job_id, doctor_id, clinic_id, result_json, approved_by_id):
        self.written = result_json
        return _Write()


class _CurrentRepo(_Repo):
    """Explicit current-contract fixture; the shared _Repo preserves real payloads."""
    def __init__(self, result, edit_count=2):
        from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
        super().__init__(current_presentations(result), edit_count)


def _decision(repo=None, **kw) -> ApprovalDecision:
    if repo is not None:
        from app.features.plan_generation.application.presentation_authority import active_contract
        contract = active_contract(repo.rec.result)
        kw.setdefault('expected_master_revision', contract[0]['revision'] if contract else None)
    return ApprovalDecision(
        job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.APPROVE, note="ok", **kw
    )


def test_an_approval_of_a_stale_revision_is_refused_by_name():
    repo, writer = _CurrentRepo(_plan(video_url="https://v/x.mp4"), edit_count=3), _Writer()
    with pytest.raises(JobNotApprovable) as caught:
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=2)))
    assert "revision 3" in str(caught.value) and "revision 2" in str(caught.value)
    assert not repo.claimed and writer.written is None


def test_the_reviewed_revision_is_approved():
    repo, writer = _CurrentRepo(_plan(video_url="https://v/x.mp4"), edit_count=3), _Writer()
    out = asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=3)))
    assert out.status == "approved" and writer.written is not None


def test_an_older_client_that_sends_no_revision_must_review_and_reload():
    # A client that sends no revision cannot send dispositions either (they
    # require the reviewed revision), so its plan is one with no findings: an
    # incumbent result. A three-layer plan always carries a safety alert.
    plan = _plan(video_url="https://v/x.mp4")
    plan.pop("__meta")
    plan.pop("safety_alerts")
    repo, writer = _CurrentRepo(plan), _Writer()
    with pytest.raises(JobNotApprovable, match="reviewed revision"):
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, )))
    assert writer.written is None and not repo.claimed


def test_an_unanswered_media_question_never_blocks_approval_and_is_closed_without_a_video():
    """RG-5, OM-72, F18, HX L-30 (decided). It refused approval until answered."""
    repo, writer = _CurrentRepo(_plan()), _Writer()
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=2))
    )
    assert out.status == "approved" and writer.written is not None
    binding = writer.written["__meta"]["safety"]["media_bindings"][0]
    assert binding["closed_at_approval_without_video"] is True
    assert binding.get("accepted_without_video") is not True
    assert writer.written["phases"][0]["exercises"][0]["media_state"] == "unavailable"
    # The job's own copy records the closure too, without counting an edit.
    assert repo.updated is not None and repo.rec.edit_count == 2


def test_accepting_an_exercise_without_a_video_is_written_into_the_plan_and_read_back():
    repo, writer = _CurrentRepo(_plan()), _Writer()
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, finding_dispositions=ACK, expected_edit_count=2, media_accepted_without_video=("phases.0.exercises.0",))
        )
    )
    assert out.status == "approved"
    written = writer.written
    assert written is not None
    exercise = written["phases"][0]["exercises"][0]
    assert exercise["media_state"] == "unavailable"
    binding = written["__meta"]["safety"]["media_bindings"][0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["accepted_without_video"] is True
    # The job record carries the same answer for every later reader.
    assert repo.updated is written
    # Clinical need and the Doctor's explicit answer remain separate. Delivery
    # reads the acceptance against the unchanged original media question.
    still_asked = [{**written["__meta"]["safety"]["media_bindings"][0], "media_state": "DOCTOR_MAY_ADD"}]
    assert media_confirmations_from_plan(written, still_asked) == {
        "phases.0.exercises.0": "accepted-without-video"
    }


def test_a_video_the_doctor_added_answers_the_question():
    unanswered, accepted = _answer_media_questions(_plan(video_url="https://v/x.mp4"), set())
    assert unanswered == [] and accepted == []


def test_an_acceptance_for_a_path_nobody_asked_about_changes_nothing():
    plan = _plan(video_url="https://v/x.mp4")
    unanswered, accepted = _answer_media_questions(plan, {"phases.9.exercises.9", "phases.0.exercises.0"})
    assert unanswered == [] and accepted == []
    assert plan["phases"][0]["exercises"][0].get("media_state") is None


def test_a_deleted_exercise_leaves_no_question_behind():
    plan = _plan()
    plan["phases"][0]["exercises"] = []
    unanswered, accepted = _answer_media_questions(plan, set())
    assert unanswered == [] and accepted == []


# ── Round two, after Astra's adversarial probes ──


class _RecordingRepo(_CurrentRepo):
    def __init__(self, result: dict, edit_count: int = 2, claim_ok: bool = True):
        super().__init__(result, edit_count)
        self.claim_kwargs: dict | None = None
        self.claim_ok = claim_ok

    async def claim_for_approval(self, *, job_id, doctor_id, clinic_id, expected_edit_count=None):
        self.claimed = True
        self.claim_kwargs = {"expected_edit_count": expected_edit_count}
        return self.claim_ok


def test_the_claim_itself_carries_the_reviewed_revision():
    repo, writer = _RecordingRepo(_plan(video_url="https://v/x.mp4"), edit_count=3), _Writer()
    asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=3)))
    assert repo.claim_kwargs == {"expected_edit_count": 3}


def test_an_edit_that_lands_between_the_read_and_the_claim_is_refused_at_the_claim():
    # The snapshot matched (3 == 3) but the guarded UPDATE found another revision.
    repo, writer = _RecordingRepo(_plan(video_url="https://v/x.mp4"), edit_count=3, claim_ok=False), _Writer()
    with pytest.raises(JobNotApprovable) as caught:
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, finding_dispositions=ACK, expected_edit_count=3)))
    assert "edited after you reviewed it" in str(caught.value)
    assert writer.written is None and repo.updated is None


def test_a_refused_acknowledgement_persists_nothing_so_the_retry_quotes_the_same_revision():
    from app.features.plan_generation.domain import CriticalAckRequired

    plan = _plan()
    plan["drug_interactions"] = [{"title": "Warfarin + NSAID", "severity": "Block", "description": "x"}]
    repo, writer = _RecordingRepo(plan), _Writer()
    with pytest.raises(CriticalAckRequired):
        asyncio.run(
            ApprovePlanUseCase(repo, writer).execute(
                _decision(repo, finding_dispositions=ACK, expected_edit_count=2, media_accepted_without_video=("phases.0.exercises.0",))
            )
        )
    # Nothing was written: no acceptance, no claim, no plan. Revision stays 2.
    assert repo.updated is None and not repo.claimed and writer.written is None
    # And the retry with the acknowledgement, still quoting revision 2, succeeds.
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo,
                finding_dispositions=ACK,
                expected_edit_count=2,
                critical_safety_acknowledged=True,
                media_accepted_without_video=("phases.0.exercises.0",),
            )
        )
    )
    assert out.status == "approved" and repo.updated is not None


def test_the_acceptance_is_persisted_only_after_the_claim():
    order: list[str] = []

    class _OrderedRepo(_RecordingRepo):
        async def claim_for_approval(self, **kw):
            order.append("claim")
            return await super().claim_for_approval(**kw)

        async def update_result(self, **kw):
            order.append("acceptance")
            return await super().update_result(**kw)

    class _OrderedWriter(_Writer):
        async def write_approved_plan(self, **kw):
            order.append("plan")
            return await super().write_approved_plan(**kw)

    repo, writer = _OrderedRepo(_plan()), _OrderedWriter()
    asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, finding_dispositions=ACK, expected_edit_count=2, media_accepted_without_video=("phases.0.exercises.0",))
        )
    )
    # The plan is written first; the job's copy follows only after that succeeded.
    assert order == ["claim", "plan", "acceptance"]


def test_a_failed_plan_write_persists_no_acceptance_and_releases_the_claim():
    class _FailingWriter(_Writer):
        async def write_approved_plan(self, **kw):
            raise RuntimeError("database away")

    released: list[str] = []

    class _ReleasingRepo(_RecordingRepo):
        async def release_approval_claim(self, **kw):
            released.append("released")

    repo, writer = _ReleasingRepo(_plan()), _FailingWriter()
    with pytest.raises(RuntimeError):
        asyncio.run(
            ApprovePlanUseCase(repo, writer).execute(
                _decision(repo, finding_dispositions=ACK, expected_edit_count=2, media_accepted_without_video=("phases.0.exercises.0",))
            )
        )
    assert repo.updated is None, "the acceptance must not outlive a failed approval"
    assert released == ["released"]


def test_a_bare_scheme_or_the_acceptance_token_is_not_a_video_url():
    for bad in ("https://", "http://", "accepted-without-video"):
        plan = _plan(video_url=bad)
        unanswered, accepted = _answer_media_questions(plan, set())
        # Never a block (RG-5), never presented: removed and closed without a video.
        assert accepted == [] and unanswered == [], bad
        assert plan["phases"][0]["exercises"][0]["video_url"] == "", bad
        assert plan["__meta"]["safety"]["media_bindings"][0]["closed_at_approval_without_video"] is True
    unanswered, accepted = _answer_media_questions(_plan(video_url="https://media.example.org/x.mp4"), set())
    assert unanswered == [] and accepted == []


def test_a_deleted_exercise_closes_its_binding_so_delivery_asks_nothing():
    from app.features.plan_generation.application.candidate_delivery import _unconfirmed_media

    plan = _plan()
    plan["phases"][0]["exercises"] = []
    unanswered, accepted = _answer_media_questions(plan, set())
    assert unanswered == [] and accepted == []
    binding = plan["__meta"]["safety"]["media_bindings"][0]
    assert binding["media_state"] == "NOT_REQUIRED"
    # Delivery's own reader, on the artifact shape it judges: no open question.
    assert _unconfirmed_media({"media_bindings": plan["__meta"]["safety"]["media_bindings"]}, None) == []


def test_a_video_address_that_is_not_a_url_is_not_an_answer():
    plan = _plan(video_url=".")
    unanswered, accepted = _answer_media_questions(plan, set())
    assert accepted == [] and unanswered == []
    assert plan["phases"][0]["exercises"][0]["video_url"] == ""
    assert plan["__meta"]["safety"]["media_bindings"][0]["closed_at_approval_without_video"] is True
