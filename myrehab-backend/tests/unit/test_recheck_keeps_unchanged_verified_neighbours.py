"""A bounded recheck re-verifies what the repair CHANGED, not what it didn't.

Measured on staging (failure traces, 2026-09-15..27): after a repair of one
path, the recheck's scope is the repaired path plus its whole neighbourhood
(`claim_neighbourhood`: `phases.0.exercises.3` -> `phases.0`). Every path in
that scope that the second verifier did not call SUPPORTED - including
exercises the FIRST verifier had supported and the repair never touched, and
paths the recheck simply did not answer - was withheld: 15 exercise
withholdings were `recheck:UNSUPPORTED`, and whole phases emptied into
`claim_unverified` failures (jobs c7d28ce8, 269b28fb, 25db87b7, a3a050ba).

`recheck_scope`'s own contract said unchanged claims that "came back with a
different answer" are discarded "in favour of the first verdict"; the code
applying the recheck did the opposite. Now: a repaired path must be
re-supported or it is withheld; an unchanged neighbour keeps its first verdict
unless the recheck says the repair CONTRADICTS it, in which case the new,
unverified repaired value is what gets withheld.
"""

from __future__ import annotations

import copy
import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

REPAIRED = "phases.0.exercises.0"
NEIGHBOUR = "phases.0.exercises.1"


def _hooks(second_verdict_for_neighbour: str | None):
    verifier_requests: list = []

    def author(req, value):
        result = candidate_hooks.author(req, value)
        exercises = result["plan"]["phases"][0]["exercises"]
        exercises.append(copy.deepcopy(exercises[0]))
        return result

    def verify(req, value):
        verifier_requests.append(req)
        result = candidate_hooks.verify(req, value)
        if len(verifier_requests) == 1:
            for row in result["verdicts"]:
                if row["claim_path"] == REPAIRED:
                    row.update(verdict="REGISTRY_MISMATCH", repairable=True, reason_codes=["fixture_mismatch"])
        else:
            rows = []
            for row in result["verdicts"]:
                if row["claim_path"] == NEIGHBOUR:
                    if second_verdict_for_neighbour is None:
                        continue  # the recheck did not answer the unchanged neighbour
                    row.update(verdict=second_verdict_for_neighbour, reason_codes=["second_opinion"])
                rows.append(row)
            result["verdicts"] = rows
        return result

    def repair(req, value):
        payload = json.loads(req.user_message)
        corrected = copy.deepcopy(payload["plan"]["phases"][0]["exercises"][0])
        corrected["rest_seconds"] = 60
        result = candidate_hooks.repair(req, value)
        result["patches"] = [
            {
                "claim_path": REPAIRED,
                "action": "REPLACE",
                "preserved_reason_codes": ["fixture_mismatch"],
                "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "case_history"},
                "plan_value_json": json.dumps(corrected),
            }
        ]
        return result

    hooks = {
        **candidate_hooks.HOOKS,
        "author_grounded_rehabilitation_plan": author,
        "verify_complete_artifact": verify,
        "repair_rejected_artifact_paths": repair,
    }
    return hooks, verifier_requests


@pytest.mark.parametrize("second", ["UNSUPPORTED", None])
def test_an_unchanged_verified_neighbour_survives_a_differing_or_missing_recheck(monkeypatch, second):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, verifier_requests = _hooks(second)
    outcome, _ = run(hooks)
    assert len(verifier_requests) == 2, "the repair is independently rechecked once"
    recheck_claims = {row["claim_path"] for row in json.loads(verifier_requests[1].user_message)["claims"]}
    assert NEIGHBOUR in recheck_claims, "the neighbour is still read for contradictions"
    assert REPAIRED in outcome.repaired_paths
    assert NEIGHBOUR not in set(outcome.withheld_paths), "verified, unchanged content must not be deleted"
    assert REPAIRED not in set(outcome.withheld_paths)
    assert outcome.artifact is not None
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 2
    gate = next(g for g in outcome.gates if g["gate"] == "recheck")
    assert NEIGHBOUR in gate.get("unchanged_first_verdict_kept", [])
    assert len(outcome.logical_stages) == 3


def test_a_repair_that_contradicts_a_verified_neighbour_is_the_part_withheld(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, _ = _hooks("CONTRADICTED")
    outcome, _ = run(hooks)
    # A repair that CONTRADICTS a verified neighbour is refuted, not merely
    # unsupported: it is withheld, never delivered as a doctor draft.
    assert REPAIRED in set(outcome.withheld_paths), "the new, unverified value introduced the conflict"
    assert REPAIRED not in (outcome.artifact or {}).get("exercise_drafts", {})
    assert NEIGHBOUR not in set(outcome.withheld_paths)
    assert REPAIRED not in outcome.repaired_paths
    gate = next(g for g in outcome.gates if g["gate"] == "recheck")
    assert REPAIRED in gate["withheld_after_repair"]


def test_a_repaired_path_the_recheck_refuses_is_still_withheld(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    verifier_requests: list = []
    hooks, verifier_requests = _hooks("SUPPORTED")
    base_verify = hooks["verify_complete_artifact"]

    def verify(req, value):
        result = base_verify(req, value)
        if len(verifier_requests) == 2:
            for row in result["verdicts"]:
                if row["claim_path"] == REPAIRED:
                    row.update(verdict="UNSUPPORTED", reason_codes=["still_unsupported"])
        return result

    hooks["verify_complete_artifact"] = verify
    outcome, _ = run(hooks)
    # CONTRACT CHANGED 2026-09-29 (staging jobs 00bdaa68, f877d26c): a
    # registry-bound exercise with a registry-supported dose that the verifier
    # could not support (UNSUPPORTED / INSUFFICIENT_INFORMATION / no verdict)
    # is delivered as a DRAFT with the author's advisory prose withheld, and
    # approval waits for the doctor's confirmation; it is no longer removed.
    # A refuted exercise (CONTRADICTED, mismatches, policy, not applicable),
    # an out-of-range dose, or a model-authored exercise is withheld as before.
    assert REPAIRED in outcome.artifact["exercise_drafts"]
    assert outcome.artifact["exercise_drafts"][REPAIRED]["reason"] == "recheck:UNSUPPORTED"
    assert REPAIRED not in set(outcome.withheld_paths)
    assert REPAIRED not in outcome.repaired_paths
    assert NEIGHBOUR not in set(outcome.withheld_paths)
