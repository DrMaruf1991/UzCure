"""C4: the verifier's findings reach the doctor inside the plan, one row per path."""
from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import (
    c4_findings,
    to_generation_outcome,
)
from app.features.plan_generation.domain.entities import GeneratedPlan


def test_each_withheld_path_is_one_row_with_a_stable_id_and_a_corpus_key():
    rows = c4_findings(
        [
            {"kind": "verifier_omitted_claim", "outcome": "PROCEED",
             "detail": "2 leaves withheld", "paths": ["phases.0.goal", "risks.0"]},
            {"kind": "declared_language_mismatch", "outcome": "PROCEED", "detail": "declared 'en'"},
        ]
    )
    assert [(r.code, r.claim_path, r.message_key) for r in rows] == [
        ("VERIFIER_OMITTED_CLAIM", "phases.0.goal", "finding.VERIFIER_OMITTED_CLAIM"),
        ("VERIFIER_OMITTED_CLAIM", "risks.0", "finding.VERIFIER_OMITTED_CLAIM"),
        ("DECLARED_LANGUAGE_MISMATCH", None, "finding.DECLARED_LANGUAGE_MISMATCH"),
    ]
    assert len({r.finding_id for r in rows}) == 3
    # Stable across runs, so a doctor's disposition keyed by finding_id survives a re-read.
    again = c4_findings([{"kind": "verifier_omitted_claim", "paths": ["phases.0.goal"]}])
    assert again[0].finding_id == rows[0].finding_id


def test_a_path_the_pipeline_reports_twice_is_one_row():
    # An unanswered claim that is also an uncovered leaf is named by both checks.
    rows = c4_findings(
        [
            {"kind": "verifier_omitted_claim", "detail": "1 claim(s) received no verdict", "paths": ["risks.0"]},
            {"kind": "verifier_omitted_claim", "detail": "1 plan leaf withheld", "paths": ["risks.0"]},
        ]
    )
    assert [(r.claim_path, r.detail) for r in rows] == [("risks.0", "1 claim(s) received no verdict")]


def test_distinct_pathless_findings_of_one_kind_are_distinct_rows():
    # A pathless finding is identified by what it says, so two policy findings
    # of one rule kind are two decisions for the doctor, not one.
    rows = c4_findings(
        [
            {"rule_kind": "FACT_INTERNALLY_INCONSISTENT_SOURCE", "subject": "weight", "detail": "src-1 disagrees"},
            {"rule_kind": "FACT_INTERNALLY_INCONSISTENT_SOURCE", "subject": "weight", "detail": "src-2 disagrees"},
        ]
    )
    assert [r.detail for r in rows] == ["src-1 disagrees", "src-2 disagrees"]
    assert len({r.finding_id for r in rows}) == 2


def test_a_finding_that_names_one_path_is_a_row_for_that_path():
    rows = c4_findings(
        [
            {"kind": "fact_source_quote_invalid", "path": "facts[0].source_quote", "code": "SOURCE_QUOTE_MISMATCH"},
            {"kind": "fact_source_quote_invalid", "path": "facts[2].source_quote", "code": "SOURCE_QUOTE_MISMATCH"},
        ]
    )
    assert [r.claim_path for r in rows] == ["facts[0].source_quote", "facts[2].source_quote"]
    assert len({r.finding_id for r in rows}) == 2


def test_a_detail_loses_the_internal_claim_path_list():
    # The row's claim_path names the path; the doctor never reads the list of
    # internal addresses the finding's detail repeats (job cedd73ec).
    rows = c4_findings(
        [
            {
                "kind": "verifier_omitted_claim",
                "detail": "2 plan leaf/leaves no verdict covers were withheld: ['phases.0.goal', 'risks.0']",
                "paths": ["phases.0.goal", "risks.0"],
            }
        ]
    )
    assert {r.detail for r in rows} == {"2 plan leaf/leaves no verdict covers were withheld"}


def test_a_required_value_withheld_for_its_script_reaches_the_doctor_as_a_c4_row(monkeypatch):
    """P1-T8's rule under C4: a required value still in the wrong script after
    the repair is delivered empty for the doctor to write, and its finding
    arrives in the job result's findings[], never as a hold."""
    from tests.bench import candidate_hooks
    from tests.unit.test_one_wrong_script_field_never_fails_a_plan import (
        _author_with,
        _repair_with,
        _run,
    )

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(goal="reduce pain"))
    outcome, _ = _run(
        {**hooks, "repair_rejected_artifact_paths": _repair_with("phases.0.goal", "reduce pain now")}
    )
    assert outcome.disposition == "PROCEED"
    result = to_generation_outcome(outcome, "ru").plan.to_api_dict()
    assert result["phases"][0]["goal"] == ""
    rows = [row for row in result["findings"] if row["code"] == "WRONG_OUTPUT_SCRIPT_WITHHELD"]
    assert [(row["claim_path"], row["message_key"]) for row in rows] == [
        ("phases.0.goal", "finding.WRONG_OUTPUT_SCRIPT_WITHHELD")
    ]


def test_the_delivered_plan_has_a_findings_field():
    assert "findings" in GeneratedPlan.model_fields
