"""What the code says about two safety mechanisms is what they do (ledger C2-2, C2-5).

C2-2: candidate_delivery.may_deliver carried an emptied-safety-section check under a comment saying
"the doctor writes it, or nothing is delivered" - a delivery-path lock. The production delivery caller
(plan_writer) hands it plan_writer.delivery_view, which carries the phases only, so that check never
fires at delivery. The lock that does protect the patient is APPROVAL (approval_use_case
_blank_required_leaves refuses an empty doctor-completable section). Proven through the real approval
use case over a real bench plan whose safety alerts the verifier refused; the comment now names
approval (419a678).

C2-5: the repair branch claimed `prune_plan` "removes the dependents" (goals or criteria that mention a
withheld item). It removes only the enumerated leaves and the medication-identity closure; dependent
prose stays and the withheld item is named to the doctor. Proven on the delivered body; the comment now
says so (419a678).
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.application.candidate_delivery import DoctorApproval, may_deliver
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.pipeline.plan_body import prune_plan
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind, JobNotApprovable
from app.features.plan_generation.domain.findings import finding_id
from app.features.plan_generation.infrastructure.plan_writer import delivery_view
from app.features.plan_generation.jobs.worker import _outcome_to_result
from tests.bench import candidate_hooks
from tests.unit.test_an_empty_safety_section_always_asks_the_doctor import _refuse
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _Repo, _Writer, _decision
from tests.unit.test_generate_broadly_warn_precisely import _EditRepo, _edit
from tests.unit.test_a_doctor_draft_is_approvable_once_the_doctor_writes_the_plan import _refresh
from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
from tests.unit.test_candidate_final_plan_contract import run

APP = Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation" / "application"
ALERT = {"alert": "Stop and call the clinic", "detail": "New calf swelling ends the session."}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _approve(repo, *, extra=()):
    findings = repo.rec.result.get("findings") or []
    answers = [{"finding_id": f["finding_id"], "disposition": "acknowledged"} for f in findings if f.get("finding_id")]
    answers += [{"finding_id": fid, "disposition": "acknowledged"} for fid in extra]
    return asyncio.run(ApprovePlanUseCase(repo, writer := _Writer()).execute(ApprovalDecision(
        job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.APPROVE, note="ok",
        expected_edit_count=repo.rec.edit_count, finding_dispositions=answers,
        expected_master_revision=_decision(repo).expected_master_revision,
    ))), writer


def test_c2_2_an_emptied_safety_section_is_refused_at_approval_until_the_doctor_writes_it():
    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _refuse("safety_alerts")})
    result = _outcome_to_result(to_generation_outcome(outcome, "en"))
    assert result["safety_alerts"] == []
    repo = _EditRepo(result)
    # This historical bench payload has no presentation contract; both
    # independent blockers must remain visible, without fabricating a master.
    # Owner order (approval_readiness): clinical blockers first, presentation
    # readiness LAST - an edit the clinical blocker needs re-invalidates every
    # translation, so the doctor is sent to the clinical gap first.
    from app.features.plan_generation.application.approval_readiness import approval_blockers
    blockers = approval_blockers(status="succeeded", result=result, episode_status=None,
        current_revision=repo.rec.edit_count, expected_edit_count=repo.rec.edit_count)
    blank = [i for i, blocker in enumerate(blockers) if "safety_alerts" in blocker.message]
    assert blank and blockers[blank[0]].reason == "REQUIRED_SECTION_BLANK"
    assert blockers[-1].reason == "PRESENTATION_NOT_READY" and blank[0] < len(blockers) - 1
    with pytest.raises(JobNotApprovable) as refused:
        _approve(repo)
    assert refused.value.reason == "REQUIRED_SECTION_BLANK"
    assert not repo.claimed

    # Save through the real edit boundary; new prose cannot activate stale views.
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta", None)
    edited["safety_alerts"] = [dict(ALERT)]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    with pytest.raises(JobNotApprovable) as pending:
        _approve(repo)
    assert pending.value.reason == "PRESENTATION_NOT_READY"
    # Real explicit refresh orchestration, with an offline translator/verifier.
    _refresh(repo, "en")
    approved, writer = _approve(repo, extra=[finding_id(ALERT["alert"], ALERT["detail"])])
    assert approved.status == "approved" and writer.written["safety_alerts"]


def test_c2_2_the_production_delivery_view_cannot_carry_that_check():
    """may_deliver's emptied-section branch reads `plan.<section>` and `withheld`; the view plan_writer
    builds from the persisted rows has neither, so delivery never decides it. The comment says so."""
    view = delivery_view(subject={"patient_id": 1, "clinic_id": 1}, media_bindings=[],
                         phases=[{"phase_number": 1, "exercises": []}], verdict="caution", signature="")
    assert set(view["plan"]) == {"phases"} and "withheld" not in view
    decision = may_deliver(view, DoctorApproval(doctor_id=1, artifact_signature="", approved_at="x"))
    assert not [r for r in decision.reasons if "safety" in r]
    source = (APP / "candidate_delivery.py").read_text(encoding="utf-8")
    assert "WHERE THIS IS ENFORCED (ledger C2-2): at APPROVAL" in source
    assert "The doctor writes\n    # it, or nothing is delivered." not in source


def test_c2_5_prune_plan_removes_the_withheld_leaf_and_keeps_dependent_prose():
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    plan = outcome.artifact["plan"]
    phase = next(i for i, p in enumerate(plan["phases"]) if len(p.get("exercises") or []) >= 1 and p.get("goal"))
    goal = plan["phases"][phase]["goal"]
    pruned = prune_plan(plan, [f"phases.{phase}.exercises.0"])
    assert len(pruned["phases"][phase]["exercises"]) == len(plan["phases"][phase]["exercises"]) - 1
    assert pruned["phases"][phase]["goal"] == goal  # dependent prose is not removed
    source = (APP / "candidate_pipeline.py").read_text(encoding="utf-8")
    assert "`prune_plan` removes the dependents" not in source
    assert "answered by `prune_plan`, which removes only the enumerated" in source
