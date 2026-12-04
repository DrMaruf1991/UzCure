"""A delivered plan whose safety section is empty ALWAYS carries the doctor's finding.

Staging, 7 days to 2026-09-29 (read through the ORM): 147 delivered plans,
39 with an emptied safety section, only 3 of them carrying a
SAFETY_SECTION_AWAITING_DOCTOR finding; 36 carried the withhold notice and
no finding. The pipeline raised the finding every time - and c4_findings
folded it away: its "one item, one decision" rule keys a row by the path,
`unverified_claims_withheld` names the emptied section first, and the row that
told the doctor to WRITE the section was dropped as a duplicate.

Now: the doctor-action finding keeps its own identity; the runner checks the
delivered body at the last door and raises the finding for any empty
doctor-completable safety section whatever emptied it; the plan is
escalated; approval is refused until the doctor writes or confirms the
section. The server writes no clinical text. Since 2026-10-01 the one
doctor-completable safety section is `safety_alerts` (the plan-level stop
criteria and emergency action were retired). Offline bench only.
"""

from __future__ import annotations

from app.features.plan_generation.application.approval_use_case import _blank_required_leaves
from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import (
    c4_findings,
    ensure_safety_section_findings,
    to_generation_outcome,
)
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


def _refuse(path: str):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == path or row["claim_path"].startswith(path + "."):
                row.update(verdict="CONTRADICTED", repairable=False, repair_instruction="",
                           reason_codes=["SAFETY_ACTION_NOT_ENTAILED"])
        return value

    return verify


def test_the_withheld_finding_no_longer_hides_the_doctor_action_row():
    """The pure rule: two findings on one path, two decisions."""
    rows = c4_findings([
        {"kind": "unverified_claims_withheld", "detail": "1 claim withheld", "paths": ["safety_alerts"]},
        {"kind": "safety_section_awaiting_doctor", "detail": "write it", "paths": ["safety_alerts"]},
    ])
    assert [(r.code, r.claim_path) for r in rows] == [
        ("UNVERIFIED_CLAIMS_WITHHELD", "safety_alerts"),
        ("SAFETY_SECTION_AWAITING_DOCTOR", "safety_alerts"),
    ]
    assert len({r.finding_id for r in rows}) == 2


def test_safety_alerts_the_verifier_refused_reach_the_doctor_as_a_finding(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _refuse("safety_alerts")})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact["plan"]["safety_alerts"] == []
    generated = to_generation_outcome(outcome, "en")
    result = generated.plan.to_api_dict()
    rows = [r for r in result["findings"] if r["code"] == "SAFETY_SECTION_AWAITING_DOCTOR"]
    assert [r["claim_path"] for r in rows] == ["safety_alerts"], result["findings"]
    assert result["safety_alerts"] == [], "the server wrote no clinical text"
    assert generated.escalation_level == "escalated"
    assert generated.escalation_reasons == [{"code": "safety_section_awaiting_doctor", "count": 1}]
    # Unapprovable until the doctor writes it (approval_use_case gate).
    assert "safety_alerts" in _blank_required_leaves(result)


def test_a_section_emptied_after_the_pipelines_own_check_is_still_found_at_the_last_door():
    """Whatever emptied it: the runner reads the delivered body, not the pipeline's memory."""
    outcome = CandidateOutcome(
        disposition="PROCEED",
        artifact={"plan": {"safety_alerts": [], "reassessment": ["x"]}},
    )
    assert ensure_safety_section_findings(outcome) == ["safety_alerts"]
    assert [f["paths"] for f in outcome.findings if f["kind"] == "safety_section_awaiting_doctor"] == [["safety_alerts"]]
    # Idempotent: a second pass adds nothing.
    assert ensure_safety_section_findings(outcome) == ["safety_alerts"]
    assert len(outcome.findings) == 1


def test_a_complete_plan_is_routine(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    generated = to_generation_outcome(outcome, "en")
    assert generated.escalation_level == "routine"
    assert not [r for r in generated.plan.findings if r.code == "SAFETY_SECTION_AWAITING_DOCTOR"]
