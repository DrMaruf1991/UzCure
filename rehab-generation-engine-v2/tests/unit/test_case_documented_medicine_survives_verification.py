"""MED-1: a medicine the case documents as current is never removed by a verification doubt.

STAGING EVIDENCE (job 8b29f360, TKA, 2026-10-10; live probe staging-probes/MED-1): the case states
"Тапентадол 50 мг внутрь при боли до 2 раз в день, курс не более 5 дней" (fact-28, a current, present
medication fact). The author scheduled it at medication_schedule.7; the verifier SUPPORTED the name,
dose, frequency, duration, instructions, time and notes from fact-28 and answered
INSUFFICIENT_INFORMATION only on the row's inclusion and on `open_course` (whether the five-day course
is still running). The delivered plan had no Tapentadol: `_scope_repair` took every non-SUPPORTED leaf
as refused content, the row leaf is the whole row, and the only rescue (`doctor_proposals`) is a policy
switch the unsigned staging bundle leaves off.

Replays the recorded verdicts through the REAL stages (_scope_repair -> _repair_and_recheck ->
_withhold_unverified -> _settle_doctor_items) under BOTH policy values and the staging bundle itself:
the invariant must not depend on a policy key.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline, _RunState
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.application.pipeline.plan_metadata import timeline_inputs
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.execution_contract import ExecutionContract

REPO = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((REPO / "tests/fixtures/staging_20261010_medication_safety.json").read_text(encoding="utf-8"))
ROW = "medication_schedule.7"


def _tka():
    job = FIXTURE["8b29f360"]
    plan = copy.deepcopy(job["plan"])
    authored_row = next(json.loads(s["support"][0]["text"]) for s in job["statements"]
                        if s["claim_path"] == ROW + ".medication")
    assert authored_row["medication"] == "Tapentadol"
    plan["medication_schedule"].insert(7, authored_row)  # the row as authored, before pruning
    return job, plan


def _replay(plan, verdicts, statements, facts, *, doctor_proposals):
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._execution = ExecutionContract(doctor_proposals=doctor_proposals, repair_operations=0)
    pipe._generation_deadline = None
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None)
    outcome.timeline = {"paths": [], "reasons": {}}
    run = _RunState(
        outcome=outcome, authored={"plan": plan}, authored_safety=copy.deepcopy(plan),
        candidates=[], kept=list(statements), script_injected=set(), verdicts=list(verdicts),
        by_need=None, offered_ids=set(), target_language="en",
        derived_timeline_inputs=timeline_inputs(plan), withheld=[],
        assessment={"facts": facts}, call=None, original_sources=None, pack=[], patient_fact_ids=set(),
        report=None, signal=None, started=0.0,
    )

    async def go():
        for stage in (pipe._scope_repair, pipe._repair_and_recheck, pipe._withhold_unverified,
                      pipe._settle_doctor_items):
            assert await stage(run) is None
    asyncio.run(go())
    return run, outcome


def _staging_policy() -> bool:
    payload = json.loads((REPO / "policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json").read_text(encoding="utf-8"))
    return ExecutionContract.from_bundle(bundle_from_payload(payload)).doctor_proposals


def test_the_recording_is_a_course_status_doubt_on_a_fully_supported_row():
    job, _ = _tka()
    verdicts = {v["claim_path"]: v for v in job["verdicts"] if v["claim_path"].startswith(ROW)}
    for leaf in ("medication", "dose", "frequency", "duration", "instructions", "time", "notes"):
        assert verdicts[f"{ROW}.{leaf}"]["verdict"] == "SUPPORTED"
        assert "fact-28" in verdicts[f"{ROW}.{leaf}"]["source_ids"]
    assert verdicts[ROW]["verdict"] == verdicts[ROW + ".open_course"]["verdict"] == "INSUFFICIENT_INFORMATION"
    fact = next(f for f in job["facts"] if f["fact_id"] == "fact-28")
    assert (fact["category"], fact["presence"], fact["temporality"]) == ("medication", "present", "current")


@pytest.mark.parametrize("policy", ["proposals_off", "proposals_on", "staging_bundle"])
def test_case_documented_medicine_is_delivered_flagged_under_every_policy(policy):
    job, plan = _tka()
    proposals = {"proposals_off": False, "proposals_on": True, "staging_bundle": _staging_policy()}[policy]
    run, outcome = _replay(plan, job["verdicts"], job["statements"], job["facts"], doctor_proposals=proposals)
    assert ROW not in run.content_withheld, "Tapentadol (documented current, fully SUPPORTED) was deleted"
    assert ROW + ".open_course" not in run.content_withheld
    assert ROW not in outcome.withheld_paths
    assert run.doctor_proposals[ROW]["verified"] is False
    flagged = [f for f in outcome.findings if f["kind"] == "medication_awaiting_doctor"]
    assert len(flagged) == 1 and flagged[0]["paths"] == [ROW]
    assert flagged[0]["fact_ids"] == {ROW: ["fact-28"]}
    assert flagged[0]["decision_class"] == "editable_field"
    assert not any(ROW in f.get("paths", []) for f in outcome.findings if f["kind"] == "unverified_claims_withheld")


def _with_verdict(verdicts, path, **change):
    return [dict(v, **change) if v["claim_path"] == path else v for v in verdicts]


@pytest.mark.parametrize("proposals", [False, True])
def test_a_contradicted_identity_still_removes_the_row(proposals):
    job, plan = _tka()
    verdicts = _with_verdict(job["verdicts"], ROW + ".medication", verdict="CONTRADICTED", reason_codes=["CONTRADICTED"])
    run, outcome = _replay(plan, verdicts, job["statements"], job["facts"], doctor_proposals=proposals)
    assert ROW in run.content_withheld
    assert ROW not in run.doctor_proposals
    assert not any(f["kind"] == "medication_awaiting_doctor" for f in outcome.findings)


def test_a_contradicted_row_still_removes_the_row():
    job, plan = _tka()
    verdicts = _with_verdict(job["verdicts"], ROW, verdict="CONTRADICTED", reason_codes=["COURSE_ENDED"])
    run, _ = _replay(plan, verdicts, job["statements"], job["facts"], doctor_proposals=False)
    assert ROW in run.content_withheld


def test_an_integrity_code_on_a_soft_verdict_still_removes_the_row():
    job, plan = _tka()
    verdicts = _with_verdict(job["verdicts"], ROW, reason_codes=["SOURCE_ID_NOT_RETRIEVED"])
    run, _ = _replay(plan, verdicts, job["statements"], job["facts"], doctor_proposals=False)
    assert ROW in run.content_withheld


def test_an_unsupported_field_value_is_withheld_and_the_row_stays():
    job, plan = _tka()
    verdicts = _with_verdict(job["verdicts"], ROW + ".dose", verdict="UNSUPPORTED", source_ids=[])
    run, _ = _replay(plan, verdicts, job["statements"], job["facts"], doctor_proposals=False)
    assert ROW + ".dose" in run.content_withheld
    assert ROW not in run.content_withheld


def test_a_row_no_current_medication_fact_documents_is_not_protected():
    """The protection is the record's, not the author's: a row whose only cited fact is not a
    current medication keeps the verifier's refusal (no drug name is read)."""
    job, plan = _tka()
    facts = [dict(f, temporality="past") if f["fact_id"] == "fact-28" else f for f in job["facts"]]
    run, _ = _replay(plan, job["verdicts"], job["statements"], facts, doctor_proposals=False)
    assert ROW in run.content_withheld
