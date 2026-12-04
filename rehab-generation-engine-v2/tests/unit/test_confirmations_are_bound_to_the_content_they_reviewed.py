"""A doctor's confirmation stands only while the content it reviewed stands (P4, Codex DB-01..03b).

Before: every confirmation the doctor records through an edit (a draft exercise
confirmed, the programme length confirmed, the acute activation permitted) and
every finding disposition outlived later edits that changed what it was about.
`EditPlanUseCase` copied `__meta` into every revision (approval_use_case.py
`edited["__meta"] = deepcopy(stored_meta)`), and the gates read only a state:
the timeline gate `state == CONFIRMED`, the exercise gate `exercise_id ==
present`, the acute gate `decision == ACTIVATION_PERMITTED`, and a verification
finding kept the id the pipeline gave it whatever happened to the item it is
about. Codex approved a plan changed to 99 repetitions and 52 weeks on the old
confirmations.

After: each record carries the fingerprint of exactly the content it reviewed
(review_binding.py). An edit that changes that content removes the record and
writes a server invalidation entry (`__meta.review_invalidations`); the item
is awaiting again and approval refuses it by its own reason. Content the edit
did not touch keeps its confirmation. A verification finding whose item
changed gets a new id, so a disposition made on the old content decides
nothing (FINDING_DISPOSITION_INVALIDATED).

Each case runs the real use cases over an in-memory job repository: confirm,
edit, approve.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from copy import deepcopy

import pytest

from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    EditPlanUseCase,
    exercise_drafts_awaiting_doctor,
    timeline_awaiting_doctor,
)
from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal
from app.features.plan_generation.domain.findings import finding_id
from tests.unit.test_a_plan_without_exercises_is_never_approved import ALERT, _ack
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    _plan_with_drafts,
)
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _Writer,
    _decision,
)
from tests.unit.test_generate_broadly_warn_precisely import _acute_plan, _CurrentEditRepo, _edit
from tests.unit.test_timeline_grounded_once_and_registry_support_server_built import (
    _awaiting_plan,
)

MEDIA = ("phases.0.exercises.0",)


def _save(repo, change) -> dict:
    """One doctor edit: the stored plan as the screen sends it, changed by `change`."""
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta", None)
    change(edited)
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    return repo.updated


def _approve(repo, dispositions=None):
    # These manually assembled fixtures test review binding, not translation.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    writer = _Writer()
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo,
                expected_edit_count=repo.rec.edit_count,
                finding_dispositions=tuple(_ack() if dispositions is None else dispositions),
                media_accepted_without_video=MEDIA,
            )
        )
    )
    return out, writer


def _refused(repo, dispositions=None) -> JobNotApprovable:
    with pytest.raises(JobNotApprovable) as caught:
        _approve(repo, dispositions)
    return caught.value


def _invalidations(stored: dict, kind: str) -> list[dict]:
    return [row for row in stored["__meta"].get("review_invalidations") or [] if row.get("kind") == kind]


def _dose(value):
    def change(edited):
        edited["phases"][0]["exercises"][0]["reps"] = value

    return change


def _goal(edited):
    edited["phases"][0]["goal"] = "Reduce pain and swelling"


# ── (a) a confirmed draft exercise whose dose is changed afterwards ──────────


def _confirmed_exercise_repo():
    repo = _CurrentEditRepo(_plan_with_drafts())

    def confirm(edited):
        del edited["phases"][0]["exercises"][1]
        edited["plan_metadata"]["confirmed_exercises"] = ["phases.0.exercises.0"]

    stored = _save(repo, confirm)
    assert exercise_drafts_awaiting_doctor(stored) == []
    return repo


def test_a_dose_change_after_an_exercise_confirmation_reopens_the_draft():
    repo = _confirmed_exercise_repo()
    stored = _save(repo, _dose(99))
    assert exercise_drafts_awaiting_doctor(stored) == ["phases.0.exercises.0"]
    assert "phases.0.exercises.0" not in (stored["__meta"].get("exercise_confirmations") or {})
    [entry] = _invalidations(stored, "exercise_confirmation")
    assert entry["path"] == "phases.0.exercises.0" and entry["revision"] == repo.rec.edit_count
    # REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are
    # never doctor tasks): the retired confirmation is recorded as above, and
    # the changed draft exercise is editable content the doctor confirms by approving the plan
    # as shown - approval no longer refuses with EXERCISE_DRAFT_UNCONFIRMED.
    out, writer = _approve(repo)
    assert out.status == "approved" and writer.written["phases"][0]["exercises"][0]["reps"] == 99


def test_reconfirming_the_changed_exercise_unlocks_approval():
    repo = _confirmed_exercise_repo()
    _save(repo, _dose(99))

    def reconfirm(edited):
        edited["plan_metadata"]["confirmed_exercises"] = ["phases.0.exercises.0"]

    _save(repo, reconfirm)
    out, writer = _approve(repo)
    assert out.status == "approved" and writer.written["phases"][0]["exercises"][0]["reps"] == 99


def test_an_edit_elsewhere_keeps_the_exercise_confirmation():
    repo = _confirmed_exercise_repo()
    stored = _save(repo, _goal)
    assert exercise_drafts_awaiting_doctor(stored) == []
    assert _invalidations(stored, "exercise_confirmation") == []
    out, _ = _approve(repo)
    assert out.status == "approved"


def test_a_confirmation_record_without_a_content_binding_does_not_clear_the_draft():
    repo = _confirmed_exercise_repo()
    record = repo.rec.result["__meta"]["exercise_confirmations"]["phases.0.exercises.0"]
    record.pop("subject_fingerprint")
    assert exercise_drafts_awaiting_doctor(repo.rec.result) == ["phases.0.exercises.0"]


# ── (b) a confirmed programme length changed afterwards ─────────────────────


def _confirmed_timeline_repo():
    repo = _CurrentEditRepo(_awaiting_plan())

    def confirm(edited):
        edited["plan_metadata"]["total_duration_weeks"] = 8
        edited["plan_metadata"]["timeline_confirmed"] = True

    stored = _save(repo, confirm)
    assert timeline_awaiting_doctor(stored) == []
    return repo


def _weeks(value):
    def change(edited):
        edited["plan_metadata"]["total_duration_weeks"] = value

    return change


def test_a_duration_change_after_the_timeline_confirmation_reopens_it():
    repo = _confirmed_timeline_repo()
    stored = _save(repo, _weeks(52))
    assert stored["plan_metadata"]["total_duration_days"] == 364
    assert timeline_awaiting_doctor(stored) != []
    assert "timeline_confirmation" not in stored["__meta"]
    [entry] = _invalidations(stored, "timeline_confirmation")
    assert entry["revision"] == repo.rec.edit_count and entry["confirmed_revision"] == repo.rec.edit_count - 1
    # REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are
    # never doctor tasks): the retired confirmation is recorded as above, and
    # the changed programme length is editable content the doctor confirms by approving the plan
    # as shown - approval no longer refuses with TIMELINE_UNCONFIRMED.
    out, writer = _approve(repo)
    assert out.status == "approved" and writer.written["plan_metadata"]["total_duration_days"] == 364


def test_an_edit_that_leaves_the_timeline_keeps_its_confirmation():
    repo = _confirmed_timeline_repo()
    stored = _save(repo, _goal)
    assert timeline_awaiting_doctor(stored) == []
    assert stored["__meta"]["timeline_confirmation"]["state"] == "CONFIRMED"
    out, _ = _approve(repo)
    assert out.status == "approved"


# ── (c) a plan edited after the acute activation was permitted ───────────────


def _permitted_repo():
    repo = _CurrentEditRepo(_acute_plan())

    def permit(edited):
        edited["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {
            "decision": sr.ACTIVATION_PERMITTED,
            "note": "Evaluated in clinic; ECG normal.",
        }

    stored = _save(repo, permit)
    assert sr.acute_review_awaiting_doctor(stored) is False
    return repo


def test_a_plan_edit_after_the_activation_permission_reopens_the_acute_review():
    repo = _permitted_repo()
    stored = _save(repo, _dose(99))
    assert sr.acute_review_awaiting_doctor(stored) is True
    assert "acute_review" not in stored["__meta"]
    [entry] = _invalidations(stored, "acute_review")
    assert entry["revision"] == repo.rec.edit_count
    assert entry["previous"]["note"] == "Evaluated in clinic; ECG normal."
    refusal = _refused(repo)
    assert refusal.reason == ApprovalRefusal.ACUTE_REVIEW_UNDECIDED


def test_permitting_again_on_the_edited_plan_unlocks_approval():
    repo = _permitted_repo()
    _save(repo, _dose(99))

    def permit(edited):
        edited["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {
            "decision": sr.ACTIVATION_PERMITTED,
            "note": "Reassessed with the new dose.",
        }

    stored = _save(repo, permit)
    assert stored["__meta"]["acute_review"]["note"] == "Reassessed with the new dose."
    out, _ = _approve(repo)
    assert out.status == "approved"


def test_a_save_that_changes_nothing_keeps_the_activation_permission():
    repo = _permitted_repo()
    recorded = deepcopy(repo.rec.result["__meta"]["acute_review"])
    stored = _save(repo, lambda edited: None)
    assert stored["__meta"]["acute_review"] == recorded
    assert _invalidations(stored, "acute_review") == []
    out, _ = _approve(repo)
    assert out.status == "approved"


# ── (d) a finding whose item is changed after the doctor's disposition ───────

DOSE_FINDING = {
    "finding_id": "c4dose000001",
    "code": "EXERCISE_DOSE_AWAITING_DOCTOR",
    "claim_path": "phases.0.exercises.0",
    "message_key": "finding.EXERCISE_DOSE_AWAITING_DOCTOR",
    "detail": "the dose was not stated",
}


def _finding_repo():
    plan = _acute_plan()  # a complete delivered plan; its acute review is removed below
    plan["__meta"].pop("artifact")
    plan["findings"] = [dict(DOSE_FINDING)]
    return _CurrentEditRepo(plan)


def _dispositions(stored):
    return _ack(*({"finding_id": row["finding_id"], "disposition": "acknowledged"} for row in stored["findings"]))


def test_a_disposition_made_before_its_item_changed_decides_nothing():
    repo = _finding_repo()
    decided_on = _dispositions(repo.rec.result)
    stored = _save(repo, _dose(99))
    [row] = stored["findings"]
    assert row["finding_id"] != DOSE_FINDING["finding_id"]
    [entry] = _invalidations(stored, "finding_disposition")
    assert entry["previous_finding_id"] == DOSE_FINDING["finding_id"]
    assert entry["finding_id"] == row["finding_id"] and entry["path"] == "phases.0.exercises.0"
    refusal = _refused(repo, decided_on)
    assert refusal.reason == ApprovalRefusal.FINDING_DISPOSITION_INVALIDATED
    assert refusal.details["finding_ids"] == [row["finding_id"]]


def test_a_disposition_on_the_changed_item_approves():
    repo = _finding_repo()
    stored = _save(repo, _dose(99))
    out, writer = _approve(repo, _dispositions(stored))
    assert out.status == "approved"
    recorded = {row["finding_id"] for row in writer.written["__meta"]["finding_dispositions"]}
    assert stored["findings"][0]["finding_id"] in recorded


def test_an_edit_elsewhere_keeps_the_finding_and_its_disposition():
    repo = _finding_repo()
    decided_on = _dispositions(repo.rec.result)
    stored = _save(repo, _goal)
    assert stored["findings"][0]["finding_id"] == DOSE_FINDING["finding_id"]
    assert _invalidations(stored, "finding_disposition") == []
    out, _ = _approve(repo, decided_on)
    assert out.status == "approved"


def test_a_changed_safety_alert_names_its_old_disposition_as_invalidated():
    repo = _finding_repo()
    decided_on = _dispositions(repo.rec.result)

    def reword(edited):
        edited["safety_alerts"][0]["detail"] = "Any chest pain or breathlessness ends the session."

    stored = _save(repo, reword)
    [entry] = _invalidations(stored, "finding_disposition")
    assert entry["previous_finding_id"] == finding_id(ALERT["alert"], ALERT["detail"])
    # The reworded alert is the plan's content, confirmed by approving it
    # (minimum safety layer, owner 2026-10-07): no decision on it is required.
    _approve(repo, decided_on)


# ── the revision CAS is untouched ───────────────────────────────────────────


def test_an_edit_against_an_old_revision_is_still_refused():
    repo = _finding_repo()
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    stale = _edit(edited, repo)
    _save(repo, _goal)
    with pytest.raises(JobNotApprovable) as caught:
        asyncio.run(EditPlanUseCase(repo).execute(stale))
    assert caught.value.reason == ApprovalRefusal.STALE_MASTER_REVISION


# ── the disclosure confirmation follows the same rule ───────────────────────


def _confirmed_disclosure_repo():
    from app.features.plan_generation.application.approval_use_case import disclosures_awaiting_doctor

    plan = _acute_plan()
    plan["__meta"]["artifact"] = {
        "disclosure_provenance": [{"claim_path": "phases.0.goal", "verification": "server_source_sentence"}]
    }
    repo = _CurrentEditRepo(plan)
    stored = _save(repo, lambda edited: edited["plan_metadata"].__setitem__("disclosures_confirmed", True))
    assert disclosures_awaiting_doctor(stored) == []
    return repo, disclosures_awaiting_doctor


def test_a_change_to_a_confirmed_disclosure_reopens_it():
    repo, awaiting = _confirmed_disclosure_repo()
    stored = _save(repo, _goal)
    assert awaiting(stored) == ["phases.0.goal"]
    [entry] = _invalidations(stored, "disclosure_confirmation")
    assert entry["revision"] == repo.rec.edit_count
    # REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are
    # never doctor tasks): the retired confirmation is recorded as above, and
    # the changed disclosure sentence is editable content the doctor confirms by approving the plan
    # as shown - approval no longer refuses with DISCLOSURE_UNCONFIRMED.
    out, _ = _approve(repo)
    assert out.status == "approved"


def test_an_edit_elsewhere_keeps_the_disclosure_confirmation():
    repo, awaiting = _confirmed_disclosure_repo()
    stored = _save(repo, _dose(20))
    assert awaiting(stored) == []
    assert _invalidations(stored, "disclosure_confirmation") == []


def test_a_permission_given_with_the_change_replaces_the_old_one_on_the_record():
    repo = _permitted_repo()

    def change_and_permit(edited):
        _dose(99)(edited)
        edited["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {
            "decision": sr.ACTIVATION_PERMITTED,
            "note": "Reassessed with the new dose.",
        }

    stored = _save(repo, change_and_permit)
    assert stored["__meta"]["acute_review"]["note"] == "Reassessed with the new dose."
    assert stored["__meta"]["acute_review"]["revision"] == repo.rec.edit_count
    [entry] = _invalidations(stored, "acute_review")
    assert entry["previous"]["note"] == "Evaluated in clinic; ECG normal."
    out, _ = _approve(repo)
    assert out.status == "approved"
