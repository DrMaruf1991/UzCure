"""The specialty hold opens exact routes with exact methods, whatever the trailing slash.

External review (GPT-6 Astra, b343f29a): the exemption predicate compared bare paths. It
ignored the HTTP method, so any method on /api/eb-feed/specialties or /api/eb-feed/profession
was exempt, and it treated "/api/eb-feed/profession/" differently from the canonical path.
The selection step needs exactly GET /specialties and GET/PUT /profession.
"""

import pytest

from app.services.doctor_specialty import specialty_gate_applies


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/eb-feed/specialties"),
        ("HEAD", "/api/eb-feed/specialties"),
        ("GET", "/api/eb-feed/specialties/"),
        ("GET", "/api/eb-feed/profession"),
        ("PUT", "/api/eb-feed/profession"),
        ("PUT", "/api/eb-feed/profession/"),
        ("get", "/api/eb-feed/profession/"),
        ("POST", "/api/auth/logout"),
        ("GET", "/api/auth/session-context"),
    ],
)
def test_the_selection_step_is_open_for_exactly_its_methods(method, path):
    assert specialty_gate_applies(path=path, method=method, workspace_read_only=False) is False


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/eb-feed/specialties"),
        ("DELETE", "/api/eb-feed/specialties"),
        ("POST", "/api/eb-feed/profession"),
        ("PATCH", "/api/eb-feed/profession/"),
        ("DELETE", "/api/eb-feed/profession"),
        ("GET", "/api/eb-feed/profession/history"),
        ("GET", "/api/authz/anything"),
        ("GET", "/api/auth"),
    ],
)
def test_any_other_method_or_path_is_held(method, path):
    assert specialty_gate_applies(path=path, method=method, workspace_read_only=False) is True
