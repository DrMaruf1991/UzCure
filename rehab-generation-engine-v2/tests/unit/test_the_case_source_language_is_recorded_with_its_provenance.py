"""REQUIREMENT 2 (owner, 2026-10-09): the case history is kept verbatim with its
source language and provenance. Before this, nothing recorded the language a
case was written in: the staging uz-Cyrl job 05d9d0e9 carried no language for its
source anywhere in its result (probe: mlarch-evidence/probe_one.py output).

ASSESS states each source's language in the same call that reads the case (no
call is added); the server keeps the whole-script fact it observes by Unicode
range and records whether the declaration agrees with it.
"""
from app.features.plan_generation.application.assessment_source_contract import assessment_schema
from app.features.plan_generation.application.case_language import case_input_provenance
from app.features.plan_generation.application.llm_functions import ASSESS_PATIENT_CONTEXT_PROMPT

CYRL = "67 ёшли аёл бемор. Ўнг тизза бўғимида оғриқ йўқ; чап тиззада 4/10."
LATN = "67 yoshli ayol bemor. O'ng tizzada og'riq yo'q; chap tizzada 4/10."
RU = "Пациентка 67 лет. Боли в правом колене нет; левое колено 4/10."
EN = "67-year-old woman. No pain in the right knee; left knee 4/10."


def test_assess_is_asked_for_each_sources_language_and_an_english_normalization():
    schema = assessment_schema(("case_history",))
    item = schema["properties"]["source_languages"]["items"]
    assert item["properties"]["source_id"]["enum"] == ["case_history"]
    assert item["properties"]["language"]["enum"] == ["en", "ru", "uz", "uz-cyrl", "mixed", "other"]
    assert "source_languages" in ASSESS_PATIENT_CONTEXT_PROMPT
    assert "never required to write English" in ASSESS_PATIENT_CONTEXT_PROMPT


def test_each_language_is_recorded_with_its_observed_script_and_digest():
    sources = {"a": CYRL, "b": LATN, "c": RU, "d": EN}
    declared = [{"source_id": "a", "language": "uz-cyrl"}, {"source_id": "b", "language": "uz"},
                {"source_id": "c", "language": "ru"}, {"source_id": "d", "language": "en"}]
    recorded = case_input_provenance(declared, sources)["sources"]
    assert {k: (v["language"], v["observed_script"], v["script_agrees"]) for k, v in recorded.items()} == {
        "a": ("uz-cyrl", "cyrillic", True), "b": ("uz", "latin", True),
        "c": ("ru", "cyrillic", True), "d": ("en", "latin", True)}
    assert recorded["a"]["characters"] == len(CYRL) and len(recorded["a"]["sha256"]) == 64


def test_a_declaration_the_script_contradicts_is_kept_and_marked_never_trusted_silently():
    recorded = case_input_provenance([{"source_id": "a", "language": "en"}], {"a": CYRL})["sources"]["a"]
    assert recorded["language"] == "en" and recorded["script_agrees"] is False


def test_an_invented_source_id_or_language_is_not_recorded():
    recorded = case_input_provenance([{"source_id": "zzz", "language": "ru"}, {"source_id": "a", "language": "fr"}],
                                     {"a": RU})["sources"]
    assert set(recorded) == {"a"} and recorded["a"]["language"] is None
