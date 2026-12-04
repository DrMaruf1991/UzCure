"""A BLOCK verdict of the post-job watchdog refuses approval (directive 2026-10-16
§3.10): the gate reads the summary the audit wrote under `__meta.watchdog`, names
the reason WATCHDOG_BLOCK with the checks in details.codes, and nothing the doctor
does on the job clears it. A CLEAR verdict, or no verdict, blocks nothing.
"""

from __future__ import annotations

from copy import deepcopy

from app.features.plan_generation.application.approval_readiness import approval_blockers, readiness
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal
from tests.features.plan_generation.api import review_route_harness as harness


def _blockers(result):
    return approval_blockers(status="succeeded", result=result, episode_status="open", current_revision=0, expected_edit_count=0)


def _with_watchdog(release, checks=()):
    body = deepcopy(harness.plan())
    body["__meta"]["watchdog"] = {"contract_version": "watchdog/1.0.0", "audited_at": "2026-10-16T18:00:00+00:00",
                                  "release": release, "blocking": len(checks), "attention": 0, "checks": list(checks),
                                  "issue_keys": [f"{c}:injected" for c in checks]}
    return body


def test_a_block_verdict_is_a_named_refusal_with_its_checks():
    blockers = _blockers(_with_watchdog("BLOCK", ["W-01", "W-06"]))
    found = [b for b in blockers if b.reason == ApprovalRefusal.WATCHDOG_BLOCK.value]
    assert found, [b.reason for b in blockers]
    assert found[0].details == {"codes": ["W-01", "W-06"]}
    assert found[0].resolution == "job_state", "nothing the doctor does on this job clears a watchdog block"


def test_a_clear_verdict_or_no_verdict_blocks_nothing():
    for body in (_with_watchdog("CLEAR"), harness.plan()):
        assert not [b for b in _blockers(body) if b.reason == ApprovalRefusal.WATCHDOG_BLOCK.value]


def test_the_readiness_contract_states_the_block_to_the_screen():
    review = readiness(status="succeeded", result=_with_watchdog("BLOCK", ["W-12"]), episode_status="open", edit_count=0)
    assert review["approvable"] is False
    public = [b for b in review["blockers"] if b["reason"] == "WATCHDOG_BLOCK"]
    assert public and public[0]["details"] == {"codes": ["W-12"]} and public[0]["resolution"] == "job_state"
