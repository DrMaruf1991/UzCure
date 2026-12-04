import json

import httpx
import pytest

from scripts.mobile_api_smoke import SmokeFailure, run_smoke


SHA = "a" * 40


def _transport() -> tuple[httpx.MockTransport, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []
    refresh_uses = 0
    patient_logins = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal patient_logins, refresh_uses
        calls.append((request.method, request.url.path))
        if request.url.path == "/health":
            return httpx.Response(
                200, json={"status": "ok", "service_role": "mobile_api", "commit_sha": SHA}
            )
        if request.url.path == "/health/ready":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "service_role": "mobile_api",
                    "conditions": {
                        "schema_head": {"matches": True},
                        "shared_rate_limit": {"ready": True},
                        "db_pool_budget": {"fits": True},
                    },
                },
            )
        if request.url.path == "/api/auth/login":
            body = json.loads(request.content)
            if body["phone"] == "+998900000001":
                patient_logins += 1
                suffix = 1 if patient_logins == 1 else 3
                return httpx.Response(
                    200,
                    json={
                        "access_token": f"patient-access-{suffix}",
                        "refresh_token": f"patient-refresh-{suffix}",
                        "role": "patient",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "access_token": "doctor-access-1",
                    "refresh_token": "doctor-refresh-1",
                    "role": "doctor",
                },
            )
        if request.url.path in {"/api/patient/home", "/api/doctor/today"}:
            assert request.headers["authorization"].startswith("Bearer ")
            return httpx.Response(200, json={"private_record": "must-not-be-logged"})
        if request.url.path == "/api/auth/refresh":
            body = json.loads(request.content)
            if body["refresh_token"] == "patient-refresh-1" and refresh_uses == 0:
                refresh_uses += 1
                return httpx.Response(
                    200,
                    json={
                        "access_token": "patient-access-2",
                        "refresh_token": "patient-refresh-2",
                    },
                )
            return httpx.Response(401, json={"detail": "secret response body"})
        if request.url.path == "/api/auth/logout":
            token = request.headers["authorization"]
            if token == "Bearer patient-access-2":
                return httpx.Response(401, json={"detail": "revoked session"})
            assert token.startswith("Bearer ")
            return httpx.Response(200, json={"status": "ok"})
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    return httpx.MockTransport(handler), calls


def test_smoke_runs_patient_doctor_refresh_and_revocation_without_logging_secrets(capsys) -> None:
    transport, calls = _transport()

    run_smoke(
        base_url="https://mobile.example.test",
        expected_sha=SHA,
        expected_role="mobile_api",
        probe="probe-secret",
        patient_username="+998900000001",
        patient_password="PatientPassword1!",
        doctor_username="+998900000002",
        doctor_password="DoctorPassword1!",
        transport=transport,
    )

    output = capsys.readouterr().out
    assert ("GET", "/api/patient/home") in calls
    assert ("GET", "/api/doctor/today") in calls
    assert calls.count(("POST", "/api/auth/login")) == 3
    assert calls.count(("POST", "/api/auth/logout")) == 2
    for secret in (
        "probe-secret",
        "+998900000001",
        "+998900000002",
        "PatientPassword1!",
        "DoctorPassword1!",
        "patient-access-1",
        "patient-refresh-1",
        "patient-access-2",
        "patient-refresh-2",
        "patient-access-3",
        "patient-refresh-3",
        "doctor-access-1",
        "doctor-refresh-1",
        "must-not-be-logged",
        "secret response body",
    ):
        assert secret not in output
    assert '"status": "ok"' in output


def test_smoke_fails_on_wrong_sha_without_echoing_response_body(capsys) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "service_role": "mobile_api",
                "commit_sha": "b" * 40,
                "private_record": "must-not-be-logged",
            },
        )

    with pytest.raises(SmokeFailure, match="health"):
        run_smoke(
            base_url="https://mobile.example.test",
            expected_sha=SHA,
            expected_role="mobile_api",
            probe="probe-secret",
            patient_username="+998900000001",
            patient_password="PatientPassword1!",
            doctor_username="+998900000002",
            doctor_password="DoctorPassword1!",
            transport=httpx.MockTransport(handler),
        )

    assert "must-not-be-logged" not in capsys.readouterr().out


def test_smoke_failure_never_includes_server_body_or_credentials() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200, json={"status": "ok", "service_role": "mobile_api", "commit_sha": SHA}
            )
        if request.url.path == "/health/ready":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "service_role": "mobile_api",
                    "conditions": {
                        "schema_head": {"matches": True},
                        "shared_rate_limit": {"ready": True},
                        "db_pool_budget": {"fits": True},
                    },
                },
            )
        return httpx.Response(401, json={"detail": "PatientPassword1! private name"})

    with pytest.raises(SmokeFailure) as exc:
        run_smoke(
            base_url="https://mobile.example.test",
            expected_sha=SHA,
            expected_role="mobile_api",
            probe="probe-secret",
            patient_username="+998900000001",
            patient_password="PatientPassword1!",
            doctor_username="+998900000002",
            doctor_password="DoctorPassword1!",
            transport=httpx.MockTransport(handler),
        )

    rendered = str(exc.value)
    assert "PatientPassword1!" not in rendered
    assert "private name" not in rendered
    assert "+998900000001" not in rendered


def test_malformed_readiness_is_a_redacted_smoke_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200, json={"status": "ok", "service_role": "mobile_api", "commit_sha": SHA}
            )
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "service_role": "mobile_api",
                "conditions": {
                    "schema_head": ["unexpected"],
                    "shared_rate_limit": {"ready": True},
                    "db_pool_budget": {"fits": True},
                },
            },
        )

    with pytest.raises(SmokeFailure, match="readiness"):
        run_smoke(
            base_url="https://mobile.example.test",
            expected_sha=SHA,
            expected_role="mobile_api",
            probe="probe-secret",
            patient_username="+998900000001",
            patient_password="PatientPassword1!",
            doctor_username="+998900000002",
            doctor_password="DoctorPassword1!",
            transport=httpx.MockTransport(handler),
        )
