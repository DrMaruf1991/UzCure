"""Clinical demographic statements are not patient names."""
import pytest
from app.core.phi_deid import deidentify


@pytest.mark.parametrize("body", [
    "57 yoshli ayol.", "26 yoshli erkak.", "34 ёшли эркак.", "45 ёшли аёл.",
    "63-year-old man.", "39 year old woman.", "39 лет, мужчина.", "45 лет, женщина.",
    "ayol, 57 yosh.", "57 yosh, ayol.", "аёл, 57 ёш.", "57 ёш, аёл.",
])
def test_generic_patient_label_preserves_age_and_sex(body):
    source = "Bemor: " + body
    assert deidentify(source, keep_dates=True) == source


@pytest.mark.parametrize("label,body", [
    ("Patient", "63-year-old man."), ("Пациент", "мужчина, 39 лет."),
    ("Пациентка", "женщина, 45 лет."), ("Бемор", "34 ёшли эркак."),
])
def test_supported_patient_labels_preserve_only_demographic_spans(label, body):
    assert deidentify(f"{label}: {body}") == f"{label}: {body}"
    assert "Jane" not in deidentify(f"{label}: Jane Smith")
    assert "Иванов" not in deidentify(f"{label}: Иванов Иван Иванович")


@pytest.mark.parametrize("source", [
    "Bemor: Jane Smith", "Bemor: Иванов Иван Иванович", "Bemor: Dilnoza Karimova",
    "Bemorning ismi: Dilnoza Karimova", "Patient name: Jane Smith",
    "Bemor: 57 yoshli ayol Jane Smith", "Name: 57 yoshli ayol Jane Smith",
])
def test_names_and_ambiguous_mixed_values_still_redacted(source):
    result = deidentify(source, keep_dates=True)
    assert "[NAME]" in result
    assert not any(name in result for name in ("Jane", "Smith", "Иванов", "Dilnoza", "Karimova"))


@pytest.mark.parametrize("keep_dates", [False, True])
def test_demographics_do_not_exempt_adjacent_identifiers(keep_dates):
    source = "Bemor: 57 yoshli ayol.\nName: Jane Smith\nEmail jane@example.com phone +998901234567"
    result = deidentify(source, keep_dates=keep_dates)
    assert "Bemor: 57 yoshli ayol." in result
    assert all(value not in result for value in ("Jane", "Smith", "jane@example.com", "998901234567"))


@pytest.mark.parametrize("tail", ["Jane Smith", "Bosh og'rig'i bor.", "Ismi: Jane Smith"])
def test_ambiguous_tail_is_withheld_and_disclosed_not_released(tail):
    redactions = []
    result = deidentify("Bemor: 57 yoshli ayol. " + tail, redactions=redactions)
    assert "57 yoshli ayol" in result
    assert tail not in result
    assert "Jane" not in result and "Smith" not in result
    assert redactions == [{"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True}]


@pytest.mark.parametrize("source", [
    "Bemor: Jane Smith, 57 yoshli ayol.", "Bemor: 57 yoshli ayol; Jane Smith",
    "Bemor: 57 yoshli ayol, Jane Smith",
])
def test_mixed_descriptor_preserves_demography_but_never_name(source):
    notices = []
    result = deidentify(source, redactions=notices)
    assert "57 yoshli ayol" in result
    assert "Jane" not in result and "Smith" not in result
    assert notices


def test_demographics_survive_all_three_provider_boundaries_without_names():
    import json
    from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, run_requests

    demographic = "Bemor: 57 yoshli ayol."
    source = demographic + "\n" + BASE + "\nName: Jane Smith"
    outcome, requests = run_requests(text=source)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    for request in requests.values():
        body = json.dumps(request, ensure_ascii=False)
        assert demographic in body
        assert "Jane" not in body and "Smith" not in body
