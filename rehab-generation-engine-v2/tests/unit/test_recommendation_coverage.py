from dataclasses import replace
import asyncio
import pytest
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _pipeline, CASE
from tests.never_fail_support import no_authored_content


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_every_recommendation_has_source_bound_coverage_without_an_extra_call(
    language, monkeypatch
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 3)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query.update(status="REQUIRED", need_state="CLINICAL_EVIDENCE_GAP")
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            row.update(requirement_state="SUPPORTED")
        return value

    p = _pipeline(
        SchemaDrivenProvider(
            hooks={
                **candidate_hooks.HOOKS,
                "assess_patient_context": assess,
                "verify_complete_artifact": verify,
            }
        )
    )
    p._execution = replace(
        p._execution, minimum_evidence=True, explicit_need_states=True
    )
    out = asyncio.run(
        p.run(case_text=CASE, target_language=language, source_ids=["src-1", "src-2"])
    )
    assert out.disposition == "PROCEED", out.findings
    graph = out.artifact["recommendation_coverage"]
    assert graph["contract"] == "recommendation-coverage/2"
    assert graph["language"] == language
    assert graph["recommendations"]
    assert {r["claim_path"] for r in graph["recommendations"]} == {
        r["claim_path"] for r in out.artifact["statements"] if r.get("server_leaf")
    }
    assert all(
        r["requirement_id"] and r["content_sha256"] and r["state"] == "SUPPORTED"
        for r in graph["recommendations"]
    ), [
        (r["claim_path"], r["technical_reason"], r["verdict"], r["unbound_source_ids"])
        for r in graph["recommendations"]
        if r["state"] != "SUPPORTED"
    ]
    assert all(r["sources"] for r in graph["recommendations"])
    assert len(out.calls) == 3


def test_coverage_does_not_infer_support_from_intake_or_registry_membership():
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {
        "claim_path": "goals.0",
        "text": "fixture recommendation",
        "server_leaf": True,
    }
    graph = build_coverage(
        claims=[claim],
        verdicts=[],
        candidates=[],
        evidence=[],
        assessment={"facts": []},
        withheld_paths=[],
        language="en",
    )
    row = graph["recommendations"][0]
    assert row["state"] == "TECHNICAL_FAILURE"
    assert row["sources"] == []


@pytest.mark.parametrize(
    "state",
    [
        "PATIENT_FACT_MISSING",
        "INTERNAL_ASSET_GAP",
        "CLINICAL_EVIDENCE_GAP",
        "CONFLICTING_SUPPORT",
        "TECHNICAL_FAILURE",
    ],
)
def test_refusal_keeps_its_explicit_state_and_does_not_become_supported(state):
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {
        "claim_path": "goals.1",
        "text": "fixture recommendation",
        "server_leaf": True,
    }
    verdict = {
        "claim_path": "goals.1",
        "verdict": "UNSUPPORTED",
        "requirement_state": state,
        "source_ids": [],
    }
    graph = build_coverage(
        claims=[claim],
        verdicts=[verdict],
        candidates=[],
        evidence=[],
        assessment={},
        withheld_paths=["goals.1"],
        language="ru",
    )
    row = graph["recommendations"][0]
    assert row["state"] == state
    assert row["withheld"] and row["delivered_path"] is None


@pytest.mark.parametrize("source_ids", [[], ["invented"]])
def test_supported_label_without_bound_sources_is_technical(source_ids):
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {"claim_path": "goals.0", "text": "fixture", "server_leaf": True}
    verdict = {
        "claim_path": "goals.0",
        "verdict": "SUPPORTED",
        "requirement_state": "SUPPORTED",
        "source_ids": source_ids,
    }
    graph = build_coverage(
        claims=[claim],
        verdicts=[verdict],
        candidates=[],
        evidence=[],
        assessment={},
        withheld_paths=[],
        language="en",
    )
    assert graph["recommendations"][0]["state"] == "TECHNICAL_FAILURE"


def test_asset_gap_does_not_reclassify_clinical_support():
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {
        "claim_path": "phases.0.exercises.1",
        "text": "fixture",
        "server_leaf": True,
    }
    verdict = {
        "claim_path": claim["claim_path"],
        "verdict": "SUPPORTED",
        "requirement_state": "SUPPORTED",
        "source_ids": ["fact-1"],
    }
    graph = build_coverage(
        claims=[claim],
        verdicts=[verdict],
        candidates=[],
        evidence=[],
        assessment={"facts": [{"fact_id": "fact-1", "source_id": "case"}]},
        withheld_paths=[],
        language="uz",
        delivered_paths={claim["claim_path"]: "phases.0.exercises.0"},
        media_bindings=[
            {
                "claim_path": "phases.0.exercises.0",
                "registry_id": "exercise-1",
                "registry_version": 4,
                "media_state": "DOCTOR_MAY_ADD",
                "video": None,
            }
        ],
    )
    assert graph["recommendations"][0]["state"] == "SUPPORTED"
    assert graph["recommendations"][0]["delivered_path"] == "phases.0.exercises.0"
    assert graph["asset_dependencies"][0]["state"] == "INTERNAL_ASSET_GAP"
    assert graph["asset_dependencies"][0]["video"] is None


def test_coverage_verdict_contradiction_is_rejected():
    from app.features.plan_generation.application.recommendation_coverage import (
        validate_states,
    )

    assert validate_states(
        [{"verdict": "SUPPORTED", "requirement_state": "CLINICAL_EVIDENCE_GAP"}]
    )
    assert validate_states(
        [{"verdict": "UNSUPPORTED", "requirement_state": "SUPPORTED"}]
    )
    assert validate_states([{"verdict": "SUPPORTED"}])
    assert (
        validate_states([{"verdict": "SUPPORTED", "requirement_state": "SUPPORTED"}])
        is None
    )


@pytest.mark.parametrize(
    "mutation",
    ["missing_state", "contradictory_state", "missing_sources"],
)
def test_invalid_independent_coverage_cannot_release_plan_or_buy_fourth_call(
    mutation, monkeypatch
):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 3)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for q in value["evidence_queries"]:
            q.update(status="REQUIRED", need_state="CLINICAL_EVIDENCE_GAP")
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if mutation == "missing_state":
                row.pop("requirement_state", None)
            elif mutation == "contradictory_state":
                row["requirement_state"] = "CLINICAL_EVIDENCE_GAP"
            elif mutation == "unlinked_need":
                row["associated_need_ids"] = []
            else:
                row["source_ids"] = []
        return value

    p = _pipeline(
        SchemaDrivenProvider(
            hooks={
                **candidate_hooks.HOOKS,
                "assess_patient_context": assess,
                "verify_complete_artifact": verify,
            }
        )
    )
    p._execution = replace(
        p._execution, minimum_evidence=True, explicit_need_states=True
    )
    out = asyncio.run(
        p.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )
    assert out.disposition == "TECHNICAL_FAILURE"
    assert no_authored_content(out.artifact)
    assert len(out.calls) == 3


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_a_required_need_no_claim_covers_is_a_doctor_decision_not_a_discarded_plan(
    language, monkeypatch
):
    """EV-5: the verifier linked no claim to the required need. The verified
    plan is delivered for review, the need is named, and approval requires a
    recorded Doctor decision on it. Before the fix this discarded the plan."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 3)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for q in value["evidence_queries"]:
            q.update(status="REQUIRED", need_state="CLINICAL_EVIDENCE_GAP")
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            row["associated_need_ids"] = []
        return value

    p = _pipeline(SchemaDrivenProvider(hooks={
        **candidate_hooks.HOOKS,
        "assess_patient_context": assess,
        "verify_complete_artifact": verify,
    }))
    p._execution = replace(p._execution, minimum_evidence=True, explicit_need_states=True)
    out = asyncio.run(p.run(case_text=CASE, target_language=language, source_ids=["src-1", "src-2"]))
    assert out.disposition == "PROCEED", [f for f in out.findings if f.get("outcome") == "STOP"]
    assert len(out.calls) == 3
    finding = next(f for f in out.findings if f["kind"] == "unresolved_intake_coverage")
    assert finding["outcome"] == "DOCTOR_ATTENTION"
    assert set(finding["subjects"]) == set(finding["paths"])
    assert all(s["text"] and s["source"] == "evidence" for s in finding["subjects"].values())
    needs = out.artifact["recommendation_coverage"]["intake_requirements"]
    # Call 1's questions; the exercise need's conditional question (gap:<need>) is also projected as
    # doctor_decision_required while the coverage finding names Call 1's paths only - recorded as an
    # open observation for the clinical audit (candidate 34), not asserted away here.
    assert {n["query_id"] for n in needs if n["doctor_decision_required"] and not str(n["query_id"]).startswith("gap:")} == set(finding["paths"])
    assert out.artifact["requires_verification_findings_review"] is True


def test_coverage_preserves_registry_revision_and_rejects_conflicting_verdicts():
    from types import SimpleNamespace
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {
        "claim_path": "phases.0.exercises.0",
        "text": "fixture",
        "server_leaf": True,
    }
    row = SimpleNamespace(
        exercise_id="exercise-1",
        registry_version=9,
        registry_content_sha256="fixture-content-digest",
    )
    verdict = {
        "claim_path": claim["claim_path"],
        "verdict": "SUPPORTED",
        "requirement_state": "SUPPORTED",
        "source_ids": ["exercise-1"],
    }
    kwargs = dict(
        claims=[claim],
        candidates=[row],
        evidence=[],
        assessment={},
        withheld_paths=[],
        language="en",
    )
    first = build_coverage(verdicts=[verdict], **kwargs)["recommendations"][0]
    assert first["sources"] == [
        {
            "kind": "registry_exercise",
            "id": "exercise-1",
            "version": 9,
            "content_sha256": "fixture-content-digest",
        }
    ]
    assert (
        build_coverage(verdicts=[verdict, dict(verdict)], **kwargs)["recommendations"][
            0
        ]
        == first
    )
    refused = dict(
        verdict, verdict="UNSUPPORTED", requirement_state="CONFLICTING_SUPPORT"
    )
    assert (
        build_coverage(verdicts=[verdict, refused], **kwargs)["recommendations"][0][
            "state"
        ]
        == "TECHNICAL_FAILURE"
    )


@pytest.mark.parametrize(
    "state", ["PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP", "CONFLICTING_SUPPORT"]
)
def test_supported_plan_claim_cannot_erase_missing_intake_fact_or_asset(state):
    from app.features.plan_generation.application.recommendation_coverage import (
        build_coverage,
    )

    claim = {"claim_path": "goals.0", "text": "fixture", "server_leaf": True}
    verdict = {
        "claim_path": "goals.0",
        "verdict": "SUPPORTED",
        "requirement_state": "SUPPORTED",
        "source_ids": ["fact-1"],
        "associated_need_ids": ["q1"],
    }
    graph = build_coverage(
        claims=[claim],
        verdicts=[verdict],
        candidates=[],
        evidence=[],
        assessment={"facts": [{"fact_id": "fact-1", "source_id": "case"}]},
        withheld_paths=[],
        language="en",
        intake_needs=[{"query_id": "q1", "declared_state": state, "required": True}],
    )
    assert graph["intake_requirements"][0]["state"] == state
    assert graph["intake_requirements"][0]["recommendation_ids"]


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("gap", [
    "PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP", "CLINICAL_EVIDENCE_GAP",
    "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE",
])
def test_mixed_requirement_preserves_verifiers_gap_instead_of_inventing_failure(language, gap):
    from app.features.plan_generation.application.recommendation_coverage import build_coverage

    paths = ["goals.0", "plan_metadata.total_duration_weeks"]
    graph = build_coverage(
        claims=[{"claim_path": p, "text": p, "server_leaf": True} for p in paths],
        verdicts=[
            {"claim_path": paths[0], "verdict": "SUPPORTED", "requirement_state": "SUPPORTED",
             "source_ids": ["fact-1"], "associated_need_ids": ["q1"]},
            {"claim_path": paths[1], "verdict": "UNSUPPORTED", "requirement_state": gap,
             "source_ids": [], "associated_need_ids": ["q1"]},
        ],
        candidates=[], evidence=[], assessment={"facts": [{"fact_id": "fact-1", "source_id": "case"}]},
        withheld_paths=[], language=language,
        intake_needs=[{"query_id": "q1", "declared_state": "SUPPORTED", "required": True}],
    )
    need = graph["intake_requirements"][0]
    assert need["state"] == gap
    assert need["unresolved_states"] == [gap]
    assert not need["independently_supported"]
    assert not need["linked_claims_supported"]


@pytest.mark.parametrize("blocking", ["CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE"])
def test_patient_fact_gap_cannot_hide_an_independent_blocking_gap(blocking):
    from app.features.plan_generation.application.recommendation_coverage import build_coverage

    states = ["PATIENT_FACT_MISSING", blocking]
    graph = build_coverage(
        claims=[{"claim_path": f"goals.{i}", "text": state, "server_leaf": True} for i, state in enumerate(states)],
        verdicts=[{"claim_path": f"goals.{i}", "verdict": "UNSUPPORTED", "requirement_state": state,
                   "source_ids": [], "associated_need_ids": ["q1"]} for i, state in enumerate(states)],
        candidates=[], evidence=[], assessment={}, withheld_paths=[], language="en",
        intake_needs=[{"query_id": "q1", "declared_state": "SUPPORTED", "required": True}],
    )
    need = graph["intake_requirements"][0]
    assert need["state"] == blocking
    assert set(need["unresolved_states"]) == set(states)
    assert not need["independently_supported"]


@pytest.mark.parametrize("state", ["PATIENT_FACT_MISSING", "INTERNAL_ASSET_GAP", "CLINICAL_EVIDENCE_GAP", "CONFLICTING_SUPPORT", "TECHNICAL_FAILURE"])
def test_faithful_disclosure_does_not_resolve_the_gap_it_describes(state):
    from app.features.plan_generation.application.recommendation_coverage import validate_states
    claim = {"claim_path": "statements.disclosure_absence_a",
             "disclosure_source": {"disclosure_id": "absence_a", "source_kind": "assessment_safety_review"},
             "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "source_localization"}}
    row = {"claim_path": claim["claim_path"], "verdict": "SUPPORTED", "requirement_state": state,
           "source_ids": ["absence_a"]}
    assert validate_states([row], claims=[claim]) is None
    # The same verdict cannot claim that an actual clinical leaf is supported.
    assert validate_states([row], claims=[dict(claim, server_leaf=True)])
    assert validate_states([row])
    assert validate_states([dict(row, source_ids=[])], claims=[claim])
    assert validate_states([dict(row, source_ids=["wrong"])], claims=[claim])
    assert validate_states([row], claims=[dict(claim, provenance={})])
