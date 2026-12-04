"""NEVER-FAIL d34 (approval half) and DOCTOR-CONFIRMS (owner 2026-10-04).

"A generation is completed and confirmed only when the doctor confirms and
approves it; until then the plan is a draft awaiting approval, never failed."

An internal stop is delivered as a doctor draft (application/doctor_draft.py):
the plan contract's fail-closed body - an ABSTAINING verdict, no phases - and a
Doctor Attention finding. Approval refuses an abstaining result and a plan with
no exercise, which is right while the draft is empty. The draft's promise is
that the doctor writes the plan in the review screen and approves it. These
tests drive that promise end to end over a REAL draft (the bench pipeline with
an unusable author answer): the reviewed result is round-tripped through the
edit use case exactly as the review screen sends it - the server's verdict
untouched, phases, an exercise and the required sections written by the
doctor - and the approval must then succeed, and what is delivered must be
deliverable (`delivery_view` derives PROCEED only from proceed/caution).

Kept refusals, pinned here so they stay what they are:
- an EMPTY draft (abstaining, no phases) is still refused at approval;
- a draft the doctor saved without any exercise is still refused (A-CLIN-2);
- a stored artifact that no longer matches its signature is still refused
  (integrity; tests/unit/test_the_signed_artifact_is_persisted_once.py).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import doctor_draft
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    EditPlanUseCase,
)
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from app.features.plan_generation.domain.findings import finding_id
from app.features.plan_generation.infrastructure.plan_writer import delivery_view
from app.features.plan_generation.jobs.worker import _outcome_to_result
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _Repo, _Writer
from tests.unit.test_never_fail_internal_stops import _run

LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
ALERT = {"alert": "Stop and call the clinic", "detail": "New swelling ends the session."}


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _draft_result(hooks, language: str) -> dict:
    """The stored job result of a real doctor draft (author answer unusable)."""

    class Malformed(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            response = await super().call_with_tool(req)
            if req.generation_stage == "author_grounded_rehabilitation_plan":
                object.__setattr__(response, "tool_input", None)
            return response

    outcome = _run(Malformed(hooks=hooks), language=language)
    assert outcome.artifact["delivery"] == doctor_draft.DOCTOR_DRAFT_DELIVERY
    result = _outcome_to_result(to_generation_outcome(outcome, language))
    # An unusable model answer is a technical stop: said as one, never as a
    # statement about the patient (doctor_draft._VERDICT_BY_CAUSE).
    assert result["verdict"] == "technical_interruption"
    assert result["phases"] == []
    return result


class _EditRepo(_Repo):
    def __init__(self, result, edit_count=2):
        # Preserve the real masterless generated draft; the approval-only
        # parent fixture now supplies synthetic current presentations.
        original = deepcopy(result)
        super().__init__(result, edit_count)
        self.rec = replace(self.rec, result=original)

    async def update_result(self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True):
        self.updated = result
        self.rec = replace(self.rec, result=result, edit_count=self.rec.edit_count + (1 if counts_as_edit else 0))
        return self.rec.edit_count


def _doctor_writes_the_plan(reviewed: dict, *, with_exercise: bool = True, language="en") -> dict:
    """What the review screen sends: the reviewed result, the doctor's content
    added, the server's verdict and abstention reason untouched."""
    edited = deepcopy(reviewed)
    edited.pop("__meta", None)
    edited["plan_metadata"]["diagnosis_short"] = "Knee arthroplasty"
    edited["phases"] = [
        {
            "phase_number": 1,
            "phase_name": "Early",
            "goal": "Walk with a frame",
            "duration": "Weeks 1-2",
            "duration_days": 14,
            "exercises": (
                [
                    {
                        "name": "Heel slides",
                        "sets": 2,
                        "reps": 10,
                        "frequency": "twice daily",
                        # This synthetic doctor writes a daily prescription.
                        "days_per_week": 7,
                        "instructions": "Slide the heel towards you and back.",
                    }
                ]
                if with_exercise
                else []
            ),
        }
    ]
    edited["safety_alerts"] = [dict(ALERT)]
    if language != "en":
        from app.features.plan_generation.application.plan_presentations import presentation_texts, _replace_text
        from app.features.plan_generation.infrastructure.fixture_provider import in_script
        for path, text in presentation_texts(edited).items():
            _replace_text(edited, path, in_script("translated " + text, language))
    return edited


def _edit(repo, edited, language="en") -> None:
    asyncio.run(
        EditPlanUseCase(repo).execute(
            ApprovalDecision(
                job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.EDIT,
                note="doctor wrote the plan", edited_result=edited,
                expected_edit_count=repo.rec.edit_count,
                edited_language=language,
            )
        )
    )


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_doctor_written_draft_enters_the_verified_presentation_workflow(hooks, language):
    from app.features.plan_generation.application.presentation_authority import active_contract, presentation_blocker
    from app.features.plan_generation.application.plan_presentations import pending_localized_edit
    repo = _EditRepo(_draft_result(hooks, language))
    _edit(repo, _doctor_writes_the_plan(repo.rec.result, language=language), language)
    contract = active_contract(repo.rec.result)
    assert contract is not None, "A saved doctor draft must be refreshable, not permanently masterless"
    master, views = contract
    assert presentation_blocker(repo.rec.result) is not None
    if language != "en":
        assert pending_localized_edit(master)["language"] == language


def _approve(repo, writer):
    from app.features.plan_generation.application.presentation_authority import active_contract
    contract = active_contract(repo.rec.result)
    findings = repo.rec.result.get("findings") or []
    dispositions = [{"finding_id": f["finding_id"], "disposition": "acknowledged"} for f in findings if f.get("finding_id")]
    for alert in repo.rec.result.get("safety_alerts") or []:
        dispositions.append({"finding_id": finding_id(alert["alert"], alert["detail"]), "disposition": "acknowledged"})
    return asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            ApprovalDecision(
                job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.APPROVE, note="ok",
                expected_edit_count=repo.rec.edit_count, finding_dispositions=dispositions,
                expected_master_revision=contract[0]["revision"] if contract else None,
            )
        )
    )


def _refresh(repo, language):
    """Explicit separate refresh, real orchestration with an offline translator/checker."""
    from app.features.plan_generation.application.presentation_refresh import refresh_master_presentations
    from app.features.plan_generation.application.presentation_authority import active_contract
    from app.features.plan_generation.application.plan_presentations import TRANSLATE_STAGE
    master, prior = active_contract(repo.rec.result)
    stages = []

    async def call(request):
        stages.append(request.generation_stage)
        payload = json.loads(request.user_message)
        if request.generation_stage == TRANSLATE_STAGE:
            answer = {}
            for identifier, row in payload["source"]["entries"].items():
                numbers = re.findall(r"\d+(?:[.,]\d+)?", row["text"])
                words = {"en": "Normalized text", "ru": "Проверенный текст", "uz": "Tekshirilgan matn", "uz_cyrl": "Текширилган матн", "uz-cyrl": "Текширилган матн"}
                answer[identifier] = {target: " ".join([words[target], *numbers]) for target in row["targets"]}
            return SimpleNamespace(tool_input={"translations": answer})
        return SimpleNamespace(tool_input={"faithful": {identifier: {target: True for target in texts}
            for identifier, texts in payload["translations"].items()}, "issues": []})

    policy = SimpleNamespace(field_classification_map={}, acute_disposition_rules={},
        classification_of=lambda key: "CLINICAL_REQUIRED",
        privacy_policy_for=lambda provider: SimpleNamespace(allowed_classifications={"CLINICAL_REQUIRED"}))
    normalized = {}
    views = asyncio.run(refresh_master_presentations(master=master, requested_language=language,
        call=call, record=lambda *args: None, deadline=time.monotonic()+180,
        policy=policy, provider="offline-fixture", previous_presentations=prior, normalized=normalized))
    assert stages == ["translate_plan_presentations", "verify_plan_presentations"]
    current = normalized.get("master", master)
    result = deepcopy(repo.rec.result)
    result.update(deepcopy(current["plan"]))
    result["__meta"]["clinical_master"] = current
    result["__meta"]["plan_presentations"] = views
    repo.rec = replace(repo.rec, result=result)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_doctor_writes_the_draft_and_approves_it(hooks, language):
    repo, writer = _EditRepo(_draft_result(hooks, language)), _Writer()
    _edit(repo, _doctor_writes_the_plan(repo.rec.result, language=language), language)
    stored = repo.updated
    assert stored["phases"][0]["exercises"], "the doctor's exercise is stored"
    with pytest.raises(JobNotApprovable) as pending:
        _approve(repo, writer)
    assert pending.value.reason == "PRESENTATION_NOT_READY"
    _refresh(repo, language)
    out = _approve(repo, writer)
    assert out.status == "approved" and writer.written is not None
    # What is delivered is deliverable: the delivery view proceeds.
    view = delivery_view(subject={}, media_bindings=[], phases=[], verdict=writer.written["verdict"], signature="s")
    assert view["disposition"] == "PROCEED", writer.written["verdict"]
    # The server's record says the doctor wrote it; the generator's abstention stays on record.
    authored = stored["__meta"]["doctor_authored_plan"]
    assert authored["doctor_id"] == 1 and authored["generated_verdict"] == "technical_interruption"


def test_an_empty_draft_is_still_refused(hooks):
    repo, writer = _EditRepo(_draft_result(hooks, "en")), _Writer()
    with pytest.raises(JobNotApprovable):
        _approve(repo, writer)
    assert writer.written is None and not repo.claimed


def test_a_draft_saved_without_an_exercise_is_still_refused(hooks):
    repo, writer = _EditRepo(_draft_result(hooks, "en")), _Writer()
    _edit(repo, _doctor_writes_the_plan(repo.rec.result, with_exercise=False))
    _refresh(repo, "en")
    with pytest.raises(JobNotApprovable, match="exercise"):
        _approve(repo, writer)
    assert writer.written is None and not repo.claimed
