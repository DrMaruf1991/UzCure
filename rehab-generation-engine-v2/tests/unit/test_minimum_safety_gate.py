"""Minimum safety layer: only a genuine patient-safety risk named in the case blocks
approval, as ONE decision per concern; missing details are editable fields; engine
process states are never doctor tasks (owner rule 2026-10-07 / 2026-10-11).

Roots G-A, G-B, G-C (outputs/ROOT-LEDGER-2026-10-11.md, "Approval gating"). The
plan below is the staging hip job 092c21f0 reduced to its machine values (codes,
the engine's grades, claim paths, review records; no clinical text). On engine
61743d5 the doctor's read of it listed 21 blocking tasks: every finding was a
required decision because one plan-level flag (`requires_verification_findings_review`,
set by any evidence gap) said so (G-A), five engine process states were approval
blockers (G-B) and the one acute concern was decided five times (G-C). The
owner's expectation for this plan: exactly one blocking decision, the acute review.

Live staging probes: scratchpad/staging-probes/{G-A,G-B,G-C}/probe.js.
"""

from __future__ import annotations

import copy

import pytest

from app.features.plan_generation.application.approval_readiness import approval_blockers
from app.features.plan_generation.application.review_contract import build_review
from app.features.plan_generation.domain.findings import DispositionsIncomplete, reconcile_dispositions
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

try:  # absent on the engine this test was written against (61743d5): the behavioural tests still run
    from app.features.plan_generation.domain import review_gate as rg
except ImportError:  # pragma: no cover
    rg = None

# (code, the engine's grade, claim path) of every finding of staging hip 092c21f0, in order.
HIP_FINDINGS = [
    ("FACT_SOURCE_QUOTE_ALIGNED", "PROCEED", "facts[27].source_quote"),
    ("FACT_SOURCE_QUOTE_INVALID", "", "facts[30].source_quote"),
    ("ACUTE_SIGNAL_PRESENT", "HOLD", None),
    ("ACUTE_SIGNAL_PRESENT", "HOLD", None),
    ("MODEL_PROPOSED_DISPOSITION", "HOLD", None),
    ("REQUIRED_FACT_MISSING", "HOLD", None),
    ("CLINICAL_SAFETY_REVIEW", "PROCEED", None),
    ("SAFETY_DOMAIN_QUESTIONS_MERGED", "PROCEED", "safety:acute_red_flags"),
    ("DRUG_LABEL_NOT_READ", "PROCEED", "drug_label:0"),
    ("DRUG_LABEL_NOT_READ", "PROCEED", "drug_label:1"),
    *[("DRUG_LABEL_NOT_IN_EVIDENCE_PACK", "DOCTOR_ATTENTION", f"drug_label_coverage:safety:{d}")
      for d in ("adverse_events:0", "interactions:1", "interactions:4", "medication_precautions:1",
                "medication_precautions:2", "medication_precautions:4")],
    ("REGISTRY_GAP_EXERCISE_WITHHELD", "DOCTOR_ATTENTION", "need_decisions.chair_transfer"),
    ("REGISTRY_ASSET_REVIEW_REQUIRED", "DOCTOR_ATTENTION", "phases.0.exercises.0"),
    ("REGISTRY_ASSET_REVIEW_REQUIRED", "DOCTOR_ATTENTION", "phases.1.exercises.1"),
    ("REGISTRY_ASSET_REVIEW_REQUIRED", "DOCTOR_ATTENTION", "phases.2.exercises.0"),
    ("DOMAIN_POSSIBLY_MISSING", "PROCEED", None),
    ("UNVERIFIED_CLAIMS_WITHHELD", "PROCEED", "omitted_sections.0"),
    *[("TIMELINE_AWAITING_DOCTOR", "PROCEED", p) for p in (
        "plan_metadata.total_duration_weeks", "plan_metadata.total_duration_days",
        "phases.0.duration", "phases.0.duration_days", "phases.1.duration", "phases.1.duration_days",
        "phases.2.duration", "phases.2.duration_days")],
    *[("PROGRESSION_CRITERIA_UNSOURCED", "PROCEED", f"phases.{i}.progression_criteria") for i in range(3)],
    ("REGISTRY_SAFETY_METADATA_NOT_RECORDED", "PROCEED", "phases.0.exercises.0"),
    ("REGISTRY_SAFETY_METADATA_NOT_RECORDED", "PROCEED", "phases.2.exercises.0"),
    ("UNRESOLVED_INTAKE_COVERAGE", "DOCTOR_ATTENTION", "safety:adverse_events"),
]
TIMELINE_PATHS = [p for c, _, p in HIP_FINDINGS if c == "TIMELINE_AWAITING_DOCTOR"]
CASE_SAFETY_CODES = {"ACUTE_SIGNAL_PRESENT", "ACUTE_RISK_UNRESOLVED", "REQUIRED_FACT_MISSING",
                     "FACT_CONTRADICTION", "MODEL_PROPOSED_DISPOSITION", "CLINICAL_SAFETY_REVIEW"}
PROCESS_STATES = {"TIMELINE_UNCONFIRMED", "EXERCISE_DRAFT_UNCONFIRMED", "DISCLOSURE_UNCONFIRMED",
                  "SOURCE_PREPARATION_UNREVIEWED", "SELF_CHECK_UNREVIEWED"}


def _exercise(name: str) -> dict:
    return {"name": name, "sets": 2, "reps": 10, "days_per_week": 3}


def hip_result(*, review_state: str = "ACUTE_ACTIVATION_REVIEW", stored_gates: bool = False) -> dict:
    """The hip job's stored result shape. `stored_gates`: rows as the fixed emitter writes them."""
    findings = []
    for i, (code, outcome, path) in enumerate(HIP_FINDINGS):
        row = {"finding_id": f"f{i:02d}", "code": code, "outcome": outcome, "claim_path": path,
               "message_key": f"finding.{code}", "detail": "", "subject": "", "subject_source": ""}
        if stored_gates:
            row["gate"] = rg.classify_finding(code, outcome, path)
            row["concern"] = rg.concern_of(code)
        findings.append(row)
    # Its four-language presentations are ready: PRESENTATION_NOT_READY is
    # another root's gate (E2) and is never weakened here.
    return current_presentations({
        "plan_metadata": {"diagnosis_short": "Synthetic", "total_duration_weeks": 6},
        "phases": [
            {"phase_number": n + 1, "phase_name": f"Phase {n + 1}", "goal": "Goal",
             "exercises": [_exercise(f"Exercise {n}{k}") for k in range(2 if n else 1)]}
            for n in range(3)
        ],
        "safety_alerts": [],
        "findings": findings,
        "__meta": {
            "artifact": {
                "requires_verification_findings_review": True,
                "safety_review": {"state": review_state, "gate_disposition": "HOLD",
                                  "concerns": [{"rule_id": "rule_a"}, {"rule_id": "rule_b"}]},
                "timeline": {"state": "AWAITING_DOCTOR", "claim_path": TIMELINE_PATHS[0], "paths": TIMELINE_PATHS},
            },
            "safety": {"source_preparation_notices": [{"code": "SOURCE_PREPARATION_REDACTION"}]},
            "self_check": {"ok": False, "violations": [{"code": "language_inconsistent"}], "checked": ["language"]},
        },
    })


def _review(result: dict) -> dict:
    return build_review(status="succeeded", episode_status="open", edit_count=0, result=result, view=result)


def _blockers(result: dict, dispositions=()) -> list:
    return approval_blockers(status="succeeded", result=result, episode_status="open", current_revision=0,
                             expected_edit_count=0, finding_dispositions=dispositions)


# ── G-A: one gate class per finding; the plan-level flag decides nothing ─────────


def test_a_proceed_finding_needs_no_decision_whatever_the_plan_level_flag_says():
    result = {"findings": [{"finding_id": "f1", "code": "FACT_SOURCE_QUOTE_ALIGNED", "outcome": "PROCEED"}],
              "__meta": {"artifact": {"requires_verification_findings_review": True}}}
    assert reconcile_dispositions(result, []) == []


@pytest.mark.parametrize("stored_gates", [False, True], ids=["stored-before-gate", "emitted-with-gate"])
def test_the_hip_plan_blocks_only_on_the_acute_review(stored_gates):
    review = _review(hip_result(stored_gates=stored_gates))
    blocking = [item["id"] for item in review["decision_queue"] if item["blocks_approval"]]
    assert blocking == ["acute_review:safety_review"]
    assert review["counts"]["blocking"] == 1
    assert [b["reason"] for b in review["readiness"]["blockers"]] == ["ACUTE_REVIEW_UNDECIDED"]


def test_a_stored_row_and_an_emitted_row_project_identically():
    def strip(review):
        return [{k: v for k, v in item.items()} for item in review["decision_queue"]]
    assert strip(_review(hip_result())) == strip(_review(hip_result(stored_gates=True)))


def test_a_finding_graded_hold_or_block_still_needs_its_decision():
    for outcome in ("HOLD", "BLOCK"):
        result = {"findings": [{"finding_id": "f1", "code": "EVIDENCE_NOT_VERIFIED", "outcome": outcome}]}
        with pytest.raises(DispositionsIncomplete) as refused:
            reconcile_dispositions(result, [])
        assert refused.value.finding_ids == ["f1"]
        stopped = [{"finding_id": "f1", "disposition": "stopped"}]
        with pytest.raises(DispositionsIncomplete):
            reconcile_dispositions(result, stopped)


def test_an_acute_signal_needs_a_decision_whatever_its_grade():
    """C7-3 kept: an UNCERTAIN acute signal on a DOCTOR_ATTENTION plan is decided (staging 561aa188)."""
    result = {"findings": [{"finding_id": "f1", "code": "ACUTE_SIGNAL_PRESENT", "outcome": "DOCTOR_ATTENTION"}],
              "__meta": {"artifact": {"safety_review": {"state": "DOCTOR_ATTENTION"}}}}
    with pytest.raises(DispositionsIncomplete):
        reconcile_dispositions(result, [])


# ── G-B: engine process states are never approval blockers ───────────────────────


def test_engine_process_states_are_not_approval_blockers():
    reasons = {b.reason for b in _blockers(hip_result())}
    assert not reasons & PROCESS_STATES
    review = _review(hip_result())
    # UI-R9 (plan-review/1.2.0): a process state is a read-only note, never in the decision list.
    assert {"self_check", "timeline", "source_preparation"}.isdisjoint(i["kind"] for i in review["decision_queue"])
    kinds = {item["kind"]: item for item in review["notes"]}
    assert "self_check" not in kinds  # engine telemetry, not a doctor task
    assert kinds["timeline"]["gate"] == "editable_field" and kinds["timeline"]["blocks_approval"] is False
    assert sorted(kinds["timeline"]["finding_ids"]) == sorted(
        f["finding_id"] for f in hip_result()["findings"] if f["code"] == "TIMELINE_AWAITING_DOCTOR")
    assert kinds["source_preparation"]["gate"] == "record" and kinds["source_preparation"]["allowed_actions"] == []


# ── G-C: one concern, one decision ────────────────────────────────────────────


def test_the_acute_review_is_the_one_decision_on_the_case_safety_concern():
    result = hip_result()
    review = _review(result)
    acute = next(item for item in review["decision_queue"] if item["kind"] == "acute_review")
    gate_records = [f["finding_id"] for f in result["findings"] if f["code"] in CASE_SAFETY_CODES]
    assert sorted(acute["finding_ids"]) == sorted(gate_records)
    assert not [item for item in review["decision_queue"]
                if item["kind"] == "finding_group" and set(item["finding_ids"]) & set(gate_records)]


def test_without_an_acute_review_the_case_safety_concern_is_one_decision():
    result = hip_result(review_state="DOCTOR_ATTENTION")
    review = _review(result)
    blocking = [item for item in review["decision_queue"] if item["blocks_approval"]]
    assert [(item["kind"], item["gate"], item["details"]["concern"]) for item in blocking] == [
        ("finding_group", "safety_decision", "case_safety")]
    held = sorted(f["finding_id"] for f in result["findings"] if f["outcome"] == "HOLD")
    assert sorted(blocking[0]["finding_ids"]) == sorted(
        f["finding_id"] for f in result["findings"] if f["code"] in CASE_SAFETY_CODES)
    # The approval request decides that one item: every HOLD finding of it, once.
    decided = [{"finding_id": fid, "disposition": "acknowledged"} for fid in held]
    assert not [b for b in _blockers(result, decided) if b.reason == "FINDING_DISPOSITION_MISSING"]


# ── invariant guards: one gate, one predicate ────────────────────────────────


def test_every_emitted_finding_carries_its_gate_class_and_concern():
    from app.features.plan_generation.application.candidate_runner import c4_findings

    raised = [{"kind": code.lower(), "outcome": outcome, "detail": code, **({"paths": [path]} if path else {})}
              for code, outcome, path in HIP_FINDINGS]
    for row in c4_findings(raised, "en"):
        assert row.gate in rg.GATE_CLASSES and row.concern, row
        assert row.gate == rg.classify_finding(row.code, row.outcome, row.claim_path)


def test_a_stopping_grade_folded_under_an_earlier_check_still_needs_a_decision():
    from app.features.plan_generation.application.candidate_runner import c4_findings

    path = "phases.0.goal"
    rows = c4_findings([{"kind": "progression_criteria_unsourced", "outcome": "PROCEED", "paths": [path]},
                        {"kind": "evidence_not_verified", "outcome": "HOLD", "paths": [path]}], "en")
    assert [row.gate for row in rows] == ["safety_decision"]


def test_only_the_gate_predicate_decides_which_findings_block():
    """No gating module reads the plan-level flag or a private copy of the rule."""
    import inspect

    from app.features.plan_generation.application import approval_readiness, review_queue
    from app.features.plan_generation.domain import findings
    from app.features.plan_generation.infrastructure import plan_writer

    for module in (findings, approval_readiness, review_queue):
        source = inspect.getsource(module)
        assert '.get("requires_verification_findings_review")' not in source, module.__name__
        assert "DECISION_REQUIRED_CODES" not in source, module.__name__
    assert "_undecided_critical_findings" not in inspect.getsource(approval_readiness)
    writer = inspect.getsource(plan_writer.SqlPlanWriter._write_sync)
    assert 'requires_verification_findings_review") is True' not in writer
    assert "reconcile_dispositions(result_json" in writer


def test_only_a_safety_decision_or_an_integrity_gate_blocks():
    review = _review(hip_result(review_state="DOCTOR_ATTENTION"))
    assert all(item["gate"] == "safety_decision" or item["kind"] == "required_content"
               for item in review["decision_queue"] if item["blocks_approval"])
    assert sum(review["counts"]["by_gate"].values()) == review["counts"]["total"]


def test_editing_a_copy_never_changes_the_stored_gate():
    result = hip_result(stored_gates=True)
    before = copy.deepcopy(result)
    _review(result)
    assert result == before
