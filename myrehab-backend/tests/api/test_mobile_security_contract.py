"""Consumer-visible security contract for the reduced mobile FastAPI app."""

import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID

import pytest

from fastapi.testclient import TestClient

_AUTH_DEPENDENCIES = frozenset(
    {
        "get_current_user",
        "get_current_clinic_id",
        "verified_doctor_checker",
        "admin_checker",
        "role_checker",
        "patient_checker",
        "clinic_admin_checker",
        "roles_checker",
        "doctor_checker",
        "require_patient_access",
        "caregiver_only_checker",
        "require_patient",
    }
)


@pytest.mark.parametrize("request_id, preserved", [
    ("f437533c-42b2-49ae-9882-459cd0b77317", True),
    ("mobile-contract-401", False),
])
def test_mobile_app_protects_clinical_routes_and_wraps_errors_with_cors(request_id, preserved) -> None:
    """Dropping auth or placing CORS inside a rejecting middleware would hide 401s from clients."""
    from app.bootstrap.mobile_app import create_mobile_app

    client = TestClient(create_mobile_app())
    response = client.get(
        "/api/patient/home",
        headers={"Origin": "http://localhost:3000", "X-Request-ID": request_id},
    )

    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    received = response.headers["x-request-id"]
    assert str(UUID(received)) == received
    assert (received == request_id) is preserved
    assert response.headers["x-content-type-options"] == "nosniff"


def test_mobile_daily_plan_requires_patient_authentication() -> None:
    """The new mobile-only plan view must reject anonymous requests, not 404."""
    from app.bootstrap.mobile_app import create_mobile_app

    response = TestClient(create_mobile_app()).get("/api/dashboard/daily-plan")

    assert response.status_code == 401


def test_mobile_app_hides_schema_and_docs_in_production(monkeypatch) -> None:
    """A separately deployed host must not reopen production API discovery."""
    from app.bootstrap.mobile_app import create_mobile_app

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "production")  # S1: the class decides, not the label
    app = create_mobile_app()

    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None


def test_mobile_middleware_order_matches_the_full_security_stack() -> None:
    """Removing a full-app guard from mobile would create a weaker second perimeter."""
    from app.bootstrap.mobile_app import create_mobile_app

    middleware = [item.cls.__name__ for item in create_mobile_app().user_middleware]
    assert middleware == [
        "CORSMiddleware",
        "WorkspaceReadOnlyMiddleware",
        "CsrfMiddleware",
        "SecurityHeadersMiddleware",
        "RequestIDMiddleware",
        "RateLimitMiddleware",
        "GlobalExceptionMiddleware",
        "BodySizeLimitMiddleware",
        "BurstProtectionMiddleware",
    ]


def test_mobile_import_does_not_construct_the_full_app() -> None:
    """Importing mobile must not pull in full-app singleton/bootstrap state."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from app.bootstrap.mobile_app import create_mobile_app; "
                "create_mobile_app(); "
                "raise SystemExit(1 if 'app.main' in sys.modules else 0)"
            ),
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_mobile_app_initializes_telemetry_before_instrumentation(monkeypatch) -> None:
    from app.core import telemetry

    from app.bootstrap import mobile_app

    calls: list[str] = []
    monkeypatch.setattr(mobile_app, "init_telemetry", lambda: calls.append("init"))
    monkeypatch.setattr(
        telemetry,
        "instrument_application",
        lambda app: calls.append("instrument"),
    )

    mobile_app.create_mobile_app()

    assert calls == ["init", "instrument"]


def test_mobile_public_contract_exactly_matches_route_auth_dependencies() -> None:
    """A newly public clinical route or stale public entry must fail review."""
    from fastapi.routing import APIRoute

    from app.bootstrap.mobile_app import create_mobile_app

    def dependency_names(dependant) -> set[str]:
        names: set[str] = set()
        for dependency in dependant.dependencies:
            call = getattr(dependency, "call", None)
            if call is not None:
                names.add(getattr(call, "__name__", ""))
            names |= dependency_names(dependency)
        return names

    contract_path = Path(__file__).resolve().parents[2] / "contracts/mobile-api-contract.json"
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    reviewed_public = {
        (operation["method"], operation["path"])
        for operation in contract["operations"]
        if operation["auth_mode"] == "public"
    }
    actual_public: set[tuple[str, str]] = set()

    def walk(routes, prefix: str = "") -> None:
        for route in routes:
            if isinstance(route, APIRoute):
                path = prefix + route.path
                if path.startswith("/health"):
                    continue
                if dependency_names(route.dependant) & _AUTH_DEPENDENCIES:
                    continue
                for method in route.methods or ():
                    if method in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                        actual_public.add((method, path))
                continue
            original = getattr(route, "original_router", None)
            context = getattr(route, "include_context", None)
            if original is not None and context is not None:
                walk(original.routes, prefix + context.prefix)

    walk(create_mobile_app().routes)

    assert actual_public == reviewed_public
