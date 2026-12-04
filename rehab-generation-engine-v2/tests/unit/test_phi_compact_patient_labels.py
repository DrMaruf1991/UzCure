"""Compact label punctuation must not reopen a known identifier boundary."""
import json

import pytest

from app.core.phi_deid import deidentify


@pytest.mark.parametrize("label", ["Patient", "Bemor", "Пациент", "Бемор"])
@pytest.mark.parametrize("separator", ["-", "–"])
@pytest.mark.parametrize("name", ["Jane Smith", "Иванов Иван"])
def test_compact_patient_label_redacts_named_value_and_discloses(label, separator, name):
    records = []
    source = f"Earlier entry; {label}{separator}{name}"
    result = deidentify(source, keep_dates=True, redactions=records)
    assert name not in result
    assert result == f"Earlier entry; {label}{separator}[NAME]"
    assert records == [{
        "reason": "ambiguous_patient_descriptor",
        "clinical_content_may_have_been_withheld": True,
    }]
    assert name not in json.dumps(records, ensure_ascii=False)


@pytest.mark.parametrize("source", [
    "Patient-reported pain 7/10 on stairs.",
    "The patient-related restriction remains in force.",
    "Bemor-aytishicha, yurishda og'riq bor.",
])
def test_lowercase_compound_continuation_remains_narrative(source):
    records = []
    assert deidentify(source, redactions=records) == source
    assert records == []


def test_preserved_compound_does_not_hide_a_later_inline_name():
    source = "Patient-reported pain 7/10. Earlier entry; Patient-Jane Smith"
    result = deidentify(source)
    assert result == "Patient-reported pain 7/10. Earlier entry; Patient-[NAME]"


@pytest.mark.parametrize("separator", ["-", "–"])
def test_compact_descriptor_keeps_demography_but_not_adjacent_name(separator):
    records = []
    result = deidentify(f"Bemor{separator}57 yoshli ayol; Jane Smith", redactions=records)
    assert "57 yoshli ayol" in result
    assert "Jane" not in result and "Smith" not in result
    assert records


def test_compact_name_cannot_reach_any_of_the_three_provider_calls(monkeypatch):
    from tests.bench import candidate_hooks
    from tests.unit.test_source_preparation_redaction_disclosure import _run, BASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, requests = _run(BASE + "\nPatient-Jane Smith\nBemor–Иванов Иван")
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    for request in requests:
        boundary = json.dumps([request.system, request.user_message], ensure_ascii=False)
        assert "Jane" not in boundary and "Иванов" not in boundary
        assert "source_preparation_redactions" in boundary
