"""D-13 doctor-patient shared query tests."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services.doctor_patient_service import (
    get_assigned_patient_ids,
    get_assigned_patient_name_map,
)


class _Filterable:
    def __init__(self, rows):
        self._rows = rows
        self.filter_calls: list = []

    def filter(self, *expr):
        self.filter_calls.append(expr)
        return self

    def join(self, *a, **kw):
        return self

    def outerjoin(self, *a, **kw):
        return self

    def all(self):
        return self._rows


def test_get_assigned_patient_ids_returns_unique_patient_ids_from_basic_query():
    db = MagicMock()
    stub = _Filterable(rows=[SimpleNamespace(patient_id=1), SimpleNamespace(patient_id=2)])
    db.query.return_value = stub

    ids = get_assigned_patient_ids(db, doctor_id=10, clinic_id=99)

    assert ids == [1, 2]
    # The DEFAULT is now the guarded scope, so the base filter is joined by the
    # active-assignment filter without the caller asking. Before 2026-07-27 this
    # defaulted to the loose form and /plans/pending inherited it.
    assert len(stub.filter_calls) == 2, (
        "the default scope must be guarded; one filter call means the "
        "active-assignment predicate was not applied"
    )


def test_get_assigned_patient_ids_with_active_only_adds_status_filter():
    db = MagicMock()
    stub = _Filterable(rows=[SimpleNamespace(patient_id=5)])
    db.query.return_value = stub

    ids = get_assigned_patient_ids(db, doctor_id=10, clinic_id=99, active_only=True)

    assert ids == [5]
    # Two .filter() calls (base condition + active-assignment predicate).
    assert len(stub.filter_calls) == 2


def test_get_assigned_patient_ids_history_requires_an_explicit_opt_out():
    """The loose scope still exists for analytics, but only on request.

    This is the assertion that keeps the pair meaningful: with the default
    flipped, `active_only=True` alone no longer distinguishes anything.
    """
    db = MagicMock()
    stub = _Filterable(rows=[SimpleNamespace(patient_id=7)])
    db.query.return_value = stub

    ids = get_assigned_patient_ids(db, doctor_id=10, clinic_id=99, active_only=False)

    assert ids == [7]
    assert len(stub.filter_calls) == 1, (
        "active_only=False must yield the historical scope, with no "
        "active-assignment predicate applied"
    )


def test_get_assigned_patient_ids_empty_returns_empty_list():
    db = MagicMock()
    db.query.return_value = _Filterable(rows=[])

    assert get_assigned_patient_ids(db, doctor_id=1, clinic_id=1) == []


def test_get_assigned_patient_name_map_uses_dashboard_strict_filter():
    db = MagicMock()
    stub = _Filterable(
        rows=[
            SimpleNamespace(patient_id=1, name="Alice"),
            SimpleNamespace(patient_id=2, name=None),
        ]
    )
    db.query.return_value = stub

    result = get_assigned_patient_name_map(db, doctor_id=10, clinic_id=99)

    assert result == {1: "Alice", 2: "Patient #2"}


def test_get_assigned_patient_name_map_empty_returns_empty_dict():
    db = MagicMock()
    db.query.return_value = _Filterable(rows=[])

    assert get_assigned_patient_name_map(db, doctor_id=1, clinic_id=1) == {}
