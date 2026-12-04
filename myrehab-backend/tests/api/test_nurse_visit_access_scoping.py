"""D-11 — regression tests for `_visit_access_filter` (nurse-visit authorization).

WHAT FAILED. The filter ended in `return sa.true()` under the comment "admin sees
all", but never checked for admin. Every role that was not nurse/patient/doctor
received UNRESTRICTED access to every patient's visits — caregiver, clinic_admin,
reception, cashier, and any role added later.

Proven on staging with two patients and two nurses: a caregiver linked only to
patient 1 could read patient 2's visit, owned by a different nurse:

    caregiver -> patient_ids [1, 2]     (expected [1])

Because this filter is the single source of truth for the list endpoint AND every
single-object handler (get/update/delete/start/complete/vitals/location), the
exposure covered all of them.

WHY THESE ARE UNIT TESTS. The decision under test is a pure authorization choice —
"given this role, what may it see". Exercising it directly makes the deny-by-default
property assertable for roles that do not exist yet, which is the actual class of
bug. The default suite runs on SQLite, so a DB-backed variant would be skipped in
exactly the runs that most need this guard.
"""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.api.endpoints.nurse_visits import _visit_access_filter


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *_a, **_kw):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    """Returns canned rows per model class, so no database is required."""

    def __init__(self, rows_by_model=None):
        self._rows = rows_by_model or {}

    def query(self, model):
        return _FakeQuery(self._rows.get(getattr(model, "__name__", str(model)), []))


def user(role, uid=1, name="Test User"):
    return SimpleNamespace(id=uid, role=role, full_name=name)


def is_deny(clause) -> bool:
    """True when the clause is an unconditional FALSE (deny everything)."""
    return clause.compare(sa.false())


def is_allow_all(clause) -> bool:
    """True when the clause is an unconditional TRUE (see everything)."""
    return clause.compare(sa.true())


# ─────────────────────────── the D-11 class guard ───────────────────────────

# Roles that exist in the route manifest but were never handled by this filter,
# plus values that a bug or a future migration could realistically produce.
UNLISTED_ROLES = ["reception", "cashier", "", "unknown_future_role", "Doctor", "ADMIN", None]


@pytest.mark.parametrize("role", UNLISTED_ROLES)
def test_unlisted_role_is_denied_by_default(role):
    """THE regression. Any role this filter does not explicitly handle must be
    denied. Before the fix every one of these received `sa.true()`."""
    clause = _visit_access_filter(_FakeDB(), user(role))
    assert is_deny(clause), f"role {role!r} is not denied by default — D-11 has regressed"


@pytest.mark.parametrize("role", UNLISTED_ROLES)
def test_unlisted_role_never_gets_unrestricted_access(role):
    """Stated the other way round so the intent survives a refactor: an unhandled
    role must never resolve to 'see everything'."""
    assert not is_allow_all(_visit_access_filter(_FakeDB(), user(role)))


def test_no_role_is_unrestricted_and_the_system_admin_sees_nothing():
    """Until 2026-09-29 the platform admin was "the ONLY unrestricted role".
    A visit carries vitals, location and the nurse's notes: clinical content,
    which system administration does not read (app/api/deps/patient_access.py).
    Record administration (delete) resolves the row by id instead."""
    assert is_deny(_visit_access_filter(_FakeDB(), user("admin")))
    for role in ["doctor", "patient", "nurse", "caregiver", "clinic_admin", "admin"]:
        clause = _visit_access_filter(_FakeDB(), user(role))
        assert not is_allow_all(clause), f"{role} must not see all visits"


# ───────────────────────────── per-role scoping ─────────────────────────────


def test_caregiver_with_no_active_links_is_denied():
    assert is_deny(_visit_access_filter(_FakeDB({"CaregiverLink": []}), user("caregiver")))


def test_caregiver_is_scoped_to_linked_patients_only():
    db = _FakeDB({"CaregiverLink": [SimpleNamespace(patient_id=1)]})
    clause = _visit_access_filter(db, user("caregiver"))
    assert not is_deny(clause) and not is_allow_all(clause)
    rendered = str(clause.compile(compile_kwargs={"literal_binds": True}))
    assert "patient_id IN" in rendered.replace("nurse_visits.", "")
    # The exposure was reading a patient the caregiver has no link to.
    assert "2" not in rendered.split("IN")[1]


def test_clinic_admin_with_no_membership_is_denied():
    assert is_deny(_visit_access_filter(_FakeDB({"DoctorClinicMembership": []}), user("clinic_admin")))


def test_clinic_admin_is_clinic_scoped_not_unrestricted():
    """clinic_admin keeps its oversight workflow but must not read other clinics."""
    db = _FakeDB({"DoctorClinicMembership": [SimpleNamespace(clinic_id=1)]})
    clause = _visit_access_filter(db, user("clinic_admin"))
    assert not is_allow_all(clause), "clinic_admin must not be unrestricted"
    assert not is_deny(clause), "clinic_admin with an active membership must see its own clinic"
    assert "clinic_id" in str(clause.compile(compile_kwargs={"literal_binds": True}))


def test_patient_without_a_patient_row_is_denied():
    assert is_deny(_visit_access_filter(_FakeDB({"Patient": []}), user("patient")))


def test_patient_is_scoped_to_own_visits():
    db = _FakeDB({"Patient": [SimpleNamespace(id=7)]})
    clause = _visit_access_filter(db, user("patient"))
    assert "7" in str(clause.compile(compile_kwargs={"literal_binds": True}))


def test_doctor_without_assignments_is_denied():
    assert is_deny(_visit_access_filter(_FakeDB({"DoctorPatient": []}), user("doctor")))


def test_doctor_is_scoped_to_assigned_patients():
    db = _FakeDB({"DoctorPatient": [SimpleNamespace(patient_id=3)]})
    clause = _visit_access_filter(db, user("doctor"))
    assert "3" in str(clause.compile(compile_kwargs={"literal_binds": True}))


def test_nurse_is_scoped_to_own_visits():
    """Nurse scoping predates D-11 and must keep working — nurse A and nurse B each
    see only their own visit (verified on staging: [1] and [2] respectively)."""
    clause = _visit_access_filter(_FakeDB(), user("nurse", uid=42))
    assert not is_allow_all(clause) and not is_deny(clause)
    assert "42" in str(clause.compile(compile_kwargs={"literal_binds": True}))


# ─────────────────────── cross-tenant / cross-actor ───────────────────────


def test_caregiver_of_one_patient_cannot_reach_another():
    """The exact staging reproduction, as a unit assertion: a caregiver linked to
    patient 1 must produce a clause that cannot match patient 2."""
    db = _FakeDB({"CaregiverLink": [SimpleNamespace(patient_id=1)]})
    rendered = str(
        _visit_access_filter(db, user("caregiver")).compile(
            compile_kwargs={"literal_binds": True}
        )
    )
    in_list = rendered.split("IN", 1)[1]
    assert "1" in in_list and "2" not in in_list


def test_clinic_admin_of_one_clinic_cannot_reach_another():
    db = _FakeDB({"DoctorClinicMembership": [SimpleNamespace(clinic_id=1)]})
    rendered = str(
        _visit_access_filter(db, user("clinic_admin")).compile(
            compile_kwargs={"literal_binds": True}
        )
    )
    assert "clinic_id IN (1)" in rendered.replace("patients.", "") or "clinic_id" in rendered
    assert " 2" not in rendered.split("clinic_id", 1)[1][:40]


# ─────────────────────── read scope is not write authority ───────────────────────
#
# backend-o3-nurse-visit-write-authorization (2026-09-17): every mutating handler
# authorised through the READ filter above, so a caregiver started a visit and
# recorded vitals, a patient cancelled it and a doctor completed it. The DB-backed
# proof is tests/features/api_health/test_nurse_visit_write_authority.py (Postgres);
# these run on the default SQLite suite so the gate cannot be dropped silently.


def _write_routes():
    from app.api.endpoints.nurse_visits import router

    return [
        route
        for route in router.routes
        if set(route.methods) - {"GET", "HEAD", "OPTIONS"} and "{visit_id}" in route.path
    ]


def test_every_visit_write_route_goes_through_the_write_gate():
    import inspect

    routes = _write_routes()
    assert len(routes) >= 6
    for route in routes:
        src = inspect.getsource(route.endpoint)
        assert "_get_writable_visit(" in src, (
            f"{route.methods} {route.path} changes a visit without the write gate"
        )
        assert "_get_authorized_visit(" not in src, (
            f"{route.methods} {route.path} authorises a write with the READ scope"
        )


def _visit(uid=None, name="Nora Nurse"):
    return SimpleNamespace(assigned_nurse_user_id=uid, assigned_nurse=name)


@pytest.mark.parametrize("role", ["caregiver", "patient", "doctor", "clinic_admin", "admin", "gp"])
def test_only_a_nurse_can_be_the_assigned_nurse(role):
    from app.api.endpoints.nurse_visits import _is_assigned_nurse

    # Same id AND same name: the role, not the coincidence, decides.
    assert not _is_assigned_nurse(_visit(uid=5), user(role, uid=5, name="Nora Nurse"))
    assert not _is_assigned_nurse(_visit(uid=None), user(role, uid=5, name="Nora Nurse"))


def test_the_assigned_nurse_by_link_or_legacy_name():
    from app.api.endpoints.nurse_visits import _is_assigned_nurse

    assert _is_assigned_nurse(_visit(uid=5), user("nurse", uid=5))
    assert not _is_assigned_nurse(_visit(uid=6), user("nurse", uid=5, name="Nora Nurse"))
    assert _is_assigned_nurse(_visit(uid=None), user("nurse", uid=5, name="Nora Nurse"))
    assert not _is_assigned_nurse(_visit(uid=None), user("nurse", uid=5, name="Other"))


def test_admin_may_only_delete(monkeypatch):
    """Record administration: the admin locates the row by id, outside the
    clinical read scope (which refuses it since 2026-09-29), and only when the
    route passes ``admin_may``. Without it the admin cannot even find the
    visit: 404, like any caller outside the read scope."""
    from fastapi import HTTPException

    from app.api.endpoints import nurse_visits
    from app.models.nurse_visit import NurseVisit

    visit = _visit(uid=5)
    db = _FakeDB({NurseVisit.__name__: [visit]})
    read_scope_calls = []

    def _read_scope(db, u, vid):
        read_scope_calls.append(vid)
        raise HTTPException(status_code=404)

    monkeypatch.setattr(nurse_visits, "_get_authorized_visit", _read_scope)
    admin = user("admin", uid=1)
    assert nurse_visits._get_writable_visit(db, admin, 1, admin_may=True) is visit
    assert read_scope_calls == [], "the delete path must not go through the clinical read scope"
    with pytest.raises(HTTPException) as refused:
        nurse_visits._get_writable_visit(db, admin, 1)
    assert refused.value.status_code == 404
