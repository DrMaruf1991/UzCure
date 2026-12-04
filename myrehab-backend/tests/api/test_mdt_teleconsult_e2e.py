"""Live MDT + teleconsult flow against a running server.

Skipped unless RUN_E2E=1, because it needs a real API on E2E_BASE_URL. That
skip is deliberate; what was not deliberate is that the flow had rotted
unnoticed behind it (see the 2026-09-16 notes in
tests/integration/mdt_teleconsult_e2e_flow.py).

To run it locally:

    # 1. a database at head, and a server on :8000
    ENVIRONMENT=test LLM_FIXTURE_MODE=true DATABASE_URL=... \
      ZOOM_VIDEO_SDK_KEY=<any> ZOOM_VIDEO_SDK_SECRET=<any> \
      .venv/bin/python -m uvicorn app.main:app --port 8000

    # 2. seed the known-password accounts (nothing seeds them at startup)
    SEED_TEST_USERS=true SEED_TEST_USER_PASSWORD=<pick one> \
      .venv/bin/python -m app.seeds.seed_test_users

    # 3. point the flow at those accounts and run it
    RUN_E2E=1 E2E_DOCTOR_PHONE=+998901234567 E2E_PATIENT_PHONE=+998901234502 \
      E2E_DOCTOR_PASSWORD=<same> E2E_PATIENT_PASSWORD=<same> \
      E2E_DOCTOR_USER_ID=<users.id> E2E_PATIENT_ENROLLMENT_ID=<patients.id> \
      .venv/bin/python -m pytest tests/api/test_mdt_teleconsult_e2e.py

The Zoom values can be anything: generate_video_sdk_token only signs a JWT
locally and never contacts Zoom, so the flow needs them present, not valid.

The defaults baked into E2EConfig (+998901110001 / Doctor123!) belong to an
environment that no longer exists and the seeder cannot produce -- it has no
hardcoded passwords by design. Override them as above.
"""

import os
import pytest
from tests.integration.mdt_teleconsult_e2e_flow import E2EConfig, run_flow
pytestmark = pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_E2E") != "1",
    reason="Set RUN_E2E=1 to run live MDT/Teleconsult E2E flow",
)
def test_mdt_teleconsult_e2e_live_flow() -> None:
    cfg = E2EConfig(
        base_url=os.getenv("E2E_BASE_URL", "http://localhost:8000").rstrip("/"),
        ws_base_url=os.getenv("E2E_WS_BASE_URL", "ws://localhost:8000").rstrip("/"),
        clinic_slug=os.getenv("E2E_CLINIC_SLUG", "default"),
        doctor_phone=os.getenv("E2E_DOCTOR_PHONE", "+998901110001"),
        doctor_password=os.getenv("E2E_DOCTOR_PASSWORD", "Doctor123!"),
        patient_phone=os.getenv("E2E_PATIENT_PHONE", "+998901110002"),
        patient_password=os.getenv("E2E_PATIENT_PASSWORD", "Patient123!"),
        patient_enrollment_id=int(os.getenv("E2E_PATIENT_ENROLLMENT_ID", "2")),
        doctor_user_id=int(os.getenv("E2E_DOCTOR_USER_ID", "6")),
        include_ws=os.getenv("E2E_DISABLE_WS", "0") != "1",
    )
    result = run_flow(cfg)
    assert result["team_id"] > 0
    assert result["meeting_id"] > 0
    assert result["teleconsult_id"] > 0
