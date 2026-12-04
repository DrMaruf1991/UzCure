"""Cycle 3 (2026-10-17) hidden roots, each reproduced from the four live staging jobs
(Fable FABLE-FOUR-CASES-SET2-AUDIT.md G2/G3/G4, Astra F-1/F-4) and fixed at its owner.
Every test states the deployed behaviour it replaces in its name."""
from __future__ import annotations

from app.features.plan_generation.application import safety_domains as sd
from app.features.plan_generation.application.pipeline.registry_orchestration import (
    ASSESSMENT_FIELDS_ABSENT,
    _condition_source,
    assessment_fields_absent_findings,
)
from app.features.plan_generation.application.source_coverage import (
    SOURCE_DOSE_SENTENCES_UNCOVERED,
    source_coverage_findings,
    uncovered_dose_sentences,
)
from app.features.plan_generation.application.watchdog import ATTENTION, audit
from app.features.plan_generation.domain.finding_subjects import case_fact_subject
from app.services import notification_templates as nt


# ------------------------------------------------------------------ F-1: a "case" subject is the case's own words
def test_a_case_subject_is_the_quote_not_the_english_value():
    fact = {"fact_id": "fact-07", "value": "Enoxaparin 60 mg subcutaneously once daily, three months in total for thrombosis",
            "source_quote": "эноксапарин 60 мг тери остига кунига бир марта, тромбоз сабабли жами уч ой давом этади"}
    assert case_fact_subject(fact) == {"text": fact["source_quote"], "source": "case"}
    # without a quote the value is said to be the plan's words, never the case's
    assert case_fact_subject({"fact_id": "x", "value": "Metformin 1000 mg twice daily"}) == {"text": "Metformin 1000 mg twice daily", "source": "plan"}
    assert case_fact_subject({"fact_id": "x"}) is None



# ------------------------------------------------------------------ F-4: the digest names an event in the recipient's language
def test_every_notification_type_has_a_localized_digest_label():
    offenders = {}
    for event_type in nt.TEMPLATES:
        if event_type.startswith("_"):
            continue
        # both the authored key form and the resolved reader locale (Astra F5, 2026-10-17)
        for lang in ("ru", "uz-Cyrl", "uz-cyrl"):
            label = (nt._localized_param_label(nt._EVENT_TYPE_LABELS[event_type], lang, event_type)
                     if event_type in nt._EVENT_TYPE_LABELS else nt._event_label_from_template(event_type, lang))
            if label == event_type.replace("_", " ") or not any("Ѐ" <= ch <= "ӿ" for ch in label):
                offenders[(event_type, lang)] = label
    assert not offenders, offenders


def test_the_stopped_generation_digest_is_cyrillic_for_the_resolved_uz_cyrl_reader():
    """Staging 2026-10-17 (Astra F5): the uz-Cyrl digest read "4 plan generation stopped" in English;
    the reader locale is resolved as `uz-cyrl`, the authored title key is `uz-Cyrl`."""
    label = nt._event_label_from_template("plan_generation_failed", "uz-cyrl")
    assert label != "plan generation stopped" and any("Ѐ" <= ch <= "ӿ" for ch in label), label


def test_the_shared_spend_refusal_is_its_own_cause_not_a_processing_limit():
    """Staging 2026-10-17 11:35 (jobs bfeaf29f, 5aa1d9d1): the author call was refused by the
    environment's shared spend authorization in 20 ms; the doctor read "processing limit (the time,
    the number of AI requests or the cost reserved for one plan)" — none of which had been reached."""
    from types import SimpleNamespace
    from app.features.plan_generation.application import doctor_draft as dd
    from app.features.plan_generation.application.review_localization import _TEXT

    def outcome(causes):
        return SimpleNamespace(findings=[], disposition="TECHNICAL_FAILURE", failure="technical_recovery_exhausted",
                               technical_failure={"code": "GENERATION_SPEND_CAP_REACHED", "message": "x", "causes": causes},
                               artifact=None, physical_calls=1, withheld_paths=[], logical_stages=[])
    shared = outcome([{"error_type": "CandidateTechnicalFailure", "status": None, "code": "GENERATION_SPEND_CAP_REACHED"},
                      {"error_type": "EngineeringSpendRefused", "status": None, "code": "GENERATION_SPEND_CAP_REACHED"}])
    own = outcome([{"error_type": "GenerationSpendCapReached", "status": None, "code": "GENERATION_SPEND_CAP_REACHED"}])
    assert dd.draft_cause(shared) == dd.SPEND_AUTHORIZATION
    assert dd.draft_cause(own) == dd.JOB_LIMIT
    assert dd.SPEND_AUTHORIZATION in dd.DRAFT_CAUSES and len(_TEXT[dd.SPEND_AUTHORIZATION]) == 4


def test_the_failed_generation_digest_is_not_english_in_russian():
    label = nt._event_label_from_template("plan_generation_failed", "ru")
    assert label != "plan generation failed"
    assert any("Ѐ" <= ch <= "ӿ" for ch in label), label


# ------------------------------------------------------------------ G3: a safety-domain question lends no condition to an exercise need
def test_a_safety_question_naming_its_own_domain_lends_no_condition():
    from app.features.plan_generation.application.pipeline.registry_orchestration import conditional_exercise_questions

    need = [{"need_id": "n1", "query": "walking endurance with oxygen saturation monitoring", "origin_ids": ["fact-01"]}]
    # the ru job's shape: the only question is a safety question whose condition is its own domain label
    planned = [{"query_id": "safety:interactions", "safety_domain": "interactions", "search_condition": "Drug Interactions", "safety_question": True, "status": "REQUIRED"}]
    assert _condition_source(planned) is None
    derived, _ = conditional_exercise_questions(planned, need)
    assert derived[0]["condition"] == need[0]["query"] and derived[0]["search_intervention"] == "" and derived[0]["condition_origin"] == "need"
    # the hip shape: a safety question that carries the patient's condition still lends it, and says so
    planned = [{"query_id": "safety:precautions", "safety_domain": "precautions", "search_condition": "hip fracture hemiarthroplasty", "safety_question": True}]
    chosen = _condition_source(planned)
    assert chosen["search_condition"] == "hip fracture hemiarthroplasty" and chosen["condition_origin"] == "safety_question"
    derived, _ = conditional_exercise_questions(planned, need)
    assert derived[0]["search_condition"] == "hip fracture hemiarthroplasty" and derived[0]["condition_origin"] == "safety_question"
    # a non-safety question outranks a safety one
    planned.append({"query_id": "q-main", "search_condition": "COPD exacerbation recovery", "status": "OPTIONAL"})
    assert _condition_source(planned)["query_id"] == "q-main" and _condition_source(planned)["condition_origin"] == "question"


# ------------------------------------------------------------------ G2: the assessment cannot be silently shallow
def test_a_strict_wire_assessment_that_omits_its_needs_is_said_so():
    silent = {"contract_version": "assess/3", "facts": [], "evidence_queries": []}
    kinds = [f["kind"] for f in assessment_fields_absent_findings(silent)]
    assert kinds == [ASSESSMENT_FIELDS_ABSENT]
    assert assessment_fields_absent_findings({"contract_version": "assess/3", "retrieval_needs": [], "registry_targeting": {}, "safety_domain_relevance": []}) == []
    # a legacy checkpoint without a contract version is not judged here
    assert assessment_fields_absent_findings({"facts": []}) == []


def test_a_denied_safety_domain_without_a_reason_is_a_finding():
    rows = [{"safety_domain": d, "relevant": False, "origin_ids": [], "reason": "Not pursued separately in this assessment."}
            for d in sd.SAFETY_DOMAINS]
    rows[0]["origin_ids"] = ["fact-01"]; rows[0]["reason"] = "No anticoagulant or interacting medicine is recorded (fact-01)."
    _, findings, audit_rows = sd.plan_safety_domains({"safety_domain_relevance": rows}, [])
    denied = [f for f in findings if f["kind"] == sd.SAFETY_DOMAIN_DENIED_WITHOUT_REASON]
    assert len(denied) == 1 and len(denied[0]["paths"]) == len(sd.SAFETY_DOMAINS) - 1, findings
    assert audit_rows[0]["state"] == "not_relevant" and audit_rows[1]["state"] == "not_relevant_unreasoned"


def test_dose_sentences_the_facts_do_not_quote_are_counted():
    case = ("Metformin 1000 mg twice daily with meals. Levothyroxine 100 micrograms once daily before breakfast. "
            "She walks 10 metres in 21 seconds. Эноксапарин 60 мг тери остига кунига бир марта.")
    facts = [{"fact_id": "f1", "source_quote": "Metformin 1000 mg twice daily with meals"}]
    missing = uncovered_dose_sentences(case, facts)
    assert [m[:12] for m in missing] == ["Levothyroxin", "She walks 10", "Эноксапарин "], missing
    finding = source_coverage_findings(case, facts)[0]
    assert finding["kind"] == SOURCE_DOSE_SENTENCES_UNCOVERED and finding["uncovered_count"] == 3 and finding["dose_sentence_count"] == 4
    assert finding["outcome"] == "PROCEED" and finding["decision_class"] == "record"
    assert source_coverage_findings(case, facts + [{"source_quote": "Levothyroxine 100 micrograms once daily before breakfast"}, {"source_quote": "She walks 10 metres in 21 seconds"}, {"source_quote": "эноксапарин 60 мг тери остига кунига бир марта"}]) == []


# ------------------------------------------------------------------ G4: the watchdog sees a paid no-output stage, an SLO miss, and compares read medicine names
def _body(**over):
    body = {"status": "succeeded", "outcome": "stopped_technical", "result": {"case_facts": [], "findings": [], "__meta": {}},
            "timing": {"end_to_end_seconds": 297.0, "slo_objective_seconds": 240, "slo_exceeded": True},
            "stage_timeline": [], "clinical_stages": [], "phases": []}
    body.update(over)
    return body


def test_a_paid_author_call_with_no_output_on_a_planless_job_is_a_verdict():
    rows = [{"id": 1838, "stage": "author_grounded_rehabilitation_plan", "outcome": "timeout", "model": "claude-opus-5-5",
             "reasoning_effort": "high", "deadline_s": 264, "stream_output_chars": 0, "stream_first_delta_ms": None, "usage_basis": "reserved_estimate"}]
    report = audit(_body(), ledger_rows=rows)
    codes = {v["check"]: v for v in report["verdicts"]}
    assert "W-14" in codes and codes["W-14"]["issue_key"] == "W-14:author_no_output:claude-opus-5-5:high"
    assert "W-11" in codes and codes["W-11"]["issue_key"] == "W-11:slo_missed" and codes["W-11"]["severity"] == ATTENTION
    # a completed author call with output raises neither
    ok = audit(_body(timing={"end_to_end_seconds": 180.0, "slo_objective_seconds": 240, "slo_exceeded": False}),
               ledger_rows=[{**rows[0], "outcome": "completed", "stream_output_chars": 48000}])
    assert not {v["check"] for v in ok["verdicts"]} & {"W-14", "W-11"}


def test_a_paid_path_stage_that_never_ran_on_a_planless_job_is_a_verdict():
    """Staging 2026-10-17 11:35 (API 8a6b5e84): two authors `budget_refused` (EngineeringSpendRefused,
    20 ms) and two verifies `provider_error` (BadRequestError 400) on jobs with no plan; the watchdog
    reported release CLEAR, issues: W-04 only."""
    refused = {"id": 1848, "stage": "author_grounded_rehabilitation_plan", "outcome": "budget_refused", "model": "claude-opus-5-5",
               "reasoning_effort": "low", "deadline_s": 246, "error_class": "EngineeringSpendRefused", "stream_output_chars": None}
    rejected = {"id": 1850, "stage": "verify_complete_artifact", "outcome": "provider_error", "model": "claude-sonnet-5-5",
                "reasoning_effort": "medium", "deadline_s": 210, "error_class": "BadRequestError", "stream_output_chars": None}
    # called as watchdog_audit calls it: never-sent outcomes named (they are not physical calls for W-10)
    from app.features.plan_generation.application.call_ledger import NEVER_SENT_OUTCOMES
    keys = {v["issue_key"] for v in audit(_body(status="failed", outcome=None), ledger_rows=[refused], never_sent_outcomes=NEVER_SENT_OUTCOMES)["verdicts"] if v["check"] == "W-14"}
    assert keys == {"W-14:stage_not_run:author:budget_refused:EngineeringSpendRefused"}, keys
    assert not [v for v in audit(_body(status="failed", outcome=None), ledger_rows=[refused], never_sent_outcomes=NEVER_SENT_OUTCOMES, physical_call_cap=3)["verdicts"] if v["check"] == "W-10"]
    keys = {v["issue_key"] for v in audit(_body(status="failed", outcome=None), ledger_rows=[rejected])["verdicts"] if v["check"] == "W-14"}
    assert keys == {"W-14:stage_not_run:verify:provider_error:BadRequestError"}, keys
    # a job that delivered a plan after a refused call raises nothing here
    with_plan = _body(phases=[{"phase": 1}])
    with_plan["result"]["phases"] = [{"phase": 1}]
    assert not [v for v in audit(with_plan, ledger_rows=[refused])["verdicts"] if v["check"] == "W-14"]


def test_the_vendors_words_for_a_rejected_request_are_recorded():
    """The two 400s above were recorded as `sdk_status: raised` and nothing else: the message
    "Schema is too complex." existed only at the vendor until a replay (req_011Cg7kU4FLy9QDntZo6M7MA).
    The observation keeps the error class, status and the vendor's structured kind; the words go
    to the operator log (anthropic_request_rejected), never into stored telemetry."""
    import anthropic, httpx, json
    from app.features.plan_generation.infrastructure.provider_observation import ProviderObservation, sanitize_observation
    response = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"), headers={"request-id": "req_test"})
    error = anthropic.BadRequestError("Error code: 400", response=response,
                                      body={"type": "error", "error": {"type": "invalid_request_error", "message": "Schema is too complex."}})
    observation = ProviderObservation()
    observation.enter({"max_tokens": 16})
    observation.raised(error)
    kept = sanitize_observation(observation.finish())
    assert kept["provider_error"] == {"type": "BadRequestError", "status": 400, "kind": "invalid_request_error"}, kept
    assert "too complex" not in json.dumps(kept), "no vendor free text in the observation (it can echo the request)"
    assert kept["sdk_status"] == "raised"
    # a returned call records none, and malformed telemetry is dropped
    assert sanitize_observation({"version": "provider-observation/1", "provider_error": {"status": 400}})["provider_error"] is None


def test_w04_reads_medicine_names_and_only_a_disclosure_about_the_fact_suppresses_it():
    fact = {"fact_id": "fact-06", "category": "medication", "presence": "present", "temporality": "current",
            "value": "Gliclazide 60 mg in the morning", "source_quote": "gliklazid 60 mg ertalab", "medicine_names": ["Gliclazide"]}
    body = _body(result={"case_facts": [fact], "findings": [], "medication_schedule": [{"medication": "Metformin"}], "__meta": {}})
    assert any(v["check"] == "W-04" for v in audit(body)["verdicts"]), "an unscheduled medicine fires on its read name"
    # a label-lookup finding that merely mentions the name in English does NOT suppress it
    body["result"]["findings"] = [{"kind": "medication_label_not_requested", "subject": "Gliclazide 60 mg in the morning", "paths": ["fact-06"]}]
    assert any(v["check"] == "W-04" for v in audit(body)["verdicts"])
    # a disclosure about this fact does
    body["result"]["findings"] = [{"kind": "medication_not_addressed", "paths": ["fact-06"]}]
    assert not any(v["check"] == "W-04" for v in audit(body)["verdicts"])
    # scheduled under its read name: nothing
    body["result"]["findings"] = []
    body["result"]["medication_schedule"] = [{"medication": "Gliclazide MR 60 mg"}]
    assert not any(v["check"] == "W-04" for v in audit(body)["verdicts"])
