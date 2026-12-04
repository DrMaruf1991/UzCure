from types import SimpleNamespace

from app.api.endpoints import patients


class _Query:
    def __init__(self, first_result=None):
        self._first_result = first_result

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def options(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def first(self):
        return self._first_result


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


def test_get_my_patient_profile_returns_doctor_name_for_active_assignment():
    """Patient response surfaces doctor_name only — doctor's internal user_id
    must not leak (prevents cross-role enumeration).
    """
    patient_row = SimpleNamespace(
        id=10,
        user_id=101,
        diagnosis="dx",
        user=SimpleNamespace(full_name="Patient", phone="+998901111111"),
    )
    # Mock the (DoctorPatient, User.encrypted_full_name) tuple row produced by
    # the join — attribute access on the labeled column resolves to the name.
    assignment_row = SimpleNamespace(doctor_name="Dr Strange")

    db = _FakeDB([
        _Query(first_result=patient_row),
        _Query(first_result=assignment_row),
    ])

    result = patients.get_my_patient_profile(
        token_data=SimpleNamespace(role="patient", id=101),
        db=db,
        clinic_id=1,
    )

    assert result["id"] == 10
    assert "doctor_id" not in result
    assert result["doctor_name"] == "Dr Strange"


def test_get_my_patient_profile_doctor_name_none_when_no_active_assignment():
    patient_row = SimpleNamespace(
        id=11,
        user_id=102,
        diagnosis=None,
        user=SimpleNamespace(full_name="No Doctor", phone="+998902222222"),
    )

    db = _FakeDB([
        _Query(first_result=patient_row),
        _Query(first_result=None),
    ])

    result = patients.get_my_patient_profile(
        token_data=SimpleNamespace(role="patient", id=102),
        db=db,
        clinic_id=1,
    )

    assert result["id"] == 11
    assert "doctor_id" not in result
    assert result["doctor_name"] is None

