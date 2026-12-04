"""Call 2 must be told the rule call 3 grades its safety sections by.

THE MEASURED DEFECT. Every recent staging job (build 3408e583, 2026-09-29/30:
b3f751d6, f3b3bcee, c096a78e, 520c3198, be755e43, 7112c9c9, 5efc67f1,
d4e10a0e, ee117375, 78265fd9, 1fb663c9) ran assess -> author -> verify ->
repair -> recheck: five calls, not three. In the nine that delivered a plan,
EVERY repair set contained an `emergency_stop_criteria.N` or
`emergency_action` path (32 of 56 repairable paths), and 20 of the 28 paths
still withheld after the repair were those same safety leaves - e.g. "Stop the
session immediately for new chest pain, severe breathlessness or fainting"
for a hip-replacement patient with no documented cardiac condition (5efc67f1),
repair:UNREPAIRED. None of those plans carried an author statement for any
`emergency_stop_criteria.N` path.

THE CONTRADICTION. The verifier (VERIFY_COMPLETE_ARTIFACT_PROMPT, "SAFETY
LEAVES") refuses a stop criterion that the accepted facts and supplied
evidence do not support for this Patient, a numeric limit the record does not
document, and a criterion for a condition the Patient does not have. The
author was told only that the three sections are "never optional", that "a
plan without them is refused by the server", and - in the schema - to list
"vital-sign limits, glucose limits". Nothing told it to ground each item or
cite it, so it wrote generic red flags the verifier then refused, and the
bounded repair (which may use only existing support) could not fix them.
Repair became the norm; the design is three calls with repair the exception.

The fix is the authoring contract, not a looser verifier: the author is told
the same grounding rule, asked for a statement at each safety item's own path,
and no longer invited to invent limits. The server already delivers an
emptied safety section for the Doctor to write (DOCTOR_COMPLETABLE_SECTIONS),
so the author is not told a falsehood about refusal either.

Since 2026-10-01 the plan-level stop criteria and emergency action are
retired (owner decision); the rule now governs the safety alerts, the one
safety section that remains.

Whether the live model now produces grounded safety items first time is NOT
verified by this test; it locks the contract text both calls read.
"""

from __future__ import annotations

import json

from app.features.plan_generation.application.llm_functions import (
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT as AUTHOR,
    VERIFY_COMPLETE_ARTIFACT_PROMPT as VERIFY,
    delivered_plan_schema,
)


def _schema_text() -> str:
    schema = delivered_plan_schema()
    props = schema["properties"]
    return json.dumps(
        {k: props[k] for k in ("safety_alerts",)},
        ensure_ascii=False,
    ).lower()


def test_the_verifier_rule_the_author_must_meet_is_still_the_verifiers():
    text = " ".join(VERIFY.split())
    assert "SAFETY LEAVES" in text
    assert "a numeric limit the record does not document" in text


def test_the_author_grounds_every_safety_item_with_a_statement_at_its_own_path():
    text = " ".join(AUTHOR.split())
    assert "judged like every other claim" in text, "the author is told the verifier's rule"
    assert "safety_alerts.N" in text
    for retired in ("emergency_stop_criteria", "emergency_action"):
        assert retired not in text, retired
    assert "citing the accepted fact or supplied evidence that supports it" in text


def test_the_author_is_not_invited_to_invent_limits_or_foreign_warnings():
    text = " ".join(AUTHOR.split())
    assert "no numeric limit that neither the record nor a supplied passage gives" in text
    assert "no warning sign for a condition this Patient is not documented to have" in text
    schema = _schema_text()
    assert "vital-sign limits" not in schema and "glucose limits" not in schema


def test_the_author_is_not_told_a_falsehood_about_the_server_refusing_the_plan():
    text = " ".join(AUTHOR.split())
    assert "A plan without them is refused by the server" not in text
