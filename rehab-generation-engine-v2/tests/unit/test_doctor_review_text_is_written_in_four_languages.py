"""A-04 (Astra live audit of dcc2b56; Fable audit 6): the doctor-facing safety review and every required
disclosure were written in ONE language. Under the English master (clinical_master/1) the run's target is "en"
(candidate_pipeline sets it for every master run), the AUTHOR wire asked `localized_disclosures[].text` "in
target_language", so ru, uz and uz-Cyrl doctors read the acute safety review, the missing-fact disclosures and
the clarification requests in English. The safety review's prose travels as required disclosures
(candidate_pipeline: _required_context_disclosures += safety_review_disclosures), so one channel carries it all.

Invariant: on the English-master wire every disclosure text is written {en, ru, uz, uz_cyrl} in the same AUTHOR
call; the split keeps the English for the claim and hands the four texts to the same presentation pairs VERIFY
judges (no new call)."""
from app.features.plan_generation.application.llm_functions import (
    FOUR_LANGUAGE_KEYS,
    GROUNDED_REHAB_PLAN_SCHEMA,
    split_four_language_answer,
    with_four_language_texts,
)


def test_the_master_wire_asks_every_disclosure_in_four_languages():
    wire = with_four_language_texts(GROUNDED_REHAB_PLAN_SCHEMA)
    text = wire["properties"]["localized_disclosures"]["items"]["properties"]["text"]
    options = text.get("anyOf") or [text]
    four = [o for o in options if isinstance(o.get("properties"), dict)]
    assert four and set(four[0]["properties"]) == set(FOUR_LANGUAGE_KEYS), text


def test_the_split_keeps_the_english_claim_and_pairs_the_four_texts():
    four = {"en": "Allergies are not stated in the case.", "ru": "Аллергии в анамнезе не указаны.",
            "uz": "Allergiyalar anamnezda koʻrsatilmagan.", "uz_cyrl": "Аллергиялар анамнезда кўрсатилмаган."}
    answer = {"plan": {}, "statements": [], "localized_disclosures": [{"disclosure_id": "absence_x_0", "text": four}]}
    english, rows = split_four_language_answer(answer)
    assert english["localized_disclosures"] == [{"disclosure_id": "absence_x_0", "text": four["en"]}]
    assert four in rows
    assert answer["localized_disclosures"][0]["text"] is four  # never mutated


def test_a_legacy_single_string_disclosure_still_reads():
    answer = {"plan": {}, "statements": [], "localized_disclosures": [{"disclosure_id": "d", "text": "As written."}]}
    english, rows = split_four_language_answer(answer)
    assert english["localized_disclosures"] == [{"disclosure_id": "d", "text": "As written."}] and rows == []


# ── the pipeline: derived per language, judged in the same calls, never English in another language ──
import asyncio  # noqa: E402

from tests.bench import candidate_hooks  # noqa: E402
from tests.bench.schema_double import SchemaDrivenProvider  # noqa: E402
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: E402,F401 (fixture)


def _run(hooks, verify=None, language="ru"):  # noqa: F811
    provider = SchemaDrivenProvider(hooks={**hooks, **({"verify_complete_artifact": verify} if verify else {})})
    return asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language=language, source_ids=["src-1", "src-2"],
        presentation_contract_version="clinical_master/1",
    ))


def _disclosure_rows(outcome):
    return [r for r in outcome.disclosure_provenance if r.get("verification") == "verified"]


def test_every_review_language_is_ready_when_verify_confirms_it(hooks):  # noqa: F811
    outcome = _run(hooks)
    assert _disclosure_rows(outcome), "the case carries required disclosures"
    review = outcome.artifact["plan_presentations"]["review"]
    assert review["scope"] == "doctor_review"
    for lang in ("ru", "uz", "uz-cyrl"):
        row = review["languages"][lang]
        assert row["state"] == "READY", (lang, row["unverified_detail"][:2])
        assert set(row["text_by_disclosure"]) == {r["disclosure_id"] for r in _disclosure_rows(outcome)}


def test_a_disclosure_verify_refused_in_russian_closes_russian_review_and_blocks_release(hooks):  # noqa: F811
    refused = {}
    verifier_note = "This synthetic disclosure needs independent confirmation."

    def refuse_first_russian_disclosure(req, value):
        value = candidate_hooks.verify(req, value)
        import json as _json
        message = _json.loads(req.user_message or "{}")
        texts = (message.get("shared_context") or {}).get("presentation_texts") or []
        disclosures = {c.get("text") for c in message.get("claims") or []
                       if str(c.get("claim_path") or "").startswith("statements.disclosure_")}
        for row in value.get("presentation_fidelity") or []:
            english = next((t["en"] for t in texts if t.get("id") == row["id"]), None)
            if english and english in disclosures and not refused:
                row["ru"] = False
                refused["en"] = english
                value.setdefault("presentation_issues", []).append(
                    {"id": row["id"], "language": "ru", "issue": verifier_note})
        return value

    outcome = _run(hooks, refuse_first_russian_disclosure)
    review = outcome.artifact["plan_presentations"]["review"]["languages"]
    assert refused, "VERIFY received the disclosure texts to judge (A-04: they were filtered out before)"
    # Decision 2 (2026-10-16, plan_presentations.held_sentences): the one unconfirmed disclosure is HELD by name
    # and the Russian review is delivered with it marked; it was a closed language before (staging 1dfe435d).
    from app.features.plan_generation.application.plan_presentations import HELD_SENTENCES_REASON
    assert review["ru"]["state"] == "READY" and review["uz"]["state"] == "READY"
    assert review["ru"]["reason"] == HELD_SENTENCES_REASON
    held = review["ru"]["held_paths"]
    assert any(d["en"] == refused["en"] and d["problem"] == "semantic_fidelity_not_verified" for d in held.values())
    assert all(path.startswith("disclosure.") for path in held)
    assert review["ru"]["unverified_detail"] == []
    findings = [f for f in outcome.findings if f.get("kind") == "presentation_text_not_equivalent"
                and f.get("language") == "ru" and any(p.startswith("disclosure.") for p in f.get("paths") or [])]
    assert len(findings) == 1 and set(findings[0]["paths"]) == set(held)
    assert findings[0]["verifier_notes"] == [verifier_note]
    assert "language stays closed" not in findings[0]["detail"]
    import pytest
    from app.features.plan_generation.application.presentation_authority import require_requested_presentation
    from app.features.plan_generation.domain import JobNotApprovable

    with pytest.raises(JobNotApprovable) as blocked:
        require_requested_presentation({"__meta": {"artifact": outcome.artifact}})
    assert blocked.value.reason == "PRESENTATION_TEXT_HELD"
    assert blocked.value.details == {"language": "ru", "paths": sorted(held)}


def test_the_read_shows_each_language_or_nothing_never_english():
    from app.features.plan_generation.application.plan_presentations import project_review

    review = {"scope": "doctor_review", "languages": {
        "ru": {"state": "READY", "text_by_disclosure": {"d0": "Причина по-русски.", "d1": "Нет данных об аллергии."},
               "unverified_detail": []},
        "uz": {"state": "UNVERIFIED", "text_by_disclosure": {"d1": "Allergiya haqida maʼlumot yoʻq."},
               "unverified_detail": [{"path": "disclosure.d0"}]}}}
    provenance = [
        {"disclosure_id": "d0", "source_kind": "assessment_safety_review", "source_path": "reason",
         "source_text": "Reason in English.", "text": "Reason in English.", "verification": "verified"},
        {"disclosure_id": "d1", "source_kind": "assessment_missing_fact", "source_text": "Allergies are not stated.",
         "text": "Allergies are not stated.", "verification": "verified"}]

    def result():
        import copy
        return {"__meta": {"artifact": {"disclosure_provenance": copy.deepcopy(provenance),
                                        "safety_review": {"reason": "Reason in English.", "concerns": [],
                                                          "localization": {"target_language": "en"}}},
                           "safety": {"disclosure_provenance": copy.deepcopy(provenance)}}}

    ru = project_review(result(), review, "ru")["__meta"]
    assert ru["artifact"]["safety_review"]["reason"] == "Причина по-русски."
    assert ru["artifact"]["safety_review"]["localization"]["state"] == "READY"
    assert [r["text"] for r in ru["safety"]["disclosure_provenance"]] == ["Причина по-русски.", "Нет данных об аллергии."]
    uz = project_review(result(), review, "uz")["__meta"]
    assert uz["artifact"]["safety_review"]["reason"] is None                        # never the English reason
    assert uz["artifact"]["safety_review"]["localization"]["state"] == "NOT_READY"
    assert [r["text"] for r in uz["artifact"]["disclosure_provenance"]] == [None, "Allergiya haqida maʼlumot yoʻq."]
    legacy = project_review(result(), None, "uz-cyrl")["__meta"]                   # a job derived before the scope
    assert legacy["artifact"]["safety_review"]["reason"] is None
    assert all(r["text"] is None for r in legacy["artifact"]["disclosure_provenance"])
    assert project_review(result(), review, "en")["__meta"]["artifact"]["safety_review"]["reason"] == "Reason in English."


def test_a_language_whose_review_is_not_ready_is_not_released():
    from app.features.plan_generation.application import presentation_authority as pa

    calls = []
    original = pa.active_contract, pa.materialize_presentation
    pa.active_contract = lambda result: ({"revision": "r"}, {"master_revision": "r", "requested_language": "ru",
                                                            "review": result["review"]})
    pa.materialize_presentation = lambda master, row, expected_language: calls.append(expected_language)
    try:
        ready = {"languages": {l: {"state": "READY"} for l in ("ru", "uz", "uz-cyrl")}}
        assert pa.presentation_blocker({"review": ready}) is None
        # The requested language (ru here) is the approving doctor's: its review gates release.
        closed = {"languages": {**ready["languages"], "ru": {"state": "UNVERIFIED"}}}
        assert pa.presentation_blocker({"review": closed}) == {"language": "ru", "state": "UNVERIFIED", "scope": "doctor_review"}
        # Another language's review text is withheld at read (never English) but does not hold the release.
        other = {"languages": {**ready["languages"], "uz": {"state": "UNVERIFIED"}}}
        assert pa.presentation_blocker({"review": other}) is None
    finally:
        pa.active_contract, pa.materialize_presentation = original


# ── C5: the author's open requirements for the Doctor (missing_support, clarification_request) ──
def test_the_master_wire_asks_every_open_requirement_in_four_languages():
    wire = with_four_language_texts(GROUNDED_REHAB_PLAN_SCHEMA)
    props = wire["properties"]["statements"]["items"]["properties"]
    for leaf in (props["clarification_request"], props["missing_support"]["items"]):
        options = leaf.get("anyOf") or [leaf]
        four = [o for o in options if isinstance(o.get("properties"), dict)]
        assert four and set(four[0]["properties"]) == set(FOUR_LANGUAGE_KEYS), leaf


def test_the_split_keeps_each_requirement_in_english_and_pairs_its_four_texts():
    ask = {"en": "State the safe toilet setup.", "ru": "Укажите безопасное оборудование туалета.",
           "uz": "Xavfsiz hojatxona jihozlarini koʻrsating.", "uz_cyrl": "Хавфсиз ҳожатхона жиҳозларини кўрсатинг."}
    gap = {"en": "No dose source.", "ru": "Нет источника дозы.", "uz": "Doza manbasi yoʻq.", "uz_cyrl": "Доза манбаси йўқ."}
    answer = {"plan": {}, "statements": [{"claim_path": "phases.0", "missing_support": [gap], "clarification_request": ask},
                                         {"claim_path": "goals.0", "clarification_request": ""}]}
    english, rows = split_four_language_answer(answer)
    assert english["statements"][0]["missing_support"] == [gap["en"]]
    assert english["statements"][0]["clarification_request"] == ask["en"]
    assert english["statements"][1]["clarification_request"] == ""
    assert ask in rows and gap in rows


def test_an_open_requirement_is_read_in_the_reader_language_or_not_at_all():
    from app.features.plan_generation.application.plan_presentations import project_review

    review = {"languages": {"ru": {"state": "READY", "text_by_disclosure": {},
                                   "text_by_requirement": {"State the safe toilet setup.": "Укажите безопасное оборудование туалета."},
                                   "unverified_detail": []}}}
    result = {"__meta": {"artifact": {"doctor_review_proposals": {"phases.0.exercises.0": {"authored_constraints": [
        {"missing_support": ["No dose source."], "clarification_request": "State the safe toilet setup."}]}}}}}
    constraint = project_review(result, review, "ru")["__meta"]["artifact"]["doctor_review_proposals"][
        "phases.0.exercises.0"]["authored_constraints"][0]
    assert constraint["clarification_request"] == "Укажите безопасное оборудование туалета."
    assert constraint["missing_support"] == []          # not presented in Russian: never the English


# ── C7: a finding's subject is read from the body the reader is shown, never the English master ──
def test_a_finding_subject_follows_the_reader_language_or_stays_blank():
    from app.features.plan_generation.application.review_localization import localized_review_result

    finding = {"finding_id": "f1", "code": "EXERCISE_DOSE_AWAITING_DOCTOR", "claim_path": "phases.0.exercises.0",
               "subject": "Sit to stand", "subject_source": "plan", "outcome": "PROCEED"}
    need = {"finding_id": "f2", "code": "REGISTRY_GAP_LIBRARY_ROWS_FOUND", "claim_path": "need_decisions.need-01",
            "subject": "safe supervised transfers", "subject_source": "registry", "outcome": "DOCTOR_ATTENTION"}
    quote = {"finding_id": "f3", "code": "FACT_SOURCE_QUOTE_ALIGNED", "claim_path": "facts.0",
             "subject": "болит колено", "subject_source": "case", "outcome": "PROCEED"}
    ru_body = {"phases": [{"exercises": [{"name": "Вставание со стула"}]}], "findings": [finding, need, quote],
               "output_language": "ru"}
    out = {f["finding_id"]: f["subject"] for f in localized_review_result(ru_body, "ru")["findings"]}
    assert out["f2"] == "" and out["f3"] == "болит колено"
    assert out["f1"] in ("Вставание со стула", "")            # the presented Russian, never the English
    assert "Sit to stand" not in out.values() and "safe supervised transfers" not in out.values()
    en = {f["finding_id"]: f["subject"] for f in localized_review_result({**ru_body, "output_language": "en"}, "en")["findings"]}
    assert en["f1"] == "Sit to stand"                          # the English reader keeps the master's words


# ── C8: the author's gap reason and the similar library names in a registry-gap finding ──
def test_a_registry_gap_finding_reads_its_reason_and_names_in_the_reader_language():
    from app.features.plan_generation.application.review_localization import localized_review_result

    finding = {"finding_id": "g1", "code": "REGISTRY_GAP_EXERCISE_REVIEW", "claim_path": "phases.0.exercises.1",
               "outcome": "DOCTOR_ATTENTION", "problems": ["OFFERED_REGISTRY_ROW_SIMILAR"],
               "author_gap_reason": "The offered transfer row needs standing balance.",
               "similar_registry_names": ["Sit-to-Stand Transfer"],
               "similar_registry_names_by_language": {"en": ["Sit-to-Stand Transfer"], "ru": ["Пересаживание со стула"]}}
    body = {"phases": [{"exercises": [{}, {"registry_gap_reason": "Предложенному упражнению нужен баланс стоя."}]}],
            "findings": [dict(finding)], "output_language": "ru"}
    out = localized_review_result(body, "ru")["findings"][0]
    assert "The offered transfer row" not in str(out) and "Sit-to-Stand Transfer" not in str(out.get("detail"))
    uz = localized_review_result({**body, "phases": [{"exercises": [{}, {}]}], "output_language": "uz"}, "uz")["findings"][0]
    assert "The offered transfer row" not in str(uz.get("detail")) and "Sit-to-Stand" not in str(uz.get("detail"))


# ── Fable audit 7 blocking findings F1-F4, each pinned ──
def test_f1_the_read_contract_admits_the_review_scope_blocker():
    from app.features.plan_generation.api.review_schemas import PresentationDetails

    assert PresentationDetails.model_validate({"language": "ru", "state": "UNVERIFIED", "scope": "doctor_review"}).scope == "doctor_review"


def test_f2_a_plan_edit_keeps_the_review_scope():
    from app.features.plan_generation.application.plan_presentations import invalidate_presentations

    previous = {"requested_language": "ru", "master_revision": "r0", "presentations": {},
                "review": {"scope": "doctor_review", "languages": {"ru": {"state": "READY"}}}}
    master = {"revision": "r1", "plan": {}, "registry_text_bindings": {}}
    assert invalidate_presentations(master, previous, previous_master=master)["review"] == previous["review"]


def test_f3_a_job_without_the_review_scope_but_with_review_text_is_not_released():
    from app.features.plan_generation.application import presentation_authority as pa

    original = pa.active_contract, pa.materialize_presentation
    pa.active_contract = lambda result: ({"revision": "r"}, {"master_revision": "r", "requested_language": "ru"})
    pa.materialize_presentation = lambda master, row, expected_language: None
    try:
        legacy = {"__meta": {"artifact": {"disclosure_provenance": [{"disclosure_id": "d", "text": "Not stated."}]}}}
        assert pa.presentation_blocker(legacy) == {"language": "ru", "state": "MISSING", "scope": "doctor_review"}
        assert pa.presentation_blocker({"__meta": {"artifact": {}}}) is None
    finally:
        pa.active_contract, pa.materialize_presentation = original


def test_f4_an_invalid_view_never_shows_the_english_review():
    from app.features.plan_generation.application.presentation_authority import _invalid_public_view

    result = {"__meta": {"artifact": {"safety_review": {"reason": "English reason.", "concerns": []},
                                      "disclosure_provenance": [{"disclosure_id": "d", "text": "Not stated.",
                                                                 "verification": "verified"}]}}}
    projected, _ = _invalid_public_view(result, "ru")
    artifact = projected["__meta"]["artifact"]
    assert artifact["safety_review"]["reason"] is None and artifact["disclosure_provenance"][0]["text"] is None
