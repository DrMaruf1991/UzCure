"""The worker binds quotes to their actual history or clinician addendum."""

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.llm_functions import (
    validate_assessed_fact_source_quotes,
)
from app.features.plan_generation.jobs.worker import (
    _candidate_case_text,
    _candidate_source_ids,
    _candidate_source_texts,
)


def _command(**changes):
    values = {
        "patient_id": 7,
        "clinic_id": 3,
        "doctor_id": 11,
        "patient_context_snapshot": None,
        "case_history_text": "Original history: right shoulder flexion 55 degrees.\n",
        "clinical_context_update": "Current clinician assessment: right shoulder flexion 70 degrees.\n",
        "context_resolution_parent_job_id": "held-parent-job",
        "planning_timeframe": "current",
        "planning_context_as_of": "2026-09-06",
        "document_id": None,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_reconciliation_retains_two_distinct_exact_sources():
    cmd = _command()
    texts = _candidate_source_texts(cmd)
    assert texts == {
        "case_history": cmd.case_history_text,
        "clinical_context_update": cmd.clinical_context_update,
    }
    assert texts["case_history"].endswith("\n")
    assert texts["clinical_context_update"].endswith("\n")
    combined = _candidate_case_text(cmd)
    assert cmd.case_history_text in combined
    assert cmd.clinical_context_update in combined
    assert "[source_id=clinical_context_update]" in combined
    assert "[source_id=clinical_context_update]" not in texts["clinical_context_update"]


@pytest.mark.parametrize("parent", [None, ""])
def test_an_addendum_without_a_parent_is_not_a_supplied_quote_source(parent):
    cmd = _command(context_resolution_parent_job_id=parent)
    assert _candidate_source_texts(cmd) == {"case_history": cmd.case_history_text}
    assert _candidate_case_text(cmd) == cmd.case_history_text
    # Metadata cannot claim a source which has no admitted source bytes.
    assert "clinical_context_update" not in _candidate_source_ids(cmd)


@pytest.mark.parametrize("update", [None, ""])
def test_a_parent_without_an_actual_update_does_not_create_a_source(update):
    cmd = _command(clinical_context_update=update)
    assert _candidate_source_texts(cmd) == {"case_history": cmd.case_history_text}
    assert _candidate_case_text(cmd) == cmd.case_history_text


def test_document_metadata_never_borrows_the_case_history_as_document_text():
    from app.features.plan_generation.jobs.worker import _documents_not_attached

    cmd = _command(document_id=42)
    # An older ID-only attachment never acquires the history's text and is
    # never re-read. NEVER-FAIL d31: it no longer fails the generation either;
    # it is left out and named to the doctor (CLINICAL_DOCUMENT_NOT_ATTACHED).
    assert "document:42" not in _candidate_source_ids(cmd)
    assert "document:42" not in _candidate_source_texts(cmd)
    assert "document:42" not in _candidate_case_text(cmd)
    assert _documents_not_attached(cmd) == (42,)


def test_real_addendum_quote_is_valid_only_under_its_own_source():
    cmd = _command()
    valid = {
        "source_id": "clinical_context_update",
        "source_quote": cmd.clinical_context_update,
    }
    texts = _candidate_source_texts(cmd)
    assert validate_assessed_fact_source_quotes([valid], texts) == []
    assert (
        validate_assessed_fact_source_quotes([{**valid, "source_id": "case_history"}], texts)[0][
            "code"
        ]
        == "SOURCE_QUOTE_MISMATCH"
    )
    assert (
        validate_assessed_fact_source_quotes(
            [{"source_id": "clinical_context_update", "source_quote": cmd.case_history_text}],
            texts,
        )[0]["code"]
        == "SOURCE_QUOTE_MISMATCH"
    )


def test_no_parent_prevents_quote_validation_from_attesting_a_stray_update():
    cmd = _command(context_resolution_parent_job_id=None)
    assert (
        validate_assessed_fact_source_quotes(
            [{"source_id": "clinical_context_update", "source_quote": cmd.clinical_context_update}],
            _candidate_source_texts(cmd),
        )[0]["code"]
        == "SOURCE_QUOTE_UNKNOWN_SOURCE"
    )


def test_empty_history_does_not_invent_source_text():
    cmd = _command(case_history_text=None, clinical_context_update=None)
    assert _candidate_source_texts(cmd) == {"case_history": ""}
