"""The registry fallback and physical-call invariants must hold together."""
import copy
import pytest
from tests.unit import test_orchestrator_registry_first_end_to_end as fixture
from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: F401


@pytest.mark.parametrize("citation", ["retrieved", "missing", "not_retrieved", "refinement_blocked", "verifier_rejects"])
def test_an_unmet_registry_need_receives_external_evidence_within_three_calls(monkeypatch, citation):
    original = fixture._hooks

    def hooks(**flags):
        result, state = original(**flags)
        assess_original = result["assess_patient_context"]
        author_original = result["author_grounded_rehabilitation_plan"]
        verify_original = result["verify_complete_artifact"]

        def assess(request, value):
            value = assess_original(request, value)
            value["evidence_queries"] = [q for q in value["evidence_queries"] if q["query_id"] != "gap:n-water"]
            query = copy.deepcopy(value["evidence_queries"][0])
            query.update(query_id="gap:n-water", intervention="aquatic exercise",
                         search_intervention="aquatic exercise", status="REQUIRED")
            value["evidence_queries"].append(query)
            return value

        def author(request, value):
            assert fixture.GAP_PMID in request.user_message, "Fallback evidence must precede Author"
            value = author_original(request, value)
            value["plan"]["phases"][0]["exercises"] = [e for e in value["plan"]["phases"][0]["exercises"]
                if e.get("need_id") != "n-water" or e.get("exercise_id")]
            exercise = copy.deepcopy(state["template"])
            citations = {"retrieved": [fixture.GAP_PMID], "missing": [], "not_retrieved": ["99999999"],
                         "refinement_blocked": [fixture.GAP_PMID], "verifier_rejects": [fixture.GAP_PMID]}
            exercise.update(exercise_id=None, need_id="n-water", name="Water walking",
                            evidence_pmids=citations[citation], registry_gap_reason="No offered aquatic task")
            value["plan"]["phases"][0]["exercises"].append(exercise)
            return value

        result["assess_patient_context"] = assess
        result["author_grounded_rehabilitation_plan"] = author
        if citation == "verifier_rejects":
            def verify(request, value):
                value = verify_original(request, value)
                for row in value["verdicts"]:
                    if row["claim_path"].startswith("phases.0.exercises.1"):
                        row.update(verdict="NOT_APPLICABLE", repairable=False,
                                   reason_codes=["PATIENT_CONTRAINDICATION"])
                return value
            result["verify_complete_artifact"] = verify
        return result, state

    monkeypatch.setattr(fixture, "_hooks", hooks)
    if citation == "refinement_blocked":
        from app.features.plan_generation.application.pipeline import registry_refinement
        async def blocked(**kwargs):
            return [], [{"need_id": "n-water", "state": "UNAVAILABLE"}], {"n-water": "internal_refinement_unavailable"}
        monkeypatch.setattr(registry_refinement, "refine_registry_gaps", blocked)
    outcome, provider, repo, state, ledger = fixture._run("three-call-external-boundary", gap=True)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    if citation == "not_retrieved":
        assert len(ledger) == 2, "Invalid source identity must stop before buying Verify"
        assert outcome.artifact.get("draft"), outcome.artifact
        assert not (outcome.artifact.get("plan") or {}).get("phases")
        return
    assert len(ledger) == 3
    assert fixture._stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ]
    diagnostic = {
        "searches": fixture._PubMedTransport.searches,
        "need_decisions": outcome.registry_targeting.get("need_decisions"),
        "withheld": outcome.registry_targeting.get("gaps_withheld"),
    }
    assert ("knee arthroplasty", "(aquatic exercise)") in fixture._PubMedTransport.searches, diagnostic
    found = any(row.get("need_id") == "n-water" for phase in outcome.artifact["plan"]["phases"]
                for row in phase["exercises"])
    if citation == "retrieved":
        assert not any(row["need_id"] == "n-water" for row in diagnostic["withheld"] or []), diagnostic
        assert found
    elif citation == "verifier_rejects":
        assert not found, "Citation membership cannot override clinical rejection"
        assert any(path.startswith("phases.0.exercises.1") for path in outcome.withheld_paths)
    else:
        assert any(row["need_id"] == "n-water" for row in diagnostic["withheld"] or []), diagnostic
        assert not found, "Missing or invented evidence must never deliver an external exercise"
    planned = outcome.registry_targeting["conditional_evidence"]
    assert next(row for row in planned if row["need_id"] == "n-water") == {
        "need_id": "n-water", "adequacy": "unknown", "query_id": "gap:n-water", "planned": True,
        # E4/EXT: the record names whose question it is (assessment or server_derived).
        "source": "assessment",
    }
