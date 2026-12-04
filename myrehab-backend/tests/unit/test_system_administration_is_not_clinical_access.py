"""System administration does not automatically become clinical access.

Owner requirement, implemented 2026-09-29. Reproduced on staging (backend
bdc0f7c7) with a system-admin session (user 136, role "admin", assigned to no
patient): GET /api/patients/1, /api/patient-medications/1 and
/api/patient-vitals/1 answered 200 with the diagnosis, the medication list and
the vitals, while /api/doctor-patient/patient/1/chart, /api/plans/patient/1 and
/api/messages/patient/1 refused the very same session. Three roots:

  * app/api/deps/patient_access.py::assert_patient_access returned at once for
    role == "admin" ("Super-admin: unrestricted") -- 45 call sites in 19 files;
  * app/api/deps/__init__.py::require_doctor / ensure_verified_doctor admitted
    "admin" next to "doctor", so every doctor-surface list (alerts, lab review
    queue, pending plans, MDT dashboard, patient search) was the admin's too;
  * a dozen routers kept a private `if role == "admin": return`.

These tests pin the refusal at each of those points WITHOUT a database: the
stub session raises on any query, which proves the admin is refused before a
lookup, rather than by the accident of holding no assignment row. The
end-to-end route sweep lives in tests/api/test_system_admin_gets_no_clinical_route.py.
"""

from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from app.api.deps import ensure_verified_doctor, require_doctor
from app.api.deps.patient_access import (
    SYSTEM_ADMIN_CLINICAL_DENIED_DETAIL,
    assert_not_system_admin,
    assert_patient_access,
)


class _NoQueryDB:
    """A session that must never be consulted: the refusal precedes any lookup."""

    def query(self, *_a, **_k):
        raise AssertionError("the system admin must be refused before any database lookup")

    def get(self, *_a, **_k):
        raise AssertionError("the system admin must be refused before any database lookup")


def _admin():
    return SimpleNamespace(id=136, role="admin", is_active=True, full_name="QA Sysadmin")


# ─── the canonical guard ────────────────────────────────────────────────────


def test_the_canonical_guard_refuses_the_system_admin_before_any_lookup():
    with pytest.raises(HTTPException) as exc:
        assert_patient_access(_NoQueryDB(), _admin(), patient_id=1, clinic_id=1)
    assert exc.value.status_code == 403
    assert exc.value.detail == SYSTEM_ADMIN_CLINICAL_DENIED_DETAIL


def test_the_shared_refusal_names_the_rule_and_only_fires_for_the_admin():
    with pytest.raises(HTTPException) as exc:
        assert_not_system_admin(_admin())
    assert exc.value.status_code == 403
    assert "system administration" in exc.value.detail
    for role in ("doctor", "patient", "nurse", "gp", "caregiver", "clinic_admin"):
        assert_not_system_admin(SimpleNamespace(id=1, role=role))  # no raise


# ─── the doctor-surface dependencies ────────────────────────────────────────


@pytest.mark.asyncio
async def test_require_doctor_refuses_the_system_admin():
    with pytest.raises(HTTPException) as exc:
        await require_doctor()(current_user=_admin())
    assert exc.value.status_code == 403


def test_ensure_verified_doctor_refuses_the_system_admin_before_the_doctor_lookup():
    with pytest.raises(HTTPException) as exc:
        ensure_verified_doctor(_admin(), _NoQueryDB())
    assert exc.value.status_code == 403


# ─── the per-router helpers that carried their own bypass ───────────────────


def _patients(db, user):
    from app.api.endpoints.patients import _ensure_doctor_or_admin_access_to_patient

    _ensure_doctor_or_admin_access_to_patient(db, user, 1, 1)


def _medications(db, user):
    from app.api.endpoints.patient_medications import _check_patient_view_access

    _check_patient_view_access(db, 1, user, 1)


def _vitals(db, user):
    from app.api.endpoints.patient_vitals import _check_patient_access

    _check_patient_access(db, 1, user, 1)


def _labs(db, user):
    from app.api.endpoints.patient_labs import _check_patient_access

    _check_patient_access(db, 1, user, 1)


def _allergies(db, user):
    from app.api.endpoints.patient_allergies import _check_patient_manage_access

    _check_patient_manage_access(db, 1, user, 1)


def _fhir(db, user):
    from app.api.endpoints.fhir import _verify_patient_access

    _verify_patient_access(db, user, 1, 1)


def _plan_approval(db, user):
    from app.api.endpoints.plan_approval import verify_plan_access

    verify_plan_access(db, user.id, user.role, SimpleNamespace(doctor_id=7, patient_id=1), 1)


def _plan_exercises(db, user):
    from app.api.endpoints.plan_exercises import verify_doctor_access

    verify_doctor_access(db, user, 1, 1)


def _mdt_team(db, user):
    from app.api.endpoints.mdt import _verify_mdt_access

    _verify_mdt_access(db, 1, user, 1)


@pytest.mark.parametrize(
    "helper",
    [
        _patients,
        _medications,
        _vitals,
        _labs,
        _allergies,
        _fhir,
        _plan_approval,
        _plan_exercises,
        _mdt_team,
    ],
    ids=lambda fn: fn.__name__.strip("_"),
)
def test_every_local_helper_refuses_the_system_admin_before_any_lookup(helper):
    with pytest.raises(HTTPException) as exc:
        helper(_NoQueryDB(), _admin())
    assert exc.value.status_code == 403


def test_an_mdt_case_conference_is_closed_to_the_system_admin():
    from app.api.endpoints.mdt_coordination import _user_may_access_mdt_session

    conference = SimpleNamespace(
        id=1, patient_id=1, clinic_id=1, requesting_doctor_id=5, owning_doctor_id=None
    )
    assert _user_may_access_mdt_session(_NoQueryDB(), conference, _admin(), 1) is False


def test_the_nurse_visit_read_scope_is_an_unconditional_deny_for_the_system_admin():
    from app.api.endpoints.nurse_visits import _visit_access_filter

    clause = _visit_access_filter(_NoQueryDB(), _admin())
    assert clause.compare(sa.false())


def test_the_inbox_does_not_treat_the_system_admin_as_a_doctor():
    from app.api.endpoints.inbox import _is_doctor

    assert _is_doctor("admin") is False
    assert _is_doctor("doctor") is True


# ─── the admin surface carries no clinical content ──────────────────────────


def test_the_admin_patient_payloads_are_administrative_only():
    import pydantic

    from app.api.endpoints.admin import (
        AdminPatientCreateRequest,
        AdminPatientItemResponse,
        AdminPatientUpdateRequest,
    )

    assert "diagnosis" not in AdminPatientItemResponse.model_fields
    assert set(AdminPatientItemResponse.model_fields) == {
        "patient_id",
        "user_id",
        "clinic_id",
        "full_name",
        "phone",
        "enrollment_status",
        "is_active",
        "enrolled_at",
        "discharged_at",
        "sms_dispatched",
    }
    with pytest.raises(pydantic.ValidationError):
        AdminPatientCreateRequest(
            clinic_id=1, full_name="P", phone="+998901234567", diagnosis="dx"
        )
    with pytest.raises(pydantic.ValidationError):
        AdminPatientUpdateRequest(diagnosis="dx")
    # The administrative fields still go through.
    AdminPatientUpdateRequest(enrollment_status="paused", is_active=False, phone="+998901234567")
