"""Case5 verifier299 already made its sole second-phase exercise unrepairable.

Since 2026-09-29 the timeline row of this grid reads differently: the one
programme-length claim (`plan_metadata.total_duration_weeks`) is never pruned
and never fatal. Refused in any class, it is delivered with its authored value
and the server-derived day counts, marked AWAITING_DOCTOR in the signed
artifact record, and approval waits for the doctor's confirmation. Staging jobs
2f1369c6, d406fb99 and ca0ed57c were stopped before the bounded repair on
exactly such a verdict; thirteen jobs in all failed "states no length".
Exercises and goals are unchanged.
"""

import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.mark.parametrize(
    "verdict, provider_repairable",
    [
        ("INSUFFICIENT_INFORMATION", True),
        ("CONTRADICTED", False),
        ("POLICY_VIOLATION", False),
    ],
)
@pytest.mark.parametrize(
    "withheld, impossible",
    [
        ({"phases.0.exercises.0"}, True),
        ({"phases.0.goal"}, True),
        ({"plan_metadata.total_duration_weeks"}, False),
        ({"safety_alerts"}, False),
    ],
)
def test_existing_irreversible_verdicts_prevent_only_impossible_repairs(
    verdict, provider_repairable, withheld, impossible, monkeypatch
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    verification_calls = []
    replacement = "phases.0.phase_name"

    def verify(req, value):
        verification_calls.append(req)
        result = candidate_hooks.verify(req, value)
        if len(verification_calls) == 1:
            for row in result["verdicts"]:
                if row["claim_path"] in withheld:
                    row.update(
                        verdict=verdict,
                        repairable=provider_repairable,
                        reason_codes=["CLINICAL_PHASE_APPLICABILITY_UNKNOWN"],
                        repair_instruction="Use only supplied applicable support.",
                    )
                if row["claim_path"] == replacement:
                    row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["NAME"])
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
                "preserved_reason_codes": ["NAME"],
            }
        ]
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": repair,
        }
    )
    assert len(outcome.logical_stages) == 3
    repair_gate = next(g for g in outcome.gates if g["gate"] == "repair")
    if withheld == {"phases.0.exercises.0"} and verdict == "INSUFFICIENT_INFORMATION":
        # A registry exercise the verifier could not support (not refuted) is
        # a doctor draft, not an irreversible loss: the repair of the phase
        # name is bought and the plan is delivered (job f877d26c).
        assert len(provider.calls) == 5
        assert outcome.disposition == "PROCEED", outcome.findings
        assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
        assert replacement in outcome.repaired_paths
        return
    if withheld == {"plan_metadata.total_duration_weeks"}:
        # THE TIMELINE IS NEVER FATAL. The one programme-length claim, refused
        # in any class, is delivered with its authored value and the derived
        # day counts, marked AWAITING_DOCTOR, and approval waits for the
        # doctor; the repair of the phase name beside it is still bought.
        assert len(provider.calls) == 5
        assert outcome.repair_used and outcome.disposition == "PROCEED"
        assert replacement in outcome.repaired_paths
        assert "plan_metadata.total_duration_weeks" not in outcome.withheld_paths
        assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
        assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
        return
    assert withheld <= set(repair_gate["unrepairable"])
    if impossible:
        assert len(provider.calls) == 3, (
            "no paid repair can restore paths its existing contract excludes"
        )
        assert len(verification_calls) == 1
        assert outcome.failure == "claim_unverified"
        assert outcome.disposition == "TECHNICAL_FAILURE"
        assert outcome.artifact is None and not outcome.repair_used
    else:
        assert len(provider.calls) == 5
        assert len(verification_calls) == 2
        assert outcome.repair_used and outcome.disposition == "PROCEED"
        assert replacement in outcome.repaired_paths
