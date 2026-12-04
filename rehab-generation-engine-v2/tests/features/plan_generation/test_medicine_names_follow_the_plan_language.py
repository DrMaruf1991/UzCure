"""A MEDICINE IS NAMED IN THE PLAN'S OWN LANGUAGE AND SCRIPT (2026-09-26).

Live proof, staging, the same Uzbek case generated twice as an Uzbek-Latin plan:
job 9e852289 scheduled "acetylsalicylic acid", "amlodipine", "losartan"; job
bc8a5e4d scheduled "Asetilsalitsil kislotasi", "Amlodipin", "Lozartan". The
author was told nothing about the `medication` field's language, while the prompt
listed "drug names" among the proper names to keep "as they are", so each run
chose. A medicine name is not a published title: it has a national spelling in
every one of the four languages, and that spelling is what the patient reads
and the pharmacy labels. Only a brand name stays as it is written.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    delivered_plan_schema,
)


def _medication_entry_properties() -> dict:
    schedule = delivered_plan_schema()["properties"]["medication_schedule"]
    return schedule["items"]["properties"]


def test_the_author_is_told_the_medicine_name_language_and_script() -> None:
    description = _medication_entry_properties()["medication"].get("description", "")
    assert "OUTPUT LANGUAGE AND SCRIPT" in description
    assert "Never an English name in a non-English plan" in description
    # A brand keeps its written form, so the rule is not read as "translate the
    # brand". No drug is named: a system-level example biases the choice
    # (test_every_layer_has_a_cacheable_static_prefix).
    assert "brand" in description.lower()


def test_drug_names_are_no_longer_declared_untranslatable() -> None:
    prompt = AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    untranslatable = prompt[prompt.index("Untranslatable proper names") :]
    untranslatable = untranslatable[: untranslatable.index("\n\n")]
    assert "drug names" not in untranslatable
    declared = delivered_plan_schema()["properties"]["untranslated_terms"]["description"]
    assert "drug names" not in declared
    assert "medicine" in prompt.lower() and "national spelling" in prompt
