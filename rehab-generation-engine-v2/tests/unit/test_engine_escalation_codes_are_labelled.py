"""DC-1: the "plan needs your review" notice names the engine's escalation reasons in the reader's language.

The engine escalates a succeeded plan with `safety_section_awaiting_doctor` and `acute_activation_review`
(candidate_runner) and `plan_self_check_failed` (worker). `notification_templates._ESCALATION_CODE_LABELS`
had none of them, and an unlabelled code rendered as `code.replace("_", " ")`: live notification 759
read "1 acute activation review" -- in English, in a Russian or Uzbek notice.
"""
from __future__ import annotations

import re

import pytest

from app.features.plan_generation.application.candidate_runner import SAFETY_SECTION_FINDING
from app.services.notification_templates import render

ENGINE_CODES = (SAFETY_SECTION_FINDING, "acute_activation_review", "plan_self_check_failed")
LANGS = ("en", "ru", "uz", "uz-cyrl")


def _body(code: str, lang: str) -> str:
    codes = [{"code": code, "count": 2}]
    return render(
        "plan_requires_review", lang, {"job_id": "j", "patient_id": 1, "reason": code, "escalation_codes": codes}
    )[1]


@pytest.mark.parametrize("code", [*ENGINE_CODES, "a_code_nobody_labelled"])
@pytest.mark.parametrize("lang", LANGS)
def test_no_raw_code_reaches_the_notice(code, lang):
    body = _body(code, lang)
    assert code not in body and code.replace("_", " ") not in body, body


@pytest.mark.parametrize("code", [*ENGINE_CODES, "a_code_nobody_labelled"])
@pytest.mark.parametrize("lang", ("ru", "uz-cyrl"))
def test_a_cyrillic_notice_carries_no_latin_word(code, lang):
    body = _body(code, lang)
    assert not re.search(r"[A-Za-z]{2,}", body), body


@pytest.mark.parametrize("code", ENGINE_CODES)
def test_each_engine_code_reads_differently_in_each_language(code):
    assert len({_body(code, lang) for lang in LANGS}) == 4
