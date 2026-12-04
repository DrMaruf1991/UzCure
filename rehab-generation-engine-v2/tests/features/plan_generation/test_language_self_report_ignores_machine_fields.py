"""The language self-check reads the patient's copy, never the server's bookkeeping.

On staging 52% of delivered plans were escalated `plan_self_check_failed`
because `_language_self_report` scored fields no author wrote in the plan's
language: `case_facts.N.{source_quote,presence,temporality,certainty,category}`
(layer-1 enums and the doctor's own verbatim sentence) and
`findings.N.{finding_id,code,message_key}` with the server's own English
diagnostic text. Those are machine or verbatim fields at any depth. A real
prose leak in a goal is still a leak.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.infrastructure.language_check import walk_prose_fields
from app.features.plan_generation.jobs.worker import _language_self_report

CYRILLIC_GOAL = "Тиззани аста-секин букиш ва оғриқни камайтириш."
CYRILLIC_ACTION = "Кўкрак оғриғи пайдо бўлса, машқни тўхтатинг ва шифокорга мурожаат қилинг."

SERVER_FINDING = {
    "finding_id": "49bfcce142a5",
    "code": "UNVERIFIED_CLAIMS_WITHHELD",
    "claim_path": "safety_alerts.1",
    "message_key": "finding.UNVERIFIED_CLAIMS_WITHHELD",
    "detail": "1 claim(s) were not supported by verification and were withheld from the plan",
    "subject": "",
    "subject_source": "",
}

CASE_FACT = {
    # The doctor wrote the case in English; the quote is theirs, verbatim.
    "category": "medication",
    "source_quote": "Metformin 500 mg twice daily, last HbA1c 7.9% in August",
    "presence": "present",
    "temporality": "current",
    "certainty": "confirmed",
    "laterality": "not_applicable",
}


def _cmd() -> GeneratePlanCommand:
    return GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        case_history_text="x" * 40,
        output_language=PlanLanguage.UZ_CYRILLIC,
        output_language_requested="uz-cyrl",
        output_language_source="request",
    )


def _plan(goal: str = CYRILLIC_GOAL) -> dict:
    return {
        "output_language": "uz-cyrl",
        "plan_metadata": {"diagnosis_short": "Тизза остеоартрити"},
        "phases": [{"phase_name": "Биринчи босқич", "goal": goal, "exercises": []}],
        "safety_alerts": [{"alert": CYRILLIC_ACTION}],
        "case_facts": [CASE_FACT, {**CASE_FACT, "category": "procedure", "source_quote": "Right TKA on 2026-08-20"}],
        "findings": [SERVER_FINDING],
        # The hold presentation carries the raw pipeline findings one level down.
        "source_provenance": {
            "kind": "original_gate_findings",
            "findings": [{"kind": "unverified_claims_withheld", "outcome": "PROCEED",
                          "detail": "1 claim(s) were not supported by verification"}],
        },
    }


def test_machine_and_verbatim_fields_are_not_prose():
    paths = [path for path, _ in walk_prose_fields(_plan())]
    assert not any(path.startswith("case_facts") for path in paths), paths
    assert not any(".findings." in path or path.startswith("findings") for path in paths), paths
    assert "phases.0.goal" in paths and "safety_alerts.0.alert" in paths


def test_a_plan_whose_only_foreign_script_sits_in_machine_fields_is_consistent():
    report = _language_self_report(_cmd(), _plan())
    assert report["consistent"] is True, report["mismatches"]
    assert report["foreign_prose_words"] == []
    assert report["field_script_mismatches"] == []
    assert report["field_language_mismatches"] == []


def test_a_real_prose_leak_in_a_goal_is_still_inconsistent():
    report = _language_self_report(_cmd(), _plan(goal="Bend the knee slowly and reduce the pain."))
    assert report["consistent"] is False
    assert "phases.0.goal" in report["field_script_mismatches"]


@pytest.mark.parametrize("language", [PlanLanguage.RU, PlanLanguage.UZ])
def test_a_clinical_string_under_a_key_named_findings_is_still_checked(language):
    """The exemption is by shape, not by name: a phase field holding copy stays copy."""
    plan = {"output_language": language.value,
            "phases": [{"goal": "x", "findings": "The patient should perform the exercise daily"}]}
    assert "phases.0.findings" in [path for path, _ in walk_prose_fields(plan)]
