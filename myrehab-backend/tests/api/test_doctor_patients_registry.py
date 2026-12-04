from types import SimpleNamespace

import pytest

from app.api.endpoints.doctor import patients as doctor_patients


@pytest.fixture(autouse=True)
def _no_attention_query(monkeypatch):
    # The fake session scripts the registry's own queries; the attention set
    # has real-database tests in tests/api/test_patients_list_needs_attention.py.
    monkeypatch.setattr(doctor_patients, "needs_attention_patient_ids", lambda *a, **k: set())


class _FakeQuery:
    def __init__(self, all_result=None, scalar_result=None):
        self._all_result = all_result if all_result is not None else []
        self._scalar_result = scalar_result

    def join(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._all_result

    def scalar(self):
        return self._scalar_result


class _FakeDB:
    def __init__(self, query_results):
        self._query_results = list(query_results)
        self._cursor = 0

    def query(self, *args, **kwargs):
        if self._cursor >= len(self._query_results):
            raise AssertionError("Unexpected extra query call")
        result = self._query_results[self._cursor]
        self._cursor += 1
        return result


def _doctor_user() -> SimpleNamespace:
    return SimpleNamespace(id=77, full_name="Dr. Debug", role="doctor")


def test_doctor_patients_registry_returns_zero_total_when_plan_status_filter_excludes_all():
    assigned_rows = [
        SimpleNamespace(patient_id=101),
        SimpleNamespace(patient_id=102),
        SimpleNamespace(patient_id=103),
    ]

    latest_plan_rows = [
        SimpleNamespace(patient_id=101, status="completed", diagnosis="Dx 1"),
        SimpleNamespace(patient_id=102, status="pending", diagnosis="Dx 2"),
        SimpleNamespace(patient_id=103, status="draft", diagnosis="Dx 3"),
    ]

    filtered_rows = [
        SimpleNamespace(patient_id=101, patient_name="A", patient_phone="+998", patient_diagnosis="Dx 1"),
        SimpleNamespace(patient_id=102, patient_name="B", patient_phone="+998", patient_diagnosis="Dx 2"),
        SimpleNamespace(patient_id=103, patient_name="C", patient_phone="+998", patient_diagnosis="Dx 3"),
    ]

    db = _FakeDB(
        [
            _FakeQuery(all_result=assigned_rows),
            _FakeQuery(all_result=latest_plan_rows),
            _FakeQuery(all_result=[]),  # progress rows
            _FakeQuery(all_result=[]),  # last activity rows
            _FakeQuery(all_result=filtered_rows),
        ]
    )

    response = doctor_patients.get_doctor_patients_registry(
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
        search=None,
        plan_status="active",  # excludes all rows above
        page=1,
        page_size=20,
    )

    assert response["patients"] == []
    assert response["pagination"]["total"] == 0
    assert response["metrics"]["total_patients"] == 0


def test_doctor_patients_registry_deduplicates_assignments_for_total_patients():
    assigned_rows = [
        SimpleNamespace(patient_id=201),
        SimpleNamespace(patient_id=201),  # duplicate active assignment row
        SimpleNamespace(patient_id=202),
    ]

    latest_plan_rows = [
        SimpleNamespace(patient_id=201, status="active", diagnosis="Dx 1"),
        SimpleNamespace(patient_id=202, status="completed", diagnosis="Dx 2"),
    ]

    filtered_rows = [
        SimpleNamespace(patient_id=201, patient_name="A", patient_phone="+998", patient_diagnosis="Dx 1"),
        SimpleNamespace(patient_id=202, patient_name="B", patient_phone="+998", patient_diagnosis="Dx 2"),
    ]

    db = _FakeDB(
        [
            _FakeQuery(all_result=assigned_rows),
            _FakeQuery(all_result=latest_plan_rows),
            _FakeQuery(all_result=[]),  # progress rows
            _FakeQuery(all_result=[]),  # last activity rows
            _FakeQuery(all_result=filtered_rows),
            _FakeQuery(scalar_result=1),  # active_today
        ]
    )

    response = doctor_patients.get_doctor_patients_registry(
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
        search=None,
        plan_status=None,
        page=1,
        page_size=20,
    )

    assert response["metrics"]["total_patients"] == 2
    assert response["pagination"]["total"] == 2
    assert len(response["patients"]) == 2

