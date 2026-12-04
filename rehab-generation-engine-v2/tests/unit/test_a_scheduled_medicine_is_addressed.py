"""MED-2: MEDICATION_NOT_ADDRESSED names exactly the current medicines the delivered plan leaves out.

STAGING EVIDENCE (job 100cedf4, ICU/ARDS, 2026-10-10; live probe staging-probes/MED-2): the plan
delivered all nine current medicines in medication_schedule and the verifier SUPPORTED every row
citing its fact (fact-24..fact-32), yet the doctor was told nine times "a current medicine recorded in
the case is neither in the plan's medication schedule nor declared omitted". The check read only the
AUTHOR's statement provenance, and the author wrote no statement for those rows. In the hip case
(092c21f0) one omission naming medication_schedule silenced the check for every medicine.

Replays the recorded verdicts through the REAL `_account_run`.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline, _RunState
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.policy.execution_contract import ExecutionContract

REPO = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((REPO / "tests/fixtures/staging_20261010_medication_safety.json").read_text(encoding="utf-8"))


def _account(job, *, plan=None, verdicts=None, content_withheld=()):
    plan = copy.deepcopy(plan or job["plan"])
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._execution = ExecutionContract(doctor_proposals=False)
    outcome = CandidateOutcome(disposition="PROCEED", artifact=None)
    run = _RunState(
        assessment={"facts": job["facts"]}, author_constraints_by_path={}, authored={"plan": plan},
        content_withheld=set(content_withheld), doctor_proposals={}, kept=list(job["statements"]),
        outcome=outcome, plan_body=copy.deepcopy(plan), started=0.0,
        statements=[s for s in job["statements"] if not s.get("server_leaf")],
        target_language="en", verdicts=list(verdicts if verdicts is not None else job["verdicts"]),
    )
    assert asyncio.run(pipe._account_run(run)) is None
    flagged = [p for f in outcome.findings if f["kind"] == "medication_not_addressed" for p in f["paths"]]
    return outcome, flagged


def test_the_recorded_rows_are_bound_by_the_verifier_not_by_author_statements():
    job = FIXTURE["100cedf4"]
    assert not [s for s in job["statements"] if not s.get("server_leaf") and s["claim_path"].startswith("medication")]
    cited = {sid for v in job["verdicts"] if v["verdict"] == "SUPPORTED" for sid in v.get("source_ids") or []}
    assert {f"fact-{n}" for n in range(24, 33)} <= cited


def test_scheduled_medicines_are_not_reported_unaddressed():
    outcome, flagged = _account(FIXTURE["100cedf4"])
    assert flagged == [], f"{len(flagged)} scheduled medicines reported 'not addressed': {flagged}"
    medicines = outcome.medication_review["medicines"]
    assert {m["fact_id"] for m in medicines} == {f"fact-{n}" for n in range(24, 33)}
    assert all(m["state"] == "scheduled" and m["schedule_paths"] for m in medicines)


def test_a_removed_row_leaves_its_medicine_unaddressed_and_named():
    job = FIXTURE["100cedf4"]
    row = next(v["claim_path"].rsplit(".", 1)[0] for v in job["verdicts"]
               if v["claim_path"].endswith(".medication") and "fact-25" in (v.get("source_ids") or []))
    outcome, flagged = _account(job, content_withheld={row})
    assert flagged == ["fact-25"]


def test_an_omission_addresses_only_the_facts_it_names():
    """An omission naming the schedule but no fact silenced the check for every medicine (hip)."""
    job = FIXTURE["100cedf4"]
    rows = sorted({v["claim_path"].split(".")[0] + "." + v["claim_path"].split(".")[1] for v in job["verdicts"]
                   if v["claim_path"].startswith("medication_schedule.")})
    plan = copy.deepcopy(job["plan"])
    plan["omitted_sections"] = [{"section": "medicines", "reason": "x", "section_keys": ["medication_schedule"],
                                 "fact_ids": ["fact-31"]}]
    _, flagged = _account(job, plan=plan, content_withheld=set(rows))
    assert "fact-31" not in flagged
    assert set(flagged) == {f"fact-{n}" for n in range(24, 33)} - {"fact-31"}
