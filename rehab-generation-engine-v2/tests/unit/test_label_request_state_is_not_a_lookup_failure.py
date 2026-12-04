"""A missing question is not evidence that the requested label lookup failed."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.case_medicines import complete_label_questions
from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.review_localization import localized_review_result


@pytest.mark.parametrize("language,request_state", [
    ("en", "Not every required medicine question has a recorded regulatory-label request."),
    ("ru", "Не для каждого необходимого вопроса о лекарстве зарегистрирован запрос официальной инструкции."),
    ("uz", "Dori boʻyicha har bir zarur savol uchun rasmiy yoʻriqnoma soʻrovi qayd etilmagan."),
    ("uz-cyrl", "Дори бўйича ҳар бир зарур савол учун расмий йўриқнома сўрови қайд этилмаган."),
])
@pytest.mark.parametrize("asked,named", [
    ({"precautions": "medication_precautions"}, True),
    ({"interactions": "interactions"}, True),
    ({}, True),
    ({"precautions": "medication_precautions", "interactions": "interactions"}, False),
])
def test_missing_request_never_becomes_a_claim_that_all_label_retrieval_failed(language, request_state, asked, named):
    # Synthetic shape of live job 915b1c66: precautions requested and included,
    # interactions not requested. Other cases exercise the same state encoder.
    assessment = {"facts": [{"fact_id": "fact-01", "category": "medication", "presence": "present",
        "temporality": "current", "value": "Synthetic medicine", "medicine_names": ["metformin"] if named else []}]}
    planned = [{"query_id": key, "drugs": []} for key in asked]
    _, requests, raw = complete_label_questions(planned, asked, assessment)
    original = deepcopy(raw)
    assert len(raw) == 1 and raw[0]["decision_class"] == "record"
    emitted = c4_findings(raw, language)[0]
    # The emitter must describe request coverage; it cannot infer a failed HTTP
    # lookup, zero returned sections, or failure of another requested domain.
    assert emitted.detail.startswith(request_state)
    stored = {"output_language": language, "findings": [emitted.model_dump()],
              "__meta": {"artifact": {"medication_requests": requests}}}
    before = deepcopy(stored)
    public = localized_review_result(stored)
    assert public["findings"][0]["detail"] == emitted.detail
    assert public["findings"][0]["finding_id"] == emitted.finding_id
    assert public["findings"][0]["gate"] == emitted.gate
    assert public["findings"][0]["claim_path"] == "fact-01"
    assert public["findings"][0]["detail_language"] == language
    assert stored == before and raw == original


def test_complete_requests_do_not_emit_a_missing_request_record():
    facts = {"facts": [{"fact_id": "fact-01", "category": "medication", "presence": "present",
        "temporality": "current", "medicine_names": ["metformin"]}]}
    _, _, found = complete_label_questions([], {"i": "interactions", "p": "medication_precautions"}, facts)
    assert found == []
