"""A patient-label line the de-identifier cannot split is resolved before dispatch.

Synthetic cases only. They do not describe what any staging job withheld; that
content is unknown by design.

Regression cases from the independent audit of backend commit 935dcd82, which
tried to separate names from clinical words by letter case:
  "Patient: john smith, knee pain for 3 weeks."  -> released "john smith"
  "Patient: ALISHER has knee pain."               -> released "ALISHER"
  "Patient: 64-year-old man, taking Apixaban 5 mg twice daily." -> withheld "Apixaban"
Letter case does not separate names from clinical words, so nothing here tries.
Undecided, the value is withheld whole (privacy as before) and the line is
reported so admission asks the doctor. The doctor either confirms the exact
line holds no identifier (it is then sent as written) or accepts generating
without it. Each decision is bound to the line's exact text.
"""
import json

import pytest

from app.core import phi_deid
from app.core.phi_deid import ambiguous_patient_label_lines, deidentify
from app.features.plan_generation.domain.patient_label_ambiguity import (
    KEY,
    PatientLabelAmbiguous,
    ambiguous_label_keys,
    line_digest,
    release_predicate,
    require_resolved,
    unresolved_label_keys,
)

WITHHELD = [{"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True}]

AUDIT_CASES = [
    ("Patient: john smith, knee pain for 3 weeks.", "Patient: [NAME]", ["john", "smith"]),
    ("Patient: ALISHER has knee pain.", "Patient: [NAME]", ["ALISHER"]),
    ("Patient: 64-year-old man, taking Apixaban 5 mg twice daily.", "Patient: 64-year-old man [NAME]", []),
]


def _key(source, line, text):
    return f"{source}#{line}#{line_digest(text)}"


@pytest.mark.parametrize("source,expected,names", AUDIT_CASES)
def test_undecided_audit_regressions_keep_privacy_exactly_as_before(source, expected, names):
    records = []
    result = deidentify(source, keep_dates=True, redactions=records)
    assert result == expected
    assert records == WITHHELD
    for name in names:
        assert name not in result and name not in json.dumps(records)


@pytest.mark.parametrize("source,_expected,_names", AUDIT_CASES)
def test_audit_regressions_are_named_for_the_doctor_before_dispatch(source, _expected, _names):
    assert ambiguous_patient_label_lines(source) == [1]
    with pytest.raises(PatientLabelAmbiguous) as refused:
        require_resolved({"case_history": source}, [])
    key = _key("case_history", 1, source)
    assert refused.value.keys == [key]
    assert refused.value.locations() == [{"source_id": "case_history", "line": 1, "key": key}]
    # Nothing of the line travels in the refusal: source, number, keyed digest.
    assert KEY.fullmatch(key)
    for word in ("john", "ALISHER", "knee", "Apixaban"):
        assert word not in str(refused.value) and word not in key


def test_a_released_line_is_sent_as_written_with_every_clinical_fact():
    line = "Patient: 64-year-old man, taking Apixaban 5 mg twice daily since 2026-09-14."
    release = release_predicate([_key("case_history", 1, line)])
    records = []
    assert deidentify(line, keep_dates=True, redactions=records, release_label_line=release) == line
    assert records == []


def test_identifier_passes_still_apply_to_a_released_line():
    line = "Patient: 64-year-old man, taking Apixaban 5 mg, phone +998 90 123 45 67, jane@example.com"
    release = release_predicate([_key("case_history", 1, line)])
    result = deidentify(line, keep_dates=True, release_label_line=release)
    assert "taking Apixaban 5 mg" in result
    assert "998 90 123 45 67" not in result and "jane@example.com" not in result


@pytest.mark.parametrize("decision", ["withhold", "release"])
def test_a_decision_does_not_survive_changed_text_at_the_same_source_and_line(decision):
    original = "Patient: 64-year-old man, taking Apixaban 5 mg twice daily."
    changed = "Patient: john smith, taking Apixaban 5 mg twice daily."
    key = _key("case_history", 1, original)
    kwargs = {"withhold": [key]} if decision == "withhold" else {"withhold": [], "release": [key]}
    assert require_resolved({"case_history": original}, **kwargs)
    with pytest.raises(PatientLabelAmbiguous) as refused:
        require_resolved({"case_history": changed}, **kwargs)
    assert refused.value.keys == [_key("case_history", 1, changed)] != [key]
    assert unresolved_label_keys({"case_history": changed}, **kwargs) == [_key("case_history", 1, changed)]


def test_a_release_for_one_text_does_not_release_edited_text():
    original = "Patient: 64-year-old man, taking Apixaban 5 mg."
    release = release_predicate([_key("case_history", 1, original)])
    edited = "Patient: john smith, taking Apixaban 5 mg."
    records = []
    assert deidentify(edited, keep_dates=True, redactions=records, release_label_line=release) == "Patient: [NAME]"
    assert records == WITHHELD


def test_each_line_needs_exactly_one_consistent_decision():
    text = "Patient: john smith, knee pain.\nBemor: Dilnoza Karimova"
    one, two = ambiguous_label_keys({"case_history": text})
    sources = {"case_history": text}
    assert require_resolved(sources, [one], [two]) == ([one], [two])
    for withhold, release in (([one], []), ([one, two], [two]), ([], [])):
        with pytest.raises(PatientLabelAmbiguous):
            require_resolved(sources, withhold, release)


def test_identical_text_cannot_be_released_in_one_place_and_withheld_in_another():
    line = "Patient: 64-year-old man, taking Apixaban 5 mg."
    sources = {"case_history": line, "document:12": "Summary\n" + line}
    case_key, doc_key = sorted(ambiguous_label_keys(sources))
    with pytest.raises(PatientLabelAmbiguous):
        require_resolved(sources, [doc_key], [case_key])
    assert require_resolved(sources, [], [case_key, doc_key]) == ([], sorted([case_key, doc_key]))


def test_a_decision_for_a_line_that_is_not_detected_is_refused():
    sources = {"case_history": "Patient: john smith, knee pain."}
    detected = ambiguous_label_keys(sources)
    with pytest.raises(PatientLabelAmbiguous):
        require_resolved(sources, detected + [_key("document:12", 9, "Patient: other")])


def test_with_nothing_detected_a_decision_changes_nothing():
    assert require_resolved({"case_history": "Knee pain for 3 weeks."}, [_key("case_history", 1, "x")]) == ([], [])


@pytest.mark.parametrize("restated", [
    "64-year-old man, taking Apixaban 5 mg twice daily.",
    "His knee pain began 3 weeks ago.",
    "58 yoshli ayol, insultdan keyin chap qo'l zaif, metformin 1000 mg kuniga 2 marta.",
    "58 ёшли аёл, инсультдан кейин чап қўл заиф, метформин 1000 мг кунига 2 марта.",
    "Мужчина 70 лет, перенёс инсульт 03.08.2026, варфарин 5 мг вечером, МНО 2,5.",
])
def test_a_line_without_a_patient_label_reaches_the_model_unchanged(restated):
    records = []
    assert deidentify(restated, keep_dates=True, redactions=records) == restated
    assert records == []
    assert ambiguous_patient_label_lines(restated) == []


@pytest.mark.parametrize("text,lines", [
    ("History reviewed.\nPatient: john smith, knee pain.\nBP 150/95.", [2]),
    ("Bemor: Dilnoza Karimova, metformin 1000 mg.\nYurganda og'riq.\nBemor: 58 yoshli ayol.", [1]),
    ("Бемор: Дилноза Каримова.\nМетформин 1000 мг.", [1]),
    ("Анамнез.\nПациент: Иванов И.И., варфарин 5 мг.\nПациент - перенёс инсульт.", [2, 3]),
    ("Earlier entry; Patient-Jane Smith, on apixaban 5 mg", [1]),
    ("Instructions given to patient: avoid hip flexion beyond 90 degrees.", [1]),
])
def test_line_numbers_cover_inline_compact_and_multiline_labels(text, lines):
    assert ambiguous_patient_label_lines(text) == lines


@pytest.mark.parametrize("text", [
    "Patient-reported pain 7/10 on stairs.",
    "The patient-related restriction remains in force.",
    "Bemor-aytishicha, yurishda og'riq bor.",
    "Bemor: 57 yoshli ayol.",
    "Пациент: мужчина 70 лет.",
    "Patient: 63-year-old man.",
    "",
])
def test_nothing_is_reported_where_nothing_would_be_withheld(text):
    assert ambiguous_patient_label_lines(text) == []
    records = []
    deidentify(text, keep_dates=True, redactions=records)
    assert records == []


def test_detection_and_redaction_agree_on_every_line():
    text = "\n".join(source for source, _, _ in AUDIT_CASES) + "\nBemor: 57 yoshli ayol.\nPatient-reported pain."
    flagged = ambiguous_patient_label_lines(text)
    for number, line in enumerate(text.split("\n"), start=1):
        records = []
        deidentify(line, keep_dates=True, redactions=records)
        assert (number in flagged) == bool(records), line


def test_a_preparation_failure_is_recorded_not_silent(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(phi_deid, "_redact_patient_descriptors", broken)
    records = []
    assert deidentify("Patient: Jane Smith, on apixaban 5 mg.", keep_dates=True, redactions=records) == "[REDACTED]"
    assert records == [{"reason": "source_preparation_failed", "clinical_content_may_have_been_withheld": True}]
