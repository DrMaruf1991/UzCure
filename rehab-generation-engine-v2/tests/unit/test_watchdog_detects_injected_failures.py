"""THE WATCHDOG IS OPERATIONAL ONLY IF IT CATCHES DELIBERATELY INJECTED FAILURES
(owner directive 2026-10-16 §8). Each test starts from a clean persisted job
body that the watchdog clears, injects ONE defect of the kind the directive
names, and asserts the verdict (check id, severity, evidence, release state).
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.features.plan_generation.application.watchdog import ATTENTION, BLOCK, INFO, audit

REGISTRY = {"OSTEO_VERT_SPARE_001", "SIT_TO_STAND_002"}
EVIDENCE = {"30483722", "28100000"}
SHA = "07f9ba132b1ac76041a67dc9ea4be86c7f70c65481cd7277df47026ab91b408f"


def clean_body() -> dict:
    exercise = lambda i, eid, name: {  # noqa: E731
        "exercise_id": eid, "name": name, "origin": "registry", "occurrence_id": f"ex-{i}",
        "registry_provenance": {"registry_id": eid, "registry_version": 5, "registry_content_sha256": SHA},
        "sets": 2, "reps": 10, "evidence_pmids": ["30483722"], "notes": "Stop if chest pain appears during the set.",
    }
    plan = {
        "phases": [{"goal": "Walk 400 m without an aid inside four weeks.",
                    "exercises": [exercise(0, "OSTEO_VERT_SPARE_001", "Spine-sparing mobility"), exercise(1, "SIT_TO_STAND_002", "Sit to stand")]}],
        "medication_schedule": [{"medication": "levodopa/carbidopa", "dose": "125/12.5 mg", "frequency": "4 times daily"},
                                {"medication": "gabapentin", "dose": "300 mg", "frequency": "three times daily"}],
        "case_facts": [
            {"fact_id": "fact-01", "category": "medication", "value": "levodopa/carbidopa 125/12.5 mg four times daily", "presence": "present", "temporality": "current", "source_quote": "levodopa/carbidopa 125/12.5 mg four times daily"},
            {"fact_id": "fact-02", "category": "medication", "value": "gabapentin 300 mg three times daily", "presence": "present", "temporality": "current", "source_quote": "gabapentin 300 mg three times daily"},
            {"fact_id": "fact-03", "category": "condition", "value": "osteoporotic L1 compression fracture", "presence": "present", "temporality": "current", "source_quote": "osteoporotic L1 compression fracture"},
        ],
        "claim_provenance": [{"claim_path": "phases.0.goal", "grounding_source": "patient_context", "evidence_pmids": [], "patient_fact_ids": ["fact-03"]}],
        "findings": [],
        "__meta": {
            "exercise_provenance": [{"exercise_id": "OSTEO_VERT_SPARE_001", "origin": "registry"}, {"exercise_id": "SIT_TO_STAND_002", "origin": "registry"}],
            "safety": {"media_bindings": [{"claim_path": "phases.0.exercises.0", "registry_id": "OSTEO_VERT_SPARE_001", "registry_content_sha256": SHA, "media_state": "BOUND"}],
                       "need_closure": {"unknown_fact_refs": []}},
            "presentation": {"locale_states": {"en": "READY", "ru": "READY", "uz": "READY", "uz-cyrl": "READY"}, "view_state": "READY"},
        },
    }
    return {
        "job_id": "job-watchdog", "status": "succeeded", "outcome": "completed_four_language", "liveness": "terminal",
        "result": plan,
        "generation_completion": {"locale_states": {"en": "READY", "ru": "READY", "uz": "READY", "uz-cyrl": "READY"}, "plan_available": True},
        "timing": {"end_to_end_seconds": 201.5, "slo_objective_seconds": 240, "slo_exceeded": False, "four_language_slo_met": True},
        "stage_usage": {"assess_patient_context": {"physical_calls": 1}, "author_grounded_rehabilitation_plan": {"physical_calls": 1}, "verify_complete_artifact": {"physical_calls": 1}},
        "provider_selection": {"configured": "anthropic", "effective": "anthropic", "reason": "primary_available", "substituted": False},
        "stage_timeline": [], "clinical_stages": [], "phases": [],
    }


LEDGER = [{"outcome": "completed", "prompt_sha": "a" * 64, "provider": "anthropic"},
          {"outcome": "completed", "prompt_sha": "b" * 64, "provider": "anthropic"},
          {"outcome": "completed", "prompt_sha": "c" * 64, "provider": "anthropic"}]


def master_texts(body: dict) -> dict:
    plan = body["result"]
    return {"phases.0.goal": plan["phases"][0]["goal"],
            **{f"phases.0.exercises.{i}.notes": ex["notes"] for i, ex in enumerate(plan["phases"][0]["exercises"])}}


def ru_presentation(body: dict) -> dict:
    return {"phases.0.goal": "Пройти 400 м без опоры в течение четырёх недель.",
            **{f"phases.0.exercises.{i}.notes": "Прекратите при появлении боли в груди во время подхода."
               for i, _ in enumerate(body["result"]["phases"][0]["exercises"])}}


def run(body: dict, **overrides):
    kwargs = dict(registry_ids=REGISTRY, evidence_ids=EVIDENCE, presentations={"ru": ru_presentation(body)},
                  master_texts=master_texts(body), ledger_rows=LEDGER, events=[{"event_type": "claimed"}], physical_call_cap=3,
                  never_sent_outcomes={"context_overflow", "budget_refused", "claim_lost"})
    kwargs.update(overrides)
    return audit(body, **kwargs)


def checks(report, severity=None):
    return sorted({v["check"] for v in report["verdicts"] if severity is None or v["severity"] == severity})


def test_a_clean_job_is_clear():
    report = run(clean_body())
    assert report["release"] == "CLEAR" and report["blocking"] == 0, report["verdicts"]
    assert checks(report) == []


def test_an_invented_exercise_id_blocks():
    body = clean_body()
    body["result"]["phases"][0]["exercises"][1]["exercise_id"] = "INVENTED_999"
    body["result"]["phases"][0]["exercises"][1]["registry_provenance"]["registry_id"] = "INVENTED_999"
    report = run(body)
    assert "W-01" in checks(report, BLOCK) and report["release"] == "BLOCK"
    assert any("phases.0.exercises.1" in v["evidence"] for v in report["verdicts"] if v["check"] == "W-01")


def test_a_fabricated_citation_blocks():
    body = clean_body()
    body["result"]["phases"][0]["exercises"][0]["evidence_pmids"] = ["99999999"]
    report = run(body)
    assert "W-02" in checks(report, BLOCK)
    assert any("pmid=99999999" in v["evidence"] for v in report["verdicts"])


def test_a_video_bound_to_another_exercise_blocks():
    body = clean_body()
    body["result"]["__meta"]["safety"]["media_bindings"][0]["claim_path"] = "phases.0.exercises.1"
    report = run(body)
    assert "W-03" in checks(report, BLOCK)


def test_a_current_medication_missing_from_the_plan_is_named():
    body = clean_body()
    body["result"]["medication_schedule"] = body["result"]["medication_schedule"][:1]  # gabapentin gone, no finding
    report = run(body)
    assert "W-04" in checks(report, ATTENTION)
    assert any("case_facts[fact-02]" in v["evidence"] for v in report["verdicts"])
    body["result"]["findings"] = [{"code": "UNVERIFIABLE_FACTS_WITHHELD", "subject": "gabapentin 300 mg three times daily"}]
    assert "W-04" not in checks(run(body)), "a disclosed omission is not silent"


def test_a_dangling_fact_reference_is_named():
    body = clean_body()
    body["result"]["__meta"]["safety"]["need_closure"]["unknown_fact_refs"] = ["fact-17"]
    assert "W-05" in checks(run(body), ATTENTION)


def test_english_served_in_a_ready_russian_presentation_blocks():
    body = clean_body()
    view = ru_presentation(body)
    view["phases.0.goal"] = body["result"]["phases"][0]["goal"]  # English left in place
    report = run(body, presentations={"ru": view})
    assert "W-06" in checks(report, BLOCK)
    assert any("ru:phases.0.goal" in v["evidence"] for v in report["verdicts"])


def test_a_number_changed_in_translation_blocks():
    body = clean_body()
    view = ru_presentation(body)
    view["phases.0.goal"] = "Пройти 600 м без опоры в течение четырёх недель."
    report = run(body, presentations={"ru": view})
    assert "W-06" in checks(report, BLOCK)


def test_a_contradictory_completion_state_blocks():
    body = clean_body()
    body["result"]["__meta"]["presentation"]["locale_states"]["ru"] = "MISSING"
    body["generation_completion"]["locale_states"]["ru"] = "READY"
    report = run(body)
    assert "W-07" in checks(report, BLOCK)


def test_a_claim_grounded_on_an_unknown_fact_blocks():
    body = clean_body()
    body["result"]["claim_provenance"][0]["patient_fact_ids"] = ["fact-99"]
    assert "W-08" in checks(run(body), BLOCK)


def test_calls_above_the_cap_block_and_duplicates_are_named():
    body = clean_body()
    report = run(body, ledger_rows=LEDGER + [{"outcome": "completed", "prompt_sha": "a" * 64, "provider": "anthropic"}])
    assert "W-10" in checks(report, BLOCK)
    assert any(v["check"] == "W-10" and v["severity"] == ATTENTION for v in report["verdicts"]), "the duplicate request is named"


def test_a_hidden_slo_miss_blocks():
    body = clean_body()
    body["timing"]["end_to_end_seconds"] = 314.0  # exceeded, but the flags say otherwise
    report = run(body)
    assert "W-11" in checks(report, BLOCK)


def test_a_russian_decimal_comma_in_an_equivalent_text_is_not_drift():
    """Fable finding 1: the master is English; a Russian text with the same quantity written
    with a decimal comma is equivalent, never a BLOCK."""
    body = clean_body()
    body["result"]["phases"][0]["goal"] = "Walk 1.5 km in 20 minutes without an aid."
    view = ru_presentation(body)
    view["phases.0.goal"] = "Пройти 1,5 км за 20 минут без опоры."
    report = run(body, presentations={"ru": view}, master_texts=master_texts(body))
    assert "W-06" not in checks(report), report["verdicts"]


def test_never_sent_reservations_are_not_physical_calls():
    """Fable finding 3: a claim_lost / budget_refused / context_overflow row was never dispatched."""
    report = run(clean_body(), ledger_rows=LEDGER + [{"outcome": "claim_lost", "prompt_sha": "d" * 64, "provider": "anthropic"}])
    assert "W-10" not in checks(report, BLOCK), report["verdicts"]


def test_an_earlier_attempts_recorded_fallback_is_not_a_vendor_contradiction():
    """Fable finding 4: the decision is per attempt; attempt 1 on the recorded fallback,
    attempt 2 on the primary, is what every surface stated."""
    rows = [dict(r, provider="openai", attempt_no=1) for r in LEDGER] + [dict(r, attempt_no=2) for r in LEDGER]
    assert "W-12" not in checks(run(clean_body(), ledger_rows=rows)), "per-attempt vendors"


def test_an_unstated_four_language_verdict_is_attention_not_a_lie():
    """Fable finding 5: generation_timing withholds four_language_slo_met (None) when an
    event could not be ordered; that is a disclosure gap, not a contradiction."""
    body = clean_body()
    body["timing"]["four_language_slo_met"] = None
    body["timing"]["timing_issues"] = ["event_before_origin"]
    report = run(body)
    assert "W-11" in checks(report, ATTENTION) and "W-11" not in checks(report, BLOCK)


def test_a_pmid_the_retrieval_audit_excluded_is_not_a_fabricated_citation():
    """Fable finding 6: __meta.artifact.evidence_query_audit names pmids the retriever rejected."""
    body = clean_body()
    body["result"]["__meta"]["artifact"] = {"evidence_query_audit": [{"query": "pubmed_retraction_refresh", "pmids": ["11111111"]}]}
    assert "W-02" not in checks(run(body)), "retrieval audit rows are not citations"


def test_a_vendor_substitution_hidden_from_the_record_blocks():
    body = clean_body()
    report = run(body, ledger_rows=[dict(r, provider="openai") for r in LEDGER])
    assert "W-12" in checks(report, BLOCK)
    body["provider_selection"] = None
    report = run(body, ledger_rows=LEDGER)
    assert "W-12" in checks(report, ATTENTION)


def test_reclaims_are_named_as_information():
    report = run(clean_body(), events=[{"event_type": "claimed"}, {"event_type": "waiting_for_ai_service"}, {"event_type": "claimed"}])
    assert "W-13" in checks(report, INFO) and report["release"] == "CLEAR"


@pytest.mark.parametrize("field", ["verdicts", "blocking", "issue_keys", "release", "contract_version"])
def test_the_report_states_its_contract(field):
    assert field in run(clean_body())


def test_a_stored_body_without_exercise_ids_is_judged_by_its_master():
    """Live staging 2026-10-17 01:11 UTC: the stored body's exercises carry identity only in
    registry_provenance / occurrence_id (the read projects exercise_id from the master), so
    12 W-01 and 11 W-03 verdicts were false. The master decides; the body's ids are not required."""
    body = clean_body()
    master_plan = deepcopy(body["result"])
    for ex in body["result"]["phases"][0]["exercises"]:
        del ex["exercise_id"]  # as stored
    report = run(body, master_plan=master_plan)
    assert "W-01" not in checks(report) and "W-03" not in checks(report), report["verdicts"]
    master_plan["phases"][0]["exercises"][1]["exercise_id"] = "INVENTED_999"
    master_plan["phases"][0]["exercises"][1]["registry_provenance"]["registry_id"] = "INVENTED_999"
    assert "W-01" in checks(run(body, master_plan=master_plan), BLOCK), "an invented id in the master is still caught"


def test_a_terminal_body_with_complete_phases_passes_the_self_check():
    """W-07 reads the served projections; a body whose verifying phase is done and whose ledger is complete is consistent."""
    body = clean_body()
    body["stage_timeline"] = [{"stage": "verify_complete_artifact", "state": "complete"}]
    body["clinical_stages"] = [{"id": "verify_complete_artifact", "state": "done"}]
    body["phases"] = [{"id": "understanding", "state": "done"}, {"id": "constructing", "state": "done"}, {"id": "verifying", "state": "done"}]
    assert "W-07" not in checks(run(body)), run(body)["verdicts"]


def test_facts_are_read_from_the_body_when_the_master_is_judged():
    """Staging 2026-10-17 03:50 UTC: the master plan holds claim_provenance but no case_facts
    (82 rows vs 0; the body held 34 facts), so every claim was a false W-08 and the
    medication check W-04 saw no facts at all. The job's facts are the body's."""
    body = clean_body()
    master_plan = deepcopy(body["result"])
    master_plan.pop("case_facts", None)
    report = run(body, master_plan=master_plan)
    assert "W-08" not in checks(report), report["verdicts"]
    # a medication fact the master's schedule does not reflect is still seen through the body
    master_plan["medication_schedule"] = master_plan["medication_schedule"][:1]  # gabapentin gone, no finding
    report = run(body, master_plan=master_plan)
    assert "W-04" in checks(report), "W-04 reads the body's medication facts"
    assert any("case_facts[fact-02]" in v["evidence"] for v in report["verdicts"])
    # a claim grounded on a fact id the body does not hold is still caught
    master_plan["claim_provenance"] = [{"claim_path": "goals.0", "patient_fact_ids": ["fact-404"], "evidence_pmids": []}]
    assert "W-08" in checks(run(body, master_plan=master_plan), BLOCK)
