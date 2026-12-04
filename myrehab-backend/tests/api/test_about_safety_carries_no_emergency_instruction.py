"""The About & safety copy carries no emergency instruction and no symptom list.

Owner decision 2026-10-08 ("Remove all"). `emergency_body` (LIVE on preview,
about_safety.py sha256 1e9c118e) read "For chest pain, severe breathing
difficulty, fainting or sudden weakness, call emergency services immediately":
a hardcoded red-flag symptom list plus an emergency-call instruction, both
clinical safety content UzCure does not hardcode
(docs/UNIVERSAL-EVIDENCE-GENERATION.md). The factual disclaimer
(`emergency_title`: UzCure is not an emergency service) stays. COPY_VERSION
moves so a client can tell this revision from its bundled copy.

`_EMERGENCY_NUMBERS` (103 "Tez yordam", 112) was the same instruction as data: the
client renders it as numbers to dial. Removed too (auditor scope, "Remove all"); the
response keeps the `emergency.numbers` field, now an empty list, so the mobile
client's schema is unchanged.
"""
import re

from app.api.endpoints import about_safety

EMERGENCY_CALL = re.compile(
    r"(?i)(?<!\d)(?:103|112|911|999)(?!\d)|\bcall\b|\bdial\b|звон|вызов|скор(?:ая|ую|ой)\s+помощ"
    r"|qo['ʻ’`]?ng['ʻ’`]?iroq|tez\s+yordam(?!\s+xizmati\s+emas)|қўнғироқ"
)
SYMPTOMS = re.compile(r"(?i)chest pain|breathing|fainting|weakness|боль в груди|одышк|потер\w+ сознания|ko'krak og'rig'i|nafas")


def test_no_copy_entry_carries_an_emergency_instruction_or_a_symptom_list():
    offenders = [
        f"{key}[{lang}]: {text}"
        for key, block in about_safety._COPY.items()
        for lang, text in block.items()
        if EMERGENCY_CALL.search(text) or SYMPTOMS.search(text)
    ]
    assert offenders == []


def test_the_emergency_body_is_gone_and_the_factual_disclaimer_stays():
    assert "emergency_body" not in about_safety._COPY
    assert about_safety._COPY["emergency_title"]["en"] == "UzCure is not an emergency service"


def test_the_copy_revision_moved():
    assert about_safety.COPY_VERSION != "1.0"


def test_no_emergency_number_is_served():
    assert not hasattr(about_safety, "_EMERGENCY_NUMBERS")
    assert about_safety.EmergencyInfo(numbers=[]).numbers == []
