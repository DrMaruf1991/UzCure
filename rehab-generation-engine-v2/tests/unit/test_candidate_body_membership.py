"""Plan-body source IDs require the same membership as side statements."""
import asyncio

import pytest

from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import run
from tests.unit.test_candidate_three_stage_pipeline import _pipeline
from tests.never_fail_support import no_authored_content


@pytest.mark.parametrize("target", ["exercise_pmid", "registry_id"])
def test_embedded_invented_citation_cannot_be_delivered_despite_supported_verdicts(target):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        plan = value["plan"]
        if target == "exercise_pmid":
            plan["phases"][0]["exercises"][0]["evidence_pmids"] = ["99999999"]
        else:
            plan["phases"][0]["exercises"][0]["exercise_id"] = "ex-fake"
        return value
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    if target == "registry_id":
        # Owner decision V2-N1 (ledger/decisions.md): an unoffered exercise id
        # is withheld with a doctor finding, never delivered, and the job is
        # not stopped.
        assert "phases.0.exercises.0" in outcome.withheld_paths
        assert outcome.artifact is not None
        delivered = [e for p in outcome.artifact["plan"]["phases"] for e in p["exercises"]]
        assert all(e.get("exercise_id") != "ex-fake" for e in delivered)
        return
    # Inventing a source is a system defect, not an acute patient condition.
    assert outcome.disposition == "TECHNICAL_FAILURE" and no_authored_content(outcome.artifact)
    assert outcome.failure == "unknown_id_referenced"
    assert outcome.withheld_paths


@pytest.mark.parametrize("operation", ["pool", "vocabulary"])
def test_registry_transport_failure_is_not_reported_as_an_empty_catalogue(operation):
    class Unavailable(BenchExerciseRepo):
        async def pool_for(self, **kwargs):
            if operation == "pool":
                raise ConnectionError("Fixture registry unavailable")
            return await super().pool_for(**kwargs)
        async def registry_by_need(self, **kwargs):  # the per-need read every current assessment takes
            if operation == "pool":
                raise ConnectionError("Fixture registry unavailable")
            return await super().registry_by_need(**kwargs)
        async def vocabulary(self):
            if operation == "vocabulary":
                raise ConnectionError("Fixture registry unavailable")
            return await super().vocabulary()
    provider = SchemaDrivenProvider(hooks=candidate_hooks.HOOKS)
    pipe = _pipeline(provider)
    pipe._exercises = Unavailable()
    outcome = asyncio.run(pipe.run(case_text="Adult after knee surgery.", target_language="en", source_ids=["case_history"]))
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert no_authored_content(outcome.artifact)
    assert outcome.failure == "registry_source_unreachable"
    assert all(call.tool_name != "author_grounded_rehabilitation_plan" for call in provider.calls)


def test_body_authored_exercise_is_counted_without_an_exercise_side_statement():
    def author(req, value):
        result = candidate_hooks.author(req, value)
        exercises = result["plan"]["phases"][0]["exercises"]
        extra = {key: item for key, item in exercises[0].items() if key != "exercise_id"}
        extra["name"] = "movement 1"
        exercises.append(extra)
        result["statements"] = [row for row in result["statements"] if "exercises" not in row["claim_path"]]
        return result
    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED"
    assert outcome.model_authored_exercises == ["movement 1"]
