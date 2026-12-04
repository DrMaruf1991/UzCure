"""Captured assessment prose must not bypass existing author/verifier localization."""
import json
from copy import deepcopy
from pathlib import Path
from tests.bench import candidate_hooks
from tests.unit import test_october_policy_execution as october

CAPTURE=json.loads((Path(__file__).parents[1]/"fixtures/eede_safety_review_language.json").read_text(encoding="utf-8"))
ENGLISH=("New chest pressure at rest and breathlessness have persisted for 30 minutes and have not yet been assessed (case_history); Patient activation must therefore remain withheld until clinician assessment and clearance. The Doctor draft may be prepared; unknown medications, allergies, vital signs and partial weight-bearing parameters will be disclosed explicitly.")

def test_captured_wrong_language_reason_is_localized_verified_and_delivered_in_three_calls(monkeypatch):
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from app.features.plan_generation.api.routes import operator_free_result
    monkeypatch.setattr(candidate_hooks,"AUTHORED_STATEMENT_COUNT",12)
    monkeypatch.setattr(october,"CASE",CAPTURE["case"])
    seen=[]
    def assess(req,value):
        captured=deepcopy(CAPTURE["assessment"])
        # Exercise retrieval uses the disposable bench catalogue; clinical
        # assessment and its captured wrong-language reason stay unchanged.
        captured["registry_targeting"]=candidate_hooks.assess(req,value)["registry_targeting"]
        return captured
    def author(req,value):
        value=candidate_hooks.author(req,value)
        required=json.loads(req.user_message)["required_disclosures"]
        for source,row in zip(required,value["localized_disclosures"]):
            if source["source_text"]==CAPTURE["assessment"]["disposition_reason"]:row["text"]=ENGLISH
        return value
    def verify(req,value):
        payload=json.loads(req.user_message)
        # A localization claim names its source by disclosure_id; the complete
        # immutable source travels once, in shared_context.required_disclosures.
        sources={r["disclosure_id"]:r for r in payload["shared_context"]["required_disclosures"]}
        claims=[{**c,"disclosure_source":sources[c["disclosure_source"]["disclosure_id"]]} if c.get("disclosure_source") else c for c in payload["claims"]]
        seen.extend(c for c in claims if c.get("disclosure_source",{}).get("source_kind")=="assessment_safety_review")
        return candidate_hooks.verify(req,value)
    outcome,provider,_=october.run(hooks={"assess_patient_context":assess,"author_grounded_rehabilitation_plan":author,"verify_complete_artifact":verify})
    assert outcome.disposition=="PROCEED",outcome.failure
    assert outcome.artifact["safety_review"]["reason"]==ENGLISH
    assert len(outcome.logical_stages)==outcome.physical_calls==3
    assert not outcome.repair_used
    assert any(c["text"]==ENGLISH and c["disclosure_source"]["source_text"]==CAPTURE["assessment"]["disposition_reason"] for c in seen)
    review=outcome.artifact["safety_review"]
    assert review["activation_review_required"] is True and review["state"]=="ACUTE_ACTIVATION_REVIEW"
    assert review["concerns"][0]["supporting_evidence"][0]["source_quote"]==CAPTURE["assessment"]["acute_findings"][0]["hold_details"]["supporting_evidence"][0]["source_quote"]
    doctor=operator_free_result(_outcome_to_result(to_generation_outcome(outcome,"en")))
    assert doctor["__meta"]["artifact"]["safety_review"]["reason"]==ENGLISH


import pytest
from app.features.plan_generation.application.safety_review import build_safety_review
from app.features.plan_generation.application.safety_review_localization import safety_review_disclosures, localized_safety_review

@pytest.mark.parametrize("language,text",[("en","Review remains required."),("ru","Проверка по-прежнему необходима."),("uz","Ko‘rib chiqish hali ham talab etiladi."),("uz-cyrl","Кўриб чиқиш ҳали ҳам талаб этилади.")])
def test_all_narrative_leaves_localize_without_changing_authority_or_quotes(language,text):
    record={"state":"ACUTE_ACTIVATION_REVIEW","activation_review_required":True,
            "reason":"source reason","current_acute_status":"CURRENT_UNRESOLVED",
            "blocking_missing_facts":["source absence"],"contradictions":["source conflict"],
            "concerns":[{"rule_id":"opaque_identity","state":"UNCERTAIN","currency":"CURRENT_UNRESOLVED",
                         "source_ids":["case_history"],"concern":"source concern","urgency":"source urgency",
                         "required_action":"source action","reassessment_criteria":["source criterion"],
                         "missing_information":["source missing"],
                         "supporting_evidence":[{"source_id":"case_history","source_quote":"Exact quote 36 kg, NOT cleared."}]}]}
    sources=safety_review_disclosures(record)
    assert len(sources)==8
    rows=[{**s,"text":text,"verification":"verified"} for s in sources]
    actual=localized_safety_review(record,rows,language)
    assert {s["source_text"] for s in safety_review_disclosures(actual)}=={text}
    assert actual["state"]==record["state"] and actual["activation_review_required"] is True
    assert actual["current_acute_status"]==record["current_acute_status"]
    assert actual["concerns"][0]["source_ids"]==record["concerns"][0]["source_ids"]
    assert actual["concerns"][0]["supporting_evidence"]==record["concerns"][0]["supporting_evidence"]
    assert record["reason"]=="source reason"
    assert actual["localization"]=={"target_language":language,"verification":"verified","unverified_paths":[]}

@pytest.mark.parametrize("corruption",["source","path","duplicate","missing","authority","quote"])
def test_forged_translation_cannot_write_source_identity_authority_or_quotes(corruption):
    source={"reason":"Original", "state":"ACUTE_ACTIVATION_REVIEW","activation_review_required":True}
    rows=[{**s,"text":"Localized","verification":"verified"} for s in safety_review_disclosures(source)]
    if corruption=="source":rows[0]["source_text"]="Changed"
    elif corruption=="path":rows[0]["source_path"]="concerns.0.concern"
    elif corruption=="duplicate":rows.append(deepcopy(rows[0]))
    elif corruption=="missing":rows.clear()
    elif corruption=="authority":rows[0]["source_path"]="activation_review_required"
    else:rows[0]["source_path"]="concerns.0.supporting_evidence.0.source_quote"
    with pytest.raises(ValueError):localized_safety_review(source,rows,"en")

@pytest.mark.parametrize("verdict",["server_source_sentence","unsupported",None])
def test_unverified_translation_keeps_original_and_explicit_review_status(verdict):
    source={"reason":"Original", "state":"ACUTE_ACTIVATION_REVIEW","activation_review_required":True}
    rows=[{**s,"text":"Forged clearance","verification":verdict} for s in safety_review_disclosures(source)]
    actual=localized_safety_review(source,rows,"en")
    assert actual["reason"]=="Original" and actual["activation_review_required"] is True
    assert actual["localization"]["unverified_paths"]==["reason"]
    assert actual["localization"]["verification"]=="doctor_review_required"


def test_author_bound_source_preserves_language_before_any_uzbek_transliteration():
    assessment={"disposition_reason":"An English source, not an Uzbek sentence.","acute_findings":[],"data_quality":{},"proposed_disposition":"PROCEED","current_acute_status":"NONE"}
    actual=build_safety_review(assessment=assessment,gate_disposition="PROCEED",target_language="uz-cyrl",source_bound_localization=True)
    assert actual["reason"]==assessment["disposition_reason"]
    assert actual["script_converted"] is False
