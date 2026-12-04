"""Patient notices state what happened; they never carry an emergency-call instruction.

Owner decision 2026-10-08 ("Remove all"): the "call 103" sentences in
`severe_symptom_alert`, `emergency_alert` and `escalation_needed` are removed.
Emergency instructions are clinical safety content; UzCure hardcodes none
(docs/UNIVERSAL-EVIDENCE-GENERATION.md). The factual statement each notice
makes -- the doctor was notified / the symptoms need medical attention -- stays,
in all four languages.

Rendered through `render()`, the function every reader uses, so a text kept in
another block or reintroduced in one locale is seen exactly as a patient would.
"""
import re

import pytest

from app.services.notification_templates import TEMPLATES, render

LANGS = ("en", "ru", "uz", "uz-Cyrl")

# Any emergency-dispatch number, or the instruction to call/dial one, in the four languages.
EMERGENCY_CALL = re.compile(
    r"(?i)(?<!\d)(?:103|112|911|999)(?!\d)"
    r"|\bcall\b|\bdial\b|звон|вызов|скор(?:ая|ую|ой)\s+помощ"
    r"|qo['ʻ’`]?ng['ʻ’`]?iroq|tez\s+yordam|қўнғироқ|тез\s+ёрдам"
)

# What each emitter actually knows when the notice is written (auditor CHANGES_REQUIRED on 9eb9fb3):
#   severe_symptom_alert  patient_symptoms.py writes it after requesting a doctor notice it does not check, so only
#                         "the report was recorded" is known;
#   emergency_alert       renders legacy patient_emergency rows only: the alert was recorded;
#   escalation_needed     has no live emitter (feedback_processing.py needs_immediate_attention is always False);
#                         legacy rows: the report was recorded. "Your symptoms need medical attention" was a
#                         clinical assertion with no judgement behind it.
FACTUAL = {
    "severe_symptom_alert": {
        "title": {"en": "Your report was received", "ru": "Ваше сообщение получено",
                  "uz": "Xabaringiz qabul qilindi", "uz-Cyrl": "Хабарингиз қабул қилинди"},
        "body": {"en": "Your report was recorded.", "ru": "Ваше сообщение записано.",
                 "uz": "Xabaringiz qayd etildi.", "uz-Cyrl": "Хабарингиз қайд этилди."},
    },
    "emergency_alert": {
        "title": {"en": "Emergency alert recorded", "ru": "Экстренное обращение записано",
                  "uz": "Shoshilinch murojaat qayd etildi", "uz-Cyrl": "Шошилинч мурожаат қайд этилди"},
        "body": {"en": "Your emergency alert was recorded.", "ru": "Ваше экстренное обращение записано.",
                 "uz": "Shoshilinch murojaatingiz qayd etildi.", "uz-Cyrl": "Шошилинч мурожаатингиз қайд этилди."},
    },
    "escalation_needed": {
        "title": {"en": "Please contact your doctor", "ru": "Свяжитесь с доктором",
                  "uz": "Shifokor bilan bogʻlaning", "uz-Cyrl": "Шифокор билан боғланинг"},
        "body": {"en": "Your report was recorded.", "ru": "Ваше сообщение записано.",
                 "uz": "Xabaringiz qayd etildi.", "uz-Cyrl": "Хабарингиз қайд этилди."},
    },
}


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("key", sorted(FACTUAL))
def test_the_notice_states_only_what_the_system_did(key, lang):
    title, body = render(key, lang, {})
    assert (title, body) == (FACTUAL[key]["title"][lang], FACTUAL[key]["body"][lang])
    assert not EMERGENCY_CALL.search(title + " " + body), (title, body)


@pytest.mark.parametrize("lang", LANGS)
def test_no_notice_template_tells_anyone_to_call_an_emergency_number(lang):
    offenders = []
    for key, block in TEMPLATES.items():
        for part in ("title", "body"):
            text = (block.get(part) or {}).get(lang) or ""
            if re.search(r"(?<!\d)(?:103|112|911|999)(?!\d)", text):
                offenders.append(f"{key}.{part}[{lang}]: {text}")
    assert offenders == []


def test_the_detector_sees_every_form_it_removed():
    for text in (
        "If it feels serious, call 103.",
        "Если он серьёзный — звоните 103.",
        "Agar jiddiy boʻlsa, 103 ga qoʻngʻiroq qiling.",
        "Агар жиддий бўлса, 103 га қўнғироқ қилинг.",
        "Call emergency services if this is urgent.",
        "вызовите скорую помощь",
    ):
        assert EMERGENCY_CALL.search(text), text
