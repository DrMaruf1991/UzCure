"""A verdict-only recheck cannot repair a body already missing mandatory content."""

import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.mark.parametrize(
    "refused, impossible",
    [
        ({"phases.0.goal"}, True),
        ({"phases.0.exercises.0"}, True),
        # The one timeline claim is never pruned: an unrepaired programme length
        # is delivered awaiting the doctor's confirmation (2026-09-29; staging
        # job e47f9efb lost a plan when the repair ABSTAINed on four durations).
        ({"plan_metadata.total_duration_weeks"}, False),
        ({"safety_alerts"}, False),  # existing doctor-completable absence
    ],
)
@pytest.mark.parametrize("action", ["ABSTAIN", "WITHHOLD", "OMIT"])
def test_required_content_refusal_stops_before_paid_recheck_but_valid_repair_is_checked(
    refused, impossible, action, monkeypatch
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    calls = []
    replacement = "phases.0.phase_name"

    def verify(req, value):
        calls.append(req)
        result = candidate_hooks.verify(req, value)
        if len(calls) == 1:
            for row in result["verdicts"]:
                if row["claim_path"] in refused | {replacement}:
                    row.update(
                        verdict="UNSUPPORTED",
                        repairable=True,
                        reason_codes=["NO_EVIDENCE_FOR_PHASE_TIMING"],
                    )
        return result

    def repair(req, value):
        result = candidate_hooks.repair(req, value)
        result["patches"] = [
            {
                "claim_path": replacement,
                "action": "REPLACE",
                "plan_value_json": json.dumps("Supported phase name"),
                "provenance": {
                    "channel": "DERIVED_STRUCTURE",
                    "derivation_rule_id": "server:plan-leaf",
                },
                "preserved_reason_codes": ["NO_EVIDENCE_FOR_PHASE_TIMING"],
            }
        ]
        if action != "OMIT":
            result["patches"].extend(
                {
                    "claim_path": path,
                    "action": action,
                    "preserved_reason_codes": ["NO_EVIDENCE_FOR_PHASE_TIMING"],
                }
                for path in sorted(refused)
            )
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": repair,
        }
    )
    assert len(outcome.logical_stages) == 3
    assert sum(c.tool_name == "repair_rejected_artifact_paths" for c in provider.calls) == 1
    if refused == {"phases.0.exercises.0"}:
        # UNSUPPORTED, and the repair could not fix it: the registry exercise
        # is delivered as a doctor draft with its advisory prose withheld, so
        # the recheck of the phase name is still bought (jobs 00bdaa68, f877d26c).
        assert len(calls) == 2 and len(provider.calls) == 5
        assert outcome.disposition == "PROCEED", outcome.findings
        assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
        assert "phases.0.exercises.0" not in outcome.withheld_paths
        assert replacement in outcome.repaired_paths
        return
    if refused == {"plan_metadata.total_duration_weeks"}:
        assert not (refused & set(outcome.withheld_paths)), "kept for the doctor to confirm"
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    else:
        assert refused <= set(outcome.withheld_paths)
    if impossible:
        assert outcome.failure == "claim_unverified"
        assert outcome.disposition == "TECHNICAL_FAILURE" and outcome.artifact is None
        assert len(calls) == 1, (
            "a verdict-only recheck cannot restore irreversibly withheld mandatory content"
        )
        assert len(provider.calls) == 4
        assert not outcome.repaired_paths
    else:
        assert len(calls) == 2, "a viable corrected artifact still needs independent verification"
        assert len(provider.calls) == 5
        assert outcome.disposition == "PROCEED"
        assert replacement in outcome.repaired_paths
