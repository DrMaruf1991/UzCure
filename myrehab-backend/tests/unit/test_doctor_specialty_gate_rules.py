"""Which doctor requests the specialty hold stops, and which it must leave open.

The journey test (tests/features/api_health/test_doctor_specialty_gate.py) proves the hold end
to end on Postgres; these pin the decision itself so it runs in every suite.
"""

import pytest

from app.services.doctor_specialty import specialty_gate_applies, specialty_required


@pytest.mark.parametrize("stored", [None, "", "unspecified", "general", "unknown", " Unspecified "])
def test_no_recorded_specialty_is_required(stored):
    assert specialty_required(role="doctor", specialty=stored) is True


@pytest.mark.parametrize("stored", ["cardiology", "neurology", "rehabilitation"])
def test_a_recorded_specialty_is_not_required(stored):
    assert specialty_required(role="doctor", specialty=stored) is False


@pytest.mark.parametrize("role", ["patient", "caregiver", "nurse", "gp", "clinic_admin", "admin"])
def test_only_the_doctor_role_chooses_a_specialty(role):
    assert specialty_required(role=role, specialty=None) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth/session-context",
        "/api/auth/logout",
        "/api/auth/me",
        "/api/auth/refresh",
        "/api/eb-feed/specialties",
        "/api/eb-feed/profession",
    ],
)
def test_the_selection_step_itself_stays_reachable(path):
    # The method is explicit since the review fix; GET is what the selection step reads with
    # (test_specialty_gate_methods.py pins every method per route).
    assert specialty_gate_applies(path=path, method="GET", workspace_read_only=False) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/doctor/approvals",
        "/api/patients/12",
        "/api/eb-feed/feed",
        "/api/eb-feed/preferences",
        "/api/plans/jobs",
        "/api/eb-feed/professionals",
        "/api/authx/anything",
    ],
)
def test_every_other_request_is_held(path):
    assert specialty_gate_applies(path=path, method="GET", workspace_read_only=False) is True


def test_a_read_only_workspace_session_is_not_held():
    # It cannot save a declaration (WorkspaceReadOnlyMiddleware), so holding it would trap it.
    assert (
        specialty_gate_applies(
            path="/api/doctor/approvals", method="POST", workspace_read_only=True
        )
        is False
    )


def test_the_web_api_enforces_the_hold_and_the_mobile_api_does_not_yet():
    from app.bootstrap.mobile_app import create_mobile_app
    from app.main import app

    assert app.state.enforce_doctor_specialty is True
    # The mobile app has no selection screen yet; holding it would lock doctors out of it.
    assert getattr(create_mobile_app().state, "enforce_doctor_specialty", False) is False
