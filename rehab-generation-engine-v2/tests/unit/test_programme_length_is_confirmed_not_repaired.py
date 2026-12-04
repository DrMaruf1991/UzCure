"""A programme length the verifier refuses goes to the doctor; it is never bought a repair.

Two rules met here. The older one (staging jobs 2f1369c6, d406fb99, ca0ed57c,
2026-09-29) re-classed a refused duration as repairable because pruning the
length used to fail the job. The newer one made the timeline "never pruned,
confirmed": the authored length is always delivered and approval waits for the
doctor (TIMELINE_AWAITING_DOCTOR). Under the newer rule a duration repair cannot
change the delivered state, so it was pure cost, and its patch overwrote the
authored value while the finding said "the authored length is delivered".

Measured on deployed staging (engine 59eb4abf, 2026-10-01):
  job 2403fc0e: verify 75 SUPPORTED + 1 UNSUPPORTED (the length); a paid repair
  (13,233 input tokens, $0.072, 2.6 s) answered ABSTAIN; length delivered as
  AWAITING_DOCTOR anyway.
  Calls table since 2026-09-29: 9 repairs touched the timeline, 0 produced a
  verified timeline; job 5ed9e873 delivered a recheck-refused repaired length.

Offline bench only (SchemaDrivenProvider): no provider, PubMed or database call.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import TIMELINE_CLAIM_PATH
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

AUTHORED_WEEKS = 8  # the bench author's programme length


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _verify_refusing(paths, rounds):
    """First verification refuses `paths` with a repair instruction, as the live verifier did."""

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        if rounds["n"] == 1:
            for row in value["verdicts"]:
                if row["claim_path"] in paths:
                    row.update(
                        verdict="UNSUPPORTED",
                        repairable=True,
                        reason_codes=["DURATION_NOT_EVIDENCE_ENTAILED"]
                        if row["claim_path"] == TIMELINE_CLAIM_PATH
                        else ["NEEDS_REWORDING"],
                        repair_instruction="State it as a proposal for clinician confirmation.",
                    )
        return value

    return verify


def _repair_recording(seen):
    """Records the claim paths each repair was asked to fix (its `rejected` rows)."""

    def repair(req, value):
        payload = json.loads(getattr(req, "user_message", "") or "{}")
        seen.append([str(row.get("claim_path")) for row in payload.get("rejected") or []])
        value = candidate_hooks.repair(req, value)
        value["patches"] = [
            {"claim_path": TIMELINE_CLAIM_PATH, "action": "REPLACE", "plan_value_json": json.dumps(3), "preserved_reason_codes": []}
        ] + [p for p in value.get("patches") or [] if p.get("claim_path") != TIMELINE_CLAIM_PATH]
        return value

    return repair


def test_a_refused_length_alone_buys_no_repair_and_reaches_the_doctor():
    rounds, seen = {"n": 0}, []
    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "verify_complete_artifact": _verify_refusing({TIMELINE_CLAIM_PATH}, rounds),
            "repair_rejected_artifact_paths": _repair_recording(seen),
        }
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ], "a repair whose result cannot change the delivered timeline state was bought"
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    assert outcome.artifact["plan"]["plan_metadata"]["total_duration_weeks"] == AUTHORED_WEEKS


def test_a_refused_length_is_never_overwritten_when_a_claim_beside_it_is_refused():
    """Was: ... never overwritten by a repair of something else. No repair is
    bought under the three-call contract (owner, 2026-10-09): the rewordable
    statement is withheld, the gate's repairable class still keeps the length
    out, and the delivered length is the authored one, gated for the doctor."""
    rounds, seen = {"n": 0}, []
    statement = None

    def author(req, value):
        nonlocal statement
        value = candidate_hooks.author(req, value)
        statement = next(
            s["claim_path"] for s in value["statements"] if str(s.get("claim_path", "")).startswith("statements.")
        )
        return value

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": author,
            "verify_complete_artifact": lambda req, value: _verify_refusing({TIMELINE_CLAIM_PATH, statement}, rounds)(req, value),
            "repair_rejected_artifact_paths": _repair_recording(seen),
        }
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]
    assert seen == []
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    assert statement in gate["repairable"] and TIMELINE_CLAIM_PATH not in gate["repairable"], gate
    assert statement in outcome.withheld_paths
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    assert outcome.artifact["plan"]["plan_metadata"]["total_duration_weeks"] == AUTHORED_WEEKS, (
        "the delivered length must be the authored one the finding names"
    )
