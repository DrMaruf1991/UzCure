"""A refusal of one item never costs the verified item beside it.

Was: a bounded recheck re-verifies what the repair CHANGED, not what it didn't.
Measured on staging (failure traces, 2026-09-15..27): after a repair of one
path, the recheck's scope was the repaired path plus its whole neighbourhood,
and every path the second verifier did not call SUPPORTED - including exercises
the FIRST verifier had supported - was withheld: 15 exercise withholdings were
`recheck:UNSUPPORTED`, and whole phases emptied into `claim_unverified`
failures (jobs c7d28ce8, 269b28fb, 25db87b7, a3a050ba).

Under the three-call contract (owner, 2026-10-09) there is no repair and no
recheck: one VERIFY judges every item once. What stays pinned: the refusal of
one exercise governs that exercise only. Its verified neighbour is delivered
untouched; a refuted exercise (CONTRADICTED, a mismatch, not applicable) is
withheld, never drafted; a registry exercise VERIFY could not support (or did
not answer) is the doctor's draft (staging 00bdaa68, f877d26c).
"""

from __future__ import annotations

import copy

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

VERIFIED = "phases.0.exercises.0"
REFUSED = "phases.0.exercises.1"
THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


def _hooks(verdict_for_refused: str | None):
    """Two copies of one registry exercise; VERIFY answers REFUSED with this verdict
    (None: it leaves REFUSED unanswered) and supports everything else."""
    verifier_requests: list = []

    def author(req, value):
        result = candidate_hooks.author(req, value)
        exercises = result["plan"]["phases"][0]["exercises"]
        exercises.append(copy.deepcopy(exercises[0]))
        return result

    def verify(req, value):
        verifier_requests.append(req)
        result = candidate_hooks.verify(req, value)
        rows = []
        for row in result["verdicts"]:
            if row["claim_path"] == REFUSED:
                if verdict_for_refused is None:
                    continue
                row.update(verdict=verdict_for_refused, reason_codes=["single_opinion"])
            rows.append(row)
        result["verdicts"] = rows
        return result

    hooks = {
        **candidate_hooks.HOOKS,
        "author_grounded_rehabilitation_plan": author,
        "verify_complete_artifact": verify,
    }
    return hooks, verifier_requests


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("verdict", ["CONTRADICTED", "REGISTRY_MISMATCH", "NOT_APPLICABLE"])
def test_a_refuted_exercise_is_withheld_and_its_verified_neighbour_kept(verdict):
    hooks, verifier_requests = _hooks(verdict)
    outcome, provider = run(hooks)
    assert [c.stage for c in provider.calls] == THREE and len(verifier_requests) == 1
    assert outcome.disposition == "PROCEED"
    assert REFUSED in set(outcome.withheld_paths)
    assert REFUSED not in outcome.artifact["exercise_drafts"], "a refuted exercise is never a draft"
    assert VERIFIED not in set(outcome.withheld_paths), "verified, unchanged content must not be deleted"
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 1


@pytest.mark.parametrize("verdict", ["UNSUPPORTED", "INSUFFICIENT_INFORMATION", None])
def test_an_unsupported_registry_exercise_is_the_doctors_draft_beside_its_verified_neighbour(verdict):
    hooks, _ = _hooks(verdict)
    outcome, _ = run(hooks)
    assert outcome.disposition == "PROCEED"
    assert REFUSED in outcome.artifact["exercise_drafts"]
    assert REFUSED not in set(outcome.withheld_paths)
    assert VERIFIED not in set(outcome.withheld_paths)
    assert VERIFIED not in outcome.artifact["exercise_drafts"]
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 2
    assert outcome.repaired_paths == []
