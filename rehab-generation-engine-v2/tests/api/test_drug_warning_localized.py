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
    # Uzbek Latin oʻ is U+02BB (app.core.uzbek_orthography; v2-api-contract gap 4).
    assert uz_title == "Dorilaringiz boʻyicha ehtiyot boʻling"
    assert len({en_title, ru_title, uz_title}) == 3

    # The flagged drug names appear in every language's body.
    for body in (en_body, ru_body, uz_body):
        assert "Warfarin + Aspirin" in body
        assert "Metformin + Contrast" in body


def test_drug_warning_no_longer_hardcoded_in_routes():
    """Guard against regression: the delivery notice must not hardcode the
    Uzbek title — it goes through template_key. Since H2-2.4 the notice is
    staged by the plan writer inside the delivery transaction, not the route."""
    import app.features.plan_generation.api.routes as routes_mod
    import app.features.plan_generation.infrastructure.plan_writer as writer_mod

    for module in (routes_mod, writer_mod):
        src = open(module.__file__, encoding="utf-8").read()
        assert 'title="Dorilaringiz' not in src, "hardcoded Uzbek title reintroduced"
    writer_src = open(writer_mod.__file__, encoding="utf-8").read()
    assert 'template_key="drug_interaction_warning"' in writer_src
