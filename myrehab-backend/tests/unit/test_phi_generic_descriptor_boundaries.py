"""Privacy replacement must be disclosed even without an age/sex prefix."""
import json
import pytest
from app.core.phi_deid import deidentify


@pytest.mark.parametrize("source", [
    "Instructions given to patient: avoid hip flexion beyond 90 degrees for 6 weeks.",
    "Bemor: o'ng tizza og'rig'i, 3 hafta", "Пациент: ограничение нагрузки.",
    "Bemor: Jane Smith",
])
def test_no_demographic_span_never_silently_hides_possible_clinical_content(source):
    records = []
    result = deidentify(source, redactions=records)
    assert "[NAME]" in result
    assert records == [{"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True}]
    assert "Jane" not in json.dumps(records) + result


@pytest.mark.parametrize("source", [
    "Patient-reported pain 7/10 on stairs.",
    "The patient-related restriction remains in force.",
])
def test_hyphenated_narrative_compound_is_not_a_patient_name_label(source):
    records = []
    assert deidentify(source, redactions=records) == source
    assert records == []


@pytest.mark.parametrize("separator", [":", "—", " -", "- ", " - "])
def test_inline_labels_with_real_separators_still_redact_names(separator):
    assert "Jane" not in deidentify(f"Earlier entry; Bemor{separator}Jane Smith")


def test_no_span_disclosure_reaches_every_provider_call_and_doctor(monkeypatch):
    from tests.bench import candidate_hooks
    from tests.unit.test_source_preparation_redaction_disclosure import _run, BASE
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from app.features.plan_generation.api.routes import _clinical_result_view
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    source = BASE + "\nInstructions given to patient: avoid hip flexion beyond 90 degrees for 6 weeks."
    outcome, requests = _run(source)
    assert len(requests) == 3
    assert all("source_preparation_redactions" in json.dumps(request.system) for request in requests)
    doctor = _clinical_result_view(_outcome_to_result(to_generation_outcome(outcome, "en")))
    assert doctor["__meta"]["safety"]["source_preparation_notices"]
    assert not any(row["code"] == "SOURCE_PREPARATION_REDACTION" for row in doctor["findings"])
