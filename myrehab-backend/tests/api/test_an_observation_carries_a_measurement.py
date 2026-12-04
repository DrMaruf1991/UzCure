"""A FHIR Observation carries the measurement its source row really holds.

Until 2026-10-09 the progress Observation's components read ``pain_score`` and
``compliance_rate`` from ``RehabProgress``, which has neither column, so
``getattr(r, field, None)`` returned None every time and every Observation this server
emitted observed nothing -- for every patient, in every clinic (the gate carried it as a
strict xfail, "DEFECT: RehabProgress carries neither pain_score nor compliance_rate").

Root: the component table named fields that do not exist on its source model. Fix: each
component names a RehabProgress column the application writes. The adherence the row
really stores is ``overall_adherence_percent`` (written by the complete-day and miss-day
endpoints). RehabProgress holds no pain reading (``avg_pain_last_7_days`` has no writer
in app/), so no pain component is emitted: a code on a value nobody records would be a
claim about nothing. Adherence stays uncoded (valid FHIR); its quantity carries UCUM.

The guard is both directions: every component field is a real column with a writer, and
the HTTP Observation carries the stored value (as a JSON number) when the row has one and
no ``component`` key when it does not.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints.fhir import LOINC_SYSTEM, UCUM_SYSTEM, _OBSERVATION_COMPONENTS

APP = Path(__file__).resolve().parents[2] / "app"


def test_components_are_declared():
    """Stated first: an empty table would make everything below vacuous."""
    assert [f for f, _ in _OBSERVATION_COMPONENTS] == ["overall_adherence_percent"]


def test_every_component_reads_a_column_the_source_model_has():
    from app.models.rehab_progress import RehabProgress

    columns = set(RehabProgress.__table__.columns.keys())
    missing = [f for f, _ in _OBSERVATION_COMPONENTS if f not in columns]
    assert not missing, f"the Observation builder reads {missing}, which RehabProgress does not have"


def test_every_component_reads_a_column_the_application_writes():
    """A real column nobody writes is the same defect one step later (avg_pain_last_7_days)."""
    sources = [p.read_text(encoding="utf-8") for p in APP.rglob("*.py") if "__pycache__" not in p.parts]
    for field, _ in _OBSERVATION_COMPONENTS:
        writer = re.compile(rf"\.{field}\s*=[^=]|\b{field}\s*=\s*[^=C]")
        writers = [s for s in sources if writer.search(s.replace(f"{field} = Column(", ""))]
        assert writers, f"nothing in app/ writes RehabProgress.{field}"


def test_every_quantity_carries_ucum_and_adherence_is_uncoded_rather_than_miscoded():
    spec = dict(_OBSERVATION_COMPONENTS)["overall_adherence_percent"]
    assert spec["ucum"] == "%" and spec["unit"] == "%"
    assert "coding" not in spec["code"], (
        "adherence gained a coding; if that was a deliberate terminology decision, record it"
    )
    assert spec["code"]["text"]


def test_the_ucum_system_url_is_the_canonical_one():
    assert UCUM_SYSTEM == "http://unitsofmeasure.org"
    assert LOINC_SYSTEM == "http://loinc.org"


@pytest.fixture()
def observe():
    from app.api.deps import get_current_user
    from app.api.deps.tenant import get_current_clinic_id, get_optional_current_user
    from app.api.endpoints import fhir

    def _call(rows):
        class _Query:
            def filter(self, *a, **k):
                return self

            def order_by(self, *a, **k):
                return self

            def limit(self, *a, **k):
                return self

            def all(self):
                return rows

        db = SimpleNamespace(query=lambda *a, **k: _Query())
        app = FastAPI()
        app.include_router(fhir.router, prefix="/api/fhir")
        user = SimpleNamespace(id=1, role="doctor", clinic_id=1)
        app.dependency_overrides[fhir.get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_optional_current_user] = lambda: user
        app.dependency_overrides[get_current_clinic_id] = lambda: 1
        original = (fhir.is_enabled, fhir._verify_patient_access)
        fhir.is_enabled = lambda *a, **k: True
        fhir._verify_patient_access = lambda *a, **k: None
        try:
            return TestClient(app).get("/api/fhir/Observation?patient=7")
        finally:
            fhir.is_enabled, fhir._verify_patient_access = original

    return _call


def test_the_observation_carries_the_stored_adherence(observe):
    from decimal import Decimal

    from app.models.rehab_progress import RehabProgress

    row = RehabProgress(id=3, patient_id=7, clinic_id=1, overall_adherence_percent=Decimal("66.67"))
    response = observe([row])
    assert response.status_code == 200, response.text
    body = response.json()
    resource = body.get("data", body)["entry"][0]["resource"]
    assert resource["component"] == [{
        "code": dict(_OBSERVATION_COMPONENTS)["overall_adherence_percent"]["code"],
        "valueQuantity": {"value": 66.67, "unit": "%", "system": UCUM_SYSTEM, "code": "%"},
    }]


def test_an_unrecorded_value_emits_no_component_rather_than_an_invented_one(observe):
    from app.models.rehab_progress import RehabProgress

    response = observe([RehabProgress(id=4, patient_id=7, clinic_id=1, overall_adherence_percent=None)])
    assert response.status_code == 200, response.text
    body = response.json()
    assert "component" not in body.get("data", body)["entry"][0]["resource"]
