"""MINIMUM SAFETY LAYER (owner, 2026-10-07): the plan's safety alerts are its content.

"Don't inject the generated rehab plan with unnecessary safety and other
things"; "the doctor doesn't need so much exaggerated things". Red is for a
genuine acute concern only. Measured before (audit 2026-10-07, review-screen
safety volume, fixture audit-copd): every safety alert was stamped critical,
became its own blocking task and needed its own decision - 8 alerts, 8 red
cards, 8 required decisions, 183 warning fragments on one plan.

Approving the plan is the doctor's confirmation of its safety section. What
still gates approval is unchanged: an undecided acute review, a Block
interaction, decision-required verification findings, required content, the
reviewed revision, ready presentations.
"""
from __future__ import annotations

from app.features.plan_generation.application import alert_severity as sev
from app.features.plan_generation.domain.findings import reconcile_dispositions

PLAN = {
    "safety_alerts": [
        {"alert": "Stop if chest pain", "detail": "Seek care."},
        {"alert": "Avoid breath holding", "detail": "Exhale on effort."},
    ],
    "drug_interactions": [
        {"drug": "a", "severity": "Block"},
        {"drug": "b", "severity": "Caution"},
        {"drug": "c", "severity": "OK"},
    ],
    "escalation_reasons": [{"code": "generation_draft_awaiting_doctor", "count": 1},
                           {"code": "acute_activation_review", "count": 1}],
    "__meta": {"artifact": {"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": [{"x": 1}]}}},
}


def test_a_plan_with_safety_alerts_needs_no_decision_per_alert():
    assert reconcile_dispositions(PLAN, []) == []


def test_a_safety_alert_is_not_painted_as_an_alarm():
    out = sev.annotate_alert_severity(PLAN)
    assert [row[sev.FIELD] for row in out["safety_alerts"]] == [sev.NONE, sev.NONE]


def test_only_a_block_interaction_is_critical():
    out = sev.annotate_alert_severity(PLAN)
    assert [row[sev.FIELD] for row in out["drug_interactions"]] == [sev.CRITICAL, sev.ATTENTION, sev.NONE]


def test_red_is_kept_for_the_acute_concern_alone():
    out = sev.annotate_alert_severity(PLAN)
    assert [row[sev.FIELD] for row in out["escalation_reasons"]] == [sev.ATTENTION, sev.CRITICAL]
    review = out["__meta"]["artifact"]["safety_review"]
    assert review[sev.FIELD] == sev.CRITICAL
    assert [row[sev.FIELD] for row in review["concerns"]] == [sev.CRITICAL]
