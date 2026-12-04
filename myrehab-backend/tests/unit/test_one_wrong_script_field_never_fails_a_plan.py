"""A-CLIN-4 / RC-06: a wrong-script value is repaired or withheld on its own leaf,
machine fields are never language-checked, and one bad field never fails a plan."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    wrong_script_leaves,
)
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.fixture_provider import (
    FIXTURE_PROSE,
    script_for_language,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

CASE_RU = "Взрослый после операции на колене. Ходит с ходунками, клинически стабилен."


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(hooks, language="ru", case=CASE_RU):
    provider = SchemaDrivenProvider(hooks=hooks, word=script_for_language(language))

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=case, target_language=language, source_ids=["case_history"])
    )
    return outcome, provider


def _author_with(mutate):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        mutate(value)
        return value

    return {**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author}


def test_machine_fields_are_never_language_checked():
    plan = candidate_hooks.delivered_plan([None], language="ru")
    plan["verdict"] = "proceed"
    plan["phases"][0]["exercises"][0].update(
        media_state="unavailable", origin="ai_suggested", video_url=None
    )
    assert wrong_script_leaves(plan, "ru") == []


def test_a_bench_plan_in_each_language_is_in_its_own_script():
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert (
            wrong_script_leaves(candidate_hooks.delivered_plan([None], language=language), language)
            == []
        )


def test_one_wrong_script_field_is_repaired_and_the_plan_proceeds():
    def repair(req, value):
        value = candidate_hooks.repair(req, value)
        value["patches"] = [
            {
                "claim_path": "phases.0.goal",
                "action": "REPLACE",
                "plan_value_json": json.dumps(FIXTURE_PROSE["ru"]["goal"], ensure_ascii=False),
                "preserved_reason_codes": ["WRONG_OUTPUT_SCRIPT"],
            }
        ]
        return value

    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(goal="reduce pain"))
    outcome, provider = _run({**hooks, "repair_rejected_artifact_paths": repair})
    assert outcome.disposition == "PROCEED"
    assert "phases.0.goal" in outcome.repaired_paths
    assert outcome.artifact["plan"]["phases"][0]["goal"] == FIXTURE_PROSE["ru"]["goal"]
    assert sum(call.stage == "repair_rejected_artifact_paths" for call in provider.calls) == 1


def test_an_unrepaired_wrong_script_leaf_is_withheld_alone():
    outcome, _ = _run(
        _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    )
    assert outcome.disposition == "PROCEED"
    assert "reassessment" in outcome.withheld_paths
    assert outcome.artifact["plan"]["reassessment"] == []


def test_a_wrong_language_tag_on_a_plan_in_the_right_script_does_not_fail_it():
    outcome, _ = _run(_author_with(lambda value: value.update(target_language="en")))
    assert outcome.disposition == "PROCEED"
    assert any(f.get("kind") == "declared_language_mismatch" for f in outcome.findings)


@pytest.mark.parametrize(
    ("language", "value", "declared"),
    [
        ("ru", "Timed Up and Go", ["Timed Up and Go"]),
        ("ru", "Berg Balance Scale", ["Berg Balance Scale"]),
        ("ru", "6-minute walk test", ["6-minute walk test"]),
        ("ru", "SpO2", []),
        ("ru", "3x10", []),
        ("ru", "RPE 11-13", []),
        ("uz-cyrl", "NRS", []),
    ],
)
def test_a_latin_name_abbreviation_or_measure_is_not_wrong_script(language, value, declared):
    """The author is required to keep these in Latin (llm_functions.py, the
    untranslated-terms rule); a value that is one of them is not prose."""
    plan = candidate_hooks.delivered_plan([None], language=language)
    plan["untranslated_terms"] = declared
    plan["phases"][0]["goal"] = value
    plan["phases"][0]["exercises"][0]["intensity"] = value
    assert wrong_script_leaves(plan, language) == []


def test_latin_prose_in_a_cyrillic_plan_is_wrong_script():
    plan = candidate_hooks.delivered_plan([None], language="ru")
    plan["phases"][0]["goal"] = "reduce pain and restore range"
    plan["reassessment"] = ["6-minute walk test"]  # lowercase prose, never declared
    assert sorted(wrong_script_leaves(plan, "ru")) == ["phases.0.goal", "reassessment"]


def test_an_offered_registry_exercise_is_not_judged_by_the_name_the_server_replaces():
    def english_registry_name(value):
        for exercise in value["plan"]["phases"][0]["exercises"]:
            if exercise.get("exercise_id"):
                exercise["name"] = "Bench exercise 0"  # the offered canonical name

    outcome, provider = _run(_author_with(english_registry_name))
    assert outcome.disposition == "PROCEED"
    assert not any(path.startswith("phases.0.exercises") for path in outcome.withheld_paths)
    assert not any(call.stage == "repair_rejected_artifact_paths" for call in provider.calls)
    assert outcome.artifact["plan"]["phases"][0]["exercises"]


CASE_UZ = "Katta yoshli bemor tizza operatsiyasidan keyin. Yurish uchun yordamchi vosita ishlatadi."
CASE_UZ_CYRL = "Катта ёшли бемор тизза операциясидан кейин. Юриш учун ёрдамчи восита ишлатади."


def _repair_with(path, value):
    """The one bounded repair, answering `path` with `value` whatever its script."""

    def repair(req, answer):
        answer = candidate_hooks.repair(req, answer)
        answer["patches"] = [
            {
                "claim_path": path,
                "action": "REPLACE",
                "plan_value_json": json.dumps(value, ensure_ascii=False),
                "preserved_reason_codes": ["WRONG_OUTPUT_SCRIPT"],
            }
        ]
        return answer

    return repair


def _script_finding(outcome):
    return next(f for f in outcome.findings if f.get("kind") == "wrong_output_script_withheld")


def _verify_with(path, *rows):
    """The verifier, answering `path` with `rows` instead of SUPPORTED."""

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        answered = [row for row in value["verdicts"] if row["claim_path"] == path]
        value["verdicts"] = [row for row in value["verdicts"] if row["claim_path"] != path] + [
            {**answered[0], **row} for row in rows if answered
        ]
        return value

    return verify


def test_a_required_value_still_in_the_wrong_script_after_the_repair_is_delivered_empty():
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(goal="reduce pain"))
    outcome, provider = _run(
        {
            **hooks,
            "repair_rejected_artifact_paths": _repair_with("phases.0.goal", "reduce pain now"),
        }
    )
    assert outcome.disposition == "PROCEED", outcome.findings[-1:]
    assert outcome.artifact["plan"]["phases"][0]["goal"] == ""
    assert outcome.withheld_reasons["phases.0.goal"] == "language:WRONG_OUTPUT_SCRIPT"
    assert _script_finding(outcome)["paths"] == ["phases.0.goal"]
    assert sum(call.stage == "repair_rejected_artifact_paths" for call in provider.calls) == 1


def test_the_script_finding_names_only_what_the_doctor_writes():
    """An exercise withheld for its script is removed, not left for the doctor
    to write (a phase emptied by one is P1-T10's); the finding says which is which."""

    def goal_and_an_extra_exercise(value):
        phase = value["plan"]["phases"][0]
        phase["goal"] = "reduce pain"
        extra = {**phase["exercises"][0], "name": "gentle walking"}
        extra.pop("exercise_id", None)
        phase["exercises"].append(extra)

    outcome, _ = _run(_author_with(goal_and_an_extra_exercise))
    finding = _script_finding(outcome)
    assert finding["paths"] == ["phases.0.exercises.1", "phases.0.goal"]
    assert finding["doctor_writes"] == ["phases.0.goal"]
    assert finding["exercises_withheld"] == ["phases.0.exercises.1"]
    assert "for the doctor to write: ['phases.0.goal']" in finding["detail"]
    assert outcome.disposition == "PROCEED"


def test_an_optional_value_still_in_the_wrong_script_after_the_repair_is_withheld_alone():
    hooks = _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    outcome, _ = _run(
        {
            **hooks,
            "repair_rejected_artifact_paths": _repair_with("reassessment", ["review in two weeks"]),
        }
    )
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["plan"]["reassessment"] == []
    assert outcome.withheld_reasons["reassessment"] == "language:WRONG_OUTPUT_SCRIPT"
    assert _script_finding(outcome)["paths"] == ["reassessment"]


def test_a_stricter_verifier_verdict_on_a_wrong_script_leaf_stands():
    hooks = _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    contradicted = {
        "verdict": "CONTRADICTED",
        "repairable": False,
        "reason_codes": ["CONTRADICTS_CASE"],
    }
    outcome, provider = _run(
        {**hooks, "verify_complete_artifact": _verify_with("reassessment", contradicted)}
    )
    rows = [row for row in outcome.artifact["verdicts"] if row["claim_path"] == "reassessment"]
    assert [row["verdict"] for row in rows] == ["CONTRADICTED"]
    # The script problem is on the row too, but a server note never makes a
    # refusal the verifier left unrepairable into a repairable one.
    assert rows[0]["reason_codes"] == [
        "CONTRADICTS_CASE",
        "WRONG_OUTPUT_SCRIPT",
        "SERVER_SCRIPT_CHECK",
    ]
    assert not rows[0].get("repair_instruction")
    # The clinical refusal is the reason on the record, not the script.
    assert outcome.withheld_reasons["reassessment"] != "language:WRONG_OUTPUT_SCRIPT"
    assert outcome.artifact["plan"]["reassessment"] == []
    assert outcome.disposition == "PROCEED"
    assert not any(call.stage == "repair_rejected_artifact_paths" for call in provider.calls)


def test_a_refusal_beside_a_supported_row_for_the_same_leaf_is_never_replaced():
    hooks = _author_with(lambda value: value["plan"].update(reassessment=["review at two weeks"]))
    contradicted = {"verdict": "CONTRADICTED", "repairable": False, "reason_codes": ["X"]}
    outcome, _ = _run(
        {
            **hooks,
            "verify_complete_artifact": _verify_with(
                "reassessment", {"verdict": "SUPPORTED"}, contradicted
            ),
        }
    )
    rows = [row for row in outcome.artifact["verdicts"] if row["claim_path"] == "reassessment"]
    assert [row["verdict"] for row in rows] == ["SUPPORTED", "CONTRADICTED"]


def _capture_repair(seen):
    def repair(req, value):
        seen.extend(json.loads(req.user_message or "{}").get("rejected") or [])
        return candidate_hooks.repair(req, value)

    return repair


@pytest.mark.parametrize(
    ("language", "case", "wrong", "script"),
    [
        ("uz", CASE_UZ, "эрта", "Uzbek written in LATIN script"),
        ("ru", CASE_RU, "early", "Russian written in CYRILLIC script"),
    ],
)
def test_the_repair_is_told_the_script_not_only_the_language_code(language, case, wrong, script):
    seen = []
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(phase_name=wrong))
    _run(
        {**hooks, "repair_rejected_artifact_paths": _capture_repair(seen)},
        language=language,
        case=case,
    )
    row = next(row for row in seen if row["claim_path"] == "phases.0.phase_name")
    assert script in row["repair_instruction"]


def test_a_clinical_refusal_of_a_wrong_script_leaf_also_carries_the_script_instruction():
    seen = []
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update(goal="reduce pain"))
    contradicted = {
        "verdict": "CONTRADICTED",
        "repairable": True,
        "reason_codes": ["CONTRADICTS_CASE"],
        "repair_instruction": "State the goal the case supports.",
    }
    _run(
        {
            **hooks,
            "verify_complete_artifact": _verify_with("phases.0.goal", contradicted),
            "repair_rejected_artifact_paths": _capture_repair(seen),
        }
    )
    row = next(row for row in seen if row["claim_path"] == "phases.0.goal")
    assert row["verdict"] == "CONTRADICTED"
    assert row["repair_instruction"].startswith("State the goal the case supports.")
    assert "Russian written in CYRILLIC script" in row["repair_instruction"]
    assert row["reason_codes"] == ["CONTRADICTS_CASE", "WRONG_OUTPUT_SCRIPT", "SERVER_SCRIPT_CHECK"]


@pytest.mark.parametrize(
    ("language", "case", "path", "authored", "answer", "delivered"),
    [
        # uz is Latin: a Cyrillic phase name, "repaired" into Cyrillic again.
        ("uz", CASE_UZ, "phase_name", "эрта", FIXTURE_PROSE["uz-cyrl"]["phase"], ""),
        # uz-Cyrl is Cyrillic: a Latin goal, repaired into Cyrillic.
        (
            "uz-cyrl",
            CASE_UZ_CYRL,
            "goal",
            FIXTURE_PROSE["uz"]["goal"],
            FIXTURE_PROSE["uz-cyrl"]["goal"],
            FIXTURE_PROSE["uz-cyrl"]["goal"],
        ),
    ],
)
def test_uzbek_latin_and_uzbek_cyrillic_are_each_held_to_their_own_script(
    language, case, path, authored, answer, delivered
):
    hooks = _author_with(lambda value: value["plan"]["phases"][0].update({path: authored}))
    outcome, _ = _run(
        {**hooks, "repair_rejected_artifact_paths": _repair_with(f"phases.0.{path}", answer)},
        language=language,
        case=case,
    )
    assert outcome.disposition == "PROCEED", outcome.findings[-1:]
    assert outcome.artifact["plan"]["phases"][0][path] == delivered
    withheld = f"phases.0.{path}" in outcome.withheld_paths
    assert withheld == (delivered == "")


def test_a_script_verdict_is_marked_as_the_servers_not_layer_threes():
    outcome, _ = _run(_author_with(lambda value: value["plan"].update(reassessment=["review"])))
    row = next(row for row in outcome.artifact["verdicts"] if row["claim_path"] == "reassessment")
    assert row["verdict"] == "LANGUAGE_MEANING_ERROR"
    assert "SERVER_SCRIPT_CHECK" in row["reason_codes"]
