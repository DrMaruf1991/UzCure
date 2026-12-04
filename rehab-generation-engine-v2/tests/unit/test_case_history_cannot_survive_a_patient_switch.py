"""A case history belongs to exactly one patient.

`doctor-plans-gate.tsx` held `history`, `gender`, `documentIds` and the
readiness verdict as plain component state with NO reset on a patient change.
Typing patient A's history, switching the search box to patient B, and pressing
Generate submitted A's case verbatim under `patient_id: B`.

The server cannot catch this. The text is free-form and arrives correctly scoped
to B, so every tenancy guard passes. `document_id` WAS caught server-side
(routes.py rejects a foreign-patient document with 422) — the case text, which
is the part that actually drives the plan, was not. The result is a clinically
wrong plan for a real patient with no error anywhere in the system.

Two details this pins, because a naive fix misses both:
  * the comparison must be against the last BOUND patient, not the last rendered
    value — clearing the box sets selectedId to null, so A -> (cleared) -> B
    would slip through a previous-value check while still carrying A's text;
  * a 2-character substring against a numeric id is not an identification, and
    the field must display what is actually bound.

This lightweight source barrier supplements the real Chrome patient-switch
regressions in composer-recorded-gender.spec.ts and rehab-input-refresh.spec.ts.
Recorded defaults are separate from Doctor overrides: switching patients must
clear the override, allowing only the newly selected patient record to prefill.
"""

from __future__ import annotations

import os
import pathlib
import re

import pytest

# The composer source this proof reads lives in the frontend repository. Like
# tests/api/test_frontend_route_contract.py: MYREHAB_FRONTEND_JS_DIR names the
# exact tree under test (the commit being released), else the sibling checkout;
# with neither, the proof is not run and says so instead of failing on a path.
_SRC_DIR = pathlib.Path(
    os.getenv("MYREHAB_FRONTEND_JS_DIR")
    or pathlib.Path(__file__).resolve().parents[3] / "myrehab-frontend" / "apps" / "web" / "src"
)
_GATE = _SRC_DIR / "components" / "doctor-plans-gate.tsx"

pytest_plugins: list[str] = []


def _src() -> str:
    if not _GATE.is_file():
        pytest.skip(f"frontend source not available at {_GATE}; set MYREHAB_FRONTEND_JS_DIR")
    return _GATE.read_text(encoding="utf-8")


def test_the_composer_clears_case_state_when_the_patient_changes():
    src = _src()
    assert "boundPatientRef" in src, (
        "no patient-binding guard: a case history typed for one patient can be "
        "submitted under another patient's id"
    )
    guard = re.search(r"useEffect\(\(\) => \{\s*if \(selectedId === null\) return;(.*?)\}, \[selectedId\]\)", src, re.S)
    assert guard, "the patient-binding guard must run on selectedId changes"
    assert "else clearForPatientChange();" in guard.group(1)
    reset = re.search(r"const clearForPatientChange = \(\) => \{(.*?)\n  \};", src, re.S)
    assert reset, "patient switch must invoke the complete case reset"
    assert re.search(r"const NO_DOCUMENTS: number\[\] = \[\];", src), "document reset must be empty"
    for cleared in ("setHistory('')", "setDocumentIds(NO_DOCUMENTS)", "setGender(null)", "setLanguage('')"):
        assert cleared in reset.group(1), f"patient change must clear {cleared}"


def test_record_default_cannot_reuse_another_patients_doctor_override():
    src = _src()
    assert "{ patientId: selectedId, value }" in src
    assert "genderOverride?.patientId === selectedId" in src
    assert "selected?.gender_as_recorded" in src


def test_the_guard_compares_against_the_last_bound_patient_not_the_last_value():
    """A -> (box cleared) -> B must still clear."""
    src = _src()
    guard = re.search(r"useEffect\(\(\) => \{(.*?)\}, \[selectedId\]\)", src, re.S)
    assert guard
    body = guard.group(1)
    assert "if (selectedId === null) return;" in body, (
        "a null selection must not advance the bound patient, or A -> cleared -> B "
        "carries A's history into B"
    )


def test_a_two_character_fragment_cannot_bind_a_patient():
    src = _src()
    assert "normalized.length >= 2)" not in src, (
        "two characters against a numeric patient id is not an identification"
    )
    assert "normalized.length >= 3" in src


def test_the_field_shows_the_patient_it_bound():
    """The box displayed the typed fragment while another patient was bound."""
    src = _src()
    block = re.search(r"if \(candidates\.length === 1(.*?)\} else setSelectedId\(null\);", src, re.S)
    assert block, "auto-select block not found"
    assert "setPatientQuery(patientLabel(" in block.group(1), (
        "on auto-select the field must be rewritten to the canonical label so "
        "what the doctor reads is what the server receives"
    )
