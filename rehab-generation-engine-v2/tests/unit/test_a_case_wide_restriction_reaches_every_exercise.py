"""CON: a restriction for all of the patient's activity has one home and reaches every exercise.

SYMPTOM (staging hip 092c21f0, engine 61743d5; probe staging-probes/CON): the
surgeon's posterior hip precautions for 6 weeks (fact-04: no flexion beyond 90
degrees, no adduction, no internal rotation) bind every activity. The plan had
them as one of five safety alerts; 2 of its 5 exercise rows stated them in full,
the standing and stair rows omitted them, and the patient's stop rules are
built from each row's precautions alone.

ROOT: a case-wide restriction had no structured home. Call 1 kept restrictions
per need only (053af72), and the author had to repeat the restriction in every
exercise; nothing bound it to every exercise or checked that it reached one.

INVARIANT: Call 1 names each case-wide restriction by its facts; the plan
carries it in ONE safety alert that binds every exercise, grounded in those
facts; every exercise card the patient receives states it; a restriction no
delivered binding alert carries is named to the doctor.
"""

from __future__ import annotations

from app.features.plan_generation.application.case_restrictions import (
    BOUND,
    CASE_RESTRICTION_NOT_BOUND,
    NOT_BOUND,
    accepted_case_restrictions,
    binding_alert_texts,
    not_bound_finding,
    restriction_record,
    with_bound_restrictions,
)
from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import _PubMedTransport, _ledger_schema  # noqa: F401

HIP_ALERT = {"alert": "Protect the operated left hip.",
             "detail": "For 6 weeks do not bend the hip beyond 90 degrees, cross the legs or turn it inward.",
             "binds_every_exercise": True}
HIP_TEXT = f"{HIP_ALERT['alert']} {HIP_ALERT['detail']}"


def test_call_one_restrictions_keep_only_facts_this_run_holds():
    assessment = {"facts": [{"fact_id": "fact-04"}, {"fact_id": "fact-05"}], "case_restrictions": [
        {"kind": "movement", "fact_ids": ["fact-04", "fact-99"], "origin_ids": ["case_history"]},
        {"kind": "weight_bearing", "fact_ids": ["fact-77"], "origin_ids": ["case_history"]},
        "not a row",
    ]}
    assert accepted_case_restrictions(assessment) == [{"kind": "movement", "fact_ids": ["fact-04"]}]
    assert accepted_case_restrictions({"facts": []}) == []


def test_the_restriction_is_bound_only_by_a_binding_alert_grounded_in_its_facts():
    rows = [{"kind": "movement", "fact_ids": ["fact-04"]}, {"kind": "weight_bearing", "fact_ids": ["fact-05"]}]
    plan = {"safety_alerts": [
        {"alert": "Hold", "detail": "x"},
        HIP_ALERT,
        {"alert": "Weight bearing as tolerated.", "detail": "y"},  # cites fact-05 but does not bind
    ]}
    provenance = [
        {"claim_path": "safety_alerts.1", "patient_fact_ids": ["fact-04"]},
        {"claim_path": "safety_alerts.2", "patient_fact_ids": ["fact-05"]},
    ]
    record = restriction_record(rows, plan, provenance)
    assert record == [
        {"kind": "movement", "fact_ids": ["fact-04"], "state": BOUND, "alert_path": "safety_alerts.1"},
        {"kind": "weight_bearing", "fact_ids": ["fact-05"], "state": NOT_BOUND, "alert_path": None},
    ]
    finding = not_bound_finding(record, [{"fact_id": "fact-05", "source_quote": "Full weight bearing as tolerated."}])
    assert finding["kind"] == CASE_RESTRICTION_NOT_BOUND and finding["outcome"] == "DOCTOR_ATTENTION"
    assert finding["paths"] == ["fact-05"]
    assert finding["subjects"]["fact-05"] == {"text": "Full weight bearing as tolerated.", "source": "case"}
    assert not_bound_finding(record[:1]) is None


def test_every_patient_card_states_the_binding_restriction_once():
    from app.features.plan_generation.application.patient_projection import patient_exercise_row, patient_preview

    assert binding_alert_texts({"safety_alerts": [{"alert": "a", "detail": "b"}, HIP_ALERT]}) == [HIP_TEXT]
    assert with_bound_restrictions("Stop if dizzy.", [HIP_TEXT]) == f"Stop if dizzy. {HIP_TEXT}"
    assert with_bound_restrictions(f"Stop if dizzy. {HIP_TEXT}", [HIP_TEXT]) == f"Stop if dizzy. {HIP_TEXT}"
    assert with_bound_restrictions("", []) == ""
    # The staging hip rows: standing and stairs had no hip precautions.
    exercises = [{"name": "Standing", "precautions": "Stop and sit with help if dizzy."},
                 {"name": "Stairs", "precautions": ""}]
    for index, exercise in enumerate(exercises):
        card = patient_exercise_row(exercise, phase_number=1, ex_index=index, exercise_id="x", video_url=None,
                                    thumbnail_url=None, video_source=None, bound_restrictions=[HIP_TEXT])
        assert HIP_TEXT in card["precautions"]
    preview = patient_preview(
        {"phases": [{"phase_number": 1, "exercises": exercises}], "safety_alerts": [HIP_ALERT]},
        media_for=lambda *a: (None, None, None), exercise_id_for=lambda *a: "x", active_medications=set())
    assert all(HIP_TEXT in card["precautions"] for card in preview["exercises"])
    # Without a binding alert nothing is added.
    plain = patient_exercise_row(exercises[1], phase_number=1, ex_index=0, exercise_id="x", video_url=None,
                                 thumbnail_url=None, video_source=None)
    assert plain["precautions"] is None


def test_the_contracts_carry_the_home():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
        GROUNDED_REHAB_PLAN_SCHEMA,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )
    from app.features.plan_generation.domain.entities import SafetyAlert

    item = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["case_restrictions"]["items"]
    assert item["required"] == ["kind", "fact_ids", "origin_ids"]
    assert "case_restrictions" not in PATIENT_CONTEXT_ASSESSMENT_SCHEMA["required"]
    alert = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["safety_alerts"]
    alert_props = alert["items"].get("properties") or {}
    if not alert_props and "$ref" in alert["items"]:
        defs = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"].get("$defs") or {}
        alert_props = defs[alert["items"]["$ref"].rsplit("/", 1)[-1]]["properties"]
    assert alert_props["binds_every_exercise"]["type"] == "boolean"
    assert "case_restrictions" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "binds_every_exercise true" in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    # The record omits the flag when false, so every other alert reads as before.
    assert SafetyAlert(alert="a", detail="b").model_dump() == {"alert": "a", "detail": "b"}
    assert SafetyAlert(**HIP_ALERT).model_dump()["binds_every_exercise"] is True


def _restricted(value, source):
    """Call 1 names the surgeon's precautions (harness fact-06) as case-wide."""
    value["case_restrictions"] = [{"kind": "movement", "fact_ids": ["fact-06"], "origin_ids": [source]}]


def _binding_alert(value, req, state):
    value["plan"]["safety_alerts"].append(dict(HIP_ALERT))
    value["statements"].append({
        "claim_path": "safety_alerts.1", "text": "The surgeon ordered posterior hip precautions for 6 weeks.",
        "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-06"}, "support_state": "SUPPORTED"})
    return value


def _verifier_cites_the_fact(value, req, state):
    for row in value.get("verdicts") or []:
        if row.get("claim_path") == "safety_alerts.1":
            row["source_ids"] = ["fact-06"]
    return value


def test_end_to_end_the_restriction_reaches_the_author_and_is_bound_by_its_alert():
    from app.features.plan_generation.application.patient_projection import patient_preview

    outcome, provider, repo, state, rows = h.run(
        "conbound", assess_edit=_restricted, author_edit=_binding_alert, verify_edit=_verifier_cites_the_fact)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert state["author_payload"]["case_restrictions"] == [{"kind": "movement", "fact_ids": ["fact-06"]}]
    assert outcome.case_restrictions == [
        {"kind": "movement", "fact_ids": ["fact-06"], "state": BOUND, "alert_path": "safety_alerts.1"}]
    assert outcome.artifact["case_restrictions"] == outcome.case_restrictions
    assert not [f for f in outcome.findings if f.get("kind") == CASE_RESTRICTION_NOT_BOUND]
    plan = outcome.artifact["plan"]
    assert plan["safety_alerts"][1]["binds_every_exercise"] is True
    preview = patient_preview(plan, media_for=lambda *a: (None, None, None), exercise_id_for=lambda *a: "x",
                              active_medications=set())
    assert preview["exercises"] and all(HIP_TEXT in card["precautions"] for card in preview["exercises"])
    assert len(rows) == 3


def test_end_to_end_a_restriction_no_alert_carries_is_named_to_the_doctor():
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import review_detail

    outcome, provider, repo, state, rows = h.run("conopen", assess_edit=_restricted)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.case_restrictions == [
        {"kind": "movement", "fact_ids": ["fact-06"], "state": NOT_BOUND, "alert_path": None}]
    for language in ("en", "ru", "uz", "uz-Cyrl"):
        row = next(r for r in c4_findings(outcome.findings, language) if r.code == "CASE_RESTRICTION_NOT_BOUND")
        assert row.claim_path == "fact-06" and row.outcome == "DOCTOR_ATTENTION"
        assert row.detail == review_detail("CASE_RESTRICTION_NOT_BOUND", language)


def test_end_to_end_without_case_restrictions_nothing_changes():
    outcome, provider, repo, state, rows = h.run("connone")
    assert outcome.artifact is not None
    assert outcome.case_restrictions == [] and "case_restrictions" not in state["author_payload"]
    assert all("binds_every_exercise" not in a for a in outcome.artifact["plan"]["safety_alerts"])


def test_the_doctor_read_keeps_the_records_the_staging_probes_read():
    """staging-probes/CON and PH read these from GET /plans/jobs/<id> (__meta.safety)."""
    from app.features.plan_generation.api.routes import _meta_for_doctor

    meta = {"safety": {
        "case_restrictions": [{"kind": "movement", "fact_ids": ["fact-04"], "state": BOUND,
                               "alert_path": "safety_alerts.3"}],
        "current_function_schedule": [{"need_id": "indoor_walking", "fact_ids": ["fact-11"], "first_phase": 2,
                                       "first_day": 15, "state": "deferred"}],
        "registry_targeting": {"need_decisions": []},
    }}
    read = _meta_for_doctor(meta)["safety"]
    assert read["case_restrictions"] == meta["safety"]["case_restrictions"]
    assert read["current_function_schedule"] == meta["safety"]["current_function_schedule"]
    assert "registry_targeting" not in read  # operator telemetry stays out, as before
