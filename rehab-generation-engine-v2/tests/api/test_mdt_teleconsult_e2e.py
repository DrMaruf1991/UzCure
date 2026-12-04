"""MDT + teleconsult through a real loopback API and private PostgreSQL graph.

The release gate owns server startup, actor credentials and relational IDs.
Nothing reads E2E_BASE_URL, inherited credentials or a live deployment. Zoom
values only sign local JWTs; the gate has no external network/provider keys.
The standalone CLI flow remains available for explicitly configured probes.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from tests.gates._stack import Server, requires_gate_postgres, server_env
from tests.integration.mdt_teleconsult_e2e_flow import E2EConfig, run_flow
from tests.support import throwaway_password

pytestmark = [pytest.mark.integration, requires_gate_postgres]


@pytest.fixture
def isolated_mdt_config(test_db, tmp_path):
    from app.core.deployment_class import deployment_class
    from app.models.doctor import Doctor
    from app.seeds.seed_test_users import (
        _ensure_doctor_patient,
        _ensure_doctor_profile,
        _ensure_membership,
        _ensure_patient,
        _get_or_create_default_clinic,
        _upsert_user,
    )
    from tests.conftest import assert_safe_destructive_target

    assert deployment_class() == "test", "MDT fixture refuses a non-test deployment class"
    assert_safe_destructive_target(test_db.get_bind())
    password = throwaway_password()
    doctor_phone, patient_phone = "+998901234567", "+998901234502"
    clinic = _get_or_create_default_clinic(test_db)
    doctor = _upsert_user(test_db, "Test Doctor", doctor_phone, password, "doctor")
    patient_user = _upsert_user(test_db, "Test Patient", patient_phone, password, "patient")
    _ensure_doctor_profile(test_db, doctor.id)
    profile = test_db.query(Doctor).filter(Doctor.user_id == doctor.id).one()
    profile.specialty = "rehabilitation"
    profile.specialty_status = "verified"
    _ensure_membership(test_db, doctor.id, clinic.id, primary=True)
    patient = _ensure_patient(test_db, patient_user.id, clinic.id)
    _ensure_doctor_patient(test_db, doctor.id, patient.id, clinic.id)
    doctor_id, patient_id, clinic_slug = doctor.id, patient.id, clinic.slug
    test_db.commit()
    test_db.rollback()

    env = server_env(
        DEPLOYMENT_CLASS="test",
        COOKIE_SECURE="false",  # isolated loopback HTTP only; live cookies remain Secure
        COOKIE_DOMAIN="",
        MYREHAB_CSRF_ENABLED="true",
        ZOOM_VIDEO_SDK_KEY="isolated-mdt-signing-key",
        ZOOM_VIDEO_SDK_SECRET=throwaway_password(),
    )
    with Server(tmp_path / "mdt-loopback.log", env=env) as server:
        assert urlsplit(server.base).hostname == "127.0.0.1"
        yield E2EConfig(
            base_url=server.base,
            ws_base_url=server.base.replace("http://", "ws://", 1),
            clinic_slug=clinic_slug,
            doctor_phone=doctor_phone,
            doctor_password=password,
            patient_phone=patient_phone,
            patient_password=password,
            patient_enrollment_id=patient_id,
            doctor_user_id=doctor_id,
            include_ws=True,
        )
    test_db.rollback()


def test_mdt_teleconsult_e2e_live_flow(isolated_mdt_config):
    result = run_flow(isolated_mdt_config)
    assert result["team_id"] > 0
    assert result["meeting_id"] > 0
    assert result["teleconsult_id"] > 0
