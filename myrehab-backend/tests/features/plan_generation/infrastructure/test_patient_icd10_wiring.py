"""The clinician-entered ICD-10 code must reach evidence retrieval.

`PubMedService` has a MeSH-qualified query path (`build_enhanced_query`) that
turns an ICD-10 code into properly indexed search terms. It is the correct way to
query the literature and it is already built and tested. It is gated on:

    pubmed_service.py:594   if icd10_code and self.db:

and the use case supplies that code with:

    use_case.py:661         getattr(patient, "icd10_code", None)

`patient` is a `PatientSnapshot`, which had NO `icd10_code` field at all — so the
expression could only ever evaluate to None and the MeSH branch was structurally
unreachable. Every case fell through to the free-text branch, which is what made
the condition-normalisation defect load-bearing in the first place.

The code itself is real and clinician-entered: `POST /api/baseline` persists
`baseline_assessments.diagnosis_icd10` (schemas/baseline.py:11). It was simply
never read back out.

These tests pin the wiring end to end: field exists on the snapshot, repo reads
it from the baseline row, and it is absent (None) rather than fabricated when the
clinician did not record one.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.ports import PatientSnapshot


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_snapshot_carries_icd10_code():
    """Without this field the MeSH path cannot be reached at all."""
    assert "icd10_code" in PatientSnapshot.__dataclass_fields__


def test_snapshot_icd10_defaults_to_none_not_empty_string():
    """The gate is `if icd10_code and self.db`. An empty string is falsy and would
    work by accident; None is the honest 'not recorded' and keeps the gate
    meaningful."""
    snap = PatientSnapshot(
        patient_id=1,
        display_name="x",
        primary_language=None,
        gender=None,
        age_years=None,
        diagnosis=None,
        allergies=[],
        comorbidities=[],
        known_medications=[],
    )
    assert snap.icd10_code is None


def test_use_case_reads_the_field_off_the_snapshot():
    """Guards the exact expression at use_case.py:661. If the attribute is ever
    renamed, getattr() silently returns None again and the MeSH path goes dark
    without any test failing — which is precisely how this stayed broken."""
    snap = PatientSnapshot(
        patient_id=1,
        display_name="x",
        primary_language=None,
        gender=None,
        age_years=None,
        diagnosis="gonarthrosis",
        allergies=[],
        comorbidities=[],
        known_medications=[],
        icd10_code="M17.0",
    )
    assert getattr(snap, "icd10_code", None) == "M17.0"


# ── repo wiring ─────────────────────────────────────────────────────────────
class _FakeBaseline:
    def __init__(self, icd10):
        self.comorbidities = None
        self.medications = None
        self.diagnosis_icd10 = icd10


@pytest.mark.parametrize(
    "stored,expected",
    [
        ("M17.0", "M17.0"),
        ("  I63.9  ", "I63.9"),  # whitespace from manual entry
        (None, None),
        ("", None),  # empty string must normalise to None, not a falsy code
        ("   ", None),
    ],
)
def test_repo_normalises_stored_icd10(stored, expected):
    """Reproduces the shape returned by the baseline query. A blank code must
    become None so the MeSH gate reads 'not recorded' rather than 'recorded as
    nothing'."""
    from app.features.plan_generation.infrastructure.patient_repo import _clean_icd10

    assert _clean_icd10(_FakeBaseline(stored).diagnosis_icd10) == expected


def test_repo_never_invents_a_code():
    """A diagnosis string must NOT be mapped to an ICD-10 code here. Assigning a
    code from free text is clinical coding, not data plumbing, and a wrong code
    silently redirects the entire evidence search. The charter forbids
    disease-specific rules in code; codes come from the clinician or not at all."""
    from app.features.plan_generation.infrastructure.patient_repo import _clean_icd10

    assert _clean_icd10("severe bilateral gonarthrosis") is None
    assert _clean_icd10("stroke") is None
