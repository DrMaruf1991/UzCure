"""An exercise naming a registry id nobody offered is withheld; the plan is not.

LEDGER V2-N1 / W4-d, owner decision (ledger/decisions.md, 2026-10-04): "An
unoffered exercise id is withheld with a doctor finding; the job is not
stopped." `body_source_violations` treats a non-empty `exercise_id` outside the
offered snapshot as an invalid source id, and candidate_pipeline stopped the
whole run on it (UNKNOWN_ID_REFERENCED) after two paid calls — one stale or
invented id cost every other exercise, the safety sections and the timeline.

The exercise is still never delivered under an identity the registry did not
offer (RG-3: it is not relabelled as AI content either): it is withheld,
pruned from the delivered body, and named to the doctor. Every other invalid
source id keeps its existing stop.
"""

from __future__ import annotations

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import (
    _three_registry_exercises,
)
from tests.unit.test_candidate_final_plan_contract import run
from tests.never_fail_support import no_authored_content

UNOFFERED = "NOT-OFFERED-9999"


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _one_unoffered(req, value):
    value = _three_registry_exercises(req, value)
    value["plan"]["phases"][0]["exercises"][1]["exercise_id"] = UNOFFERED
    return value


def test_the_plan_is_delivered_without_the_unoffered_exercise():
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _one_unoffered})
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 2
    assert all(str(e.get("exercise_id") or "") != UNOFFERED for e in exercises)
    assert "phases.0.exercises.1" in outcome.withheld_paths
    findings = [f for f in outcome.findings if f.get("kind") == "unoffered_registry_exercise_withheld"]
    assert findings and findings[0]["paths"] == ["phases.0.exercises.1"]


def test_an_invented_evidence_id_still_stops_the_run():
    def invented_pmid(req, value):
        value = _three_registry_exercises(req, value)
        value["plan"]["phases"][0]["exercises"][0]["evidence_pmids"] = ["11111111"]
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": invented_pmid})
    assert no_authored_content(outcome.artifact)
    assert outcome.failure == "unknown_id_referenced"
