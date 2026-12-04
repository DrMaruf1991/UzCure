"""Tests for C-7: the drug-interaction warning must localize per patient.

Previously the warning title was hardcoded Uzbek ("Dorilaringiz bo'yicha
ehtiyot bo'ling"), so a Russian/English patient received a medication safety
warning they could not read. The fix routes it through the template registry
(template_key="drug_interaction_warning") so it renders in the patient's
language at read time, with the flagged drug names filled via {drugs}.
"""

from app.services.notification_templates import TEMPLATES, render


def test_drug_interaction_warning_template_exists_in_all_languages():
    entry = TEMPLATES.get("drug_interaction_warning")
    assert entry is not None, "drug_interaction_warning template missing"
    for field in ("title", "body"):
        for lang in ("en", "ru", "uz"):
            assert entry[field].get(lang), f"missing {field}.{lang}"


def test_drug_warning_renders_per_language_with_drug_names():
    params = {"drugs": "Warfarin + Aspirin; Metformin + Contrast"}

    en_title, en_body = render("drug_interaction_warning", "en", params)
    ru_title, ru_body = render("drug_interaction_warning", "ru", params)
    uz_title, uz_body = render("drug_interaction_warning", "uz", params)

    # Each language gets a distinct, localized title.
    assert en_title == "Be careful with your medications"
    assert ru_title == "Будьте осторожны с лекарствами"
    assert uz_title == "Dorilaringiz bo'yicha ehtiyot bo'ling"
    assert len({en_title, ru_title, uz_title}) == 3

    # The flagged drug names appear in every language's body.
    for body in (en_body, ru_body, uz_body):
        assert "Warfarin + Aspirin" in body
        assert "Metformin + Contrast" in body


def test_drug_warning_no_longer_hardcoded_in_routes():
    """Guard against regression: the deliver route must not hardcode the Uzbek
    title anymore — it must go through template_key."""
    import app.features.plan_generation.api.routes as routes_mod

    src = open(routes_mod.__file__, encoding="utf-8").read()
    assert 'title="Dorilaringiz' not in src, "hardcoded Uzbek title reintroduced"
    assert 'template_key="drug_interaction_warning"' in src
