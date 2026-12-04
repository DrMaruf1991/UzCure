"""No-PHI synthetic smoke test for the isolated mobile API service."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence

import httpx


class SmokeFailure(RuntimeError):
    def __init__(self, step: str) -> None:
        self.step = step
        super().__init__(f"{step} smoke check failed")


def _json_response(
    client: httpx.Client,
    method: str,
    path: str,
    step: str,
    *,
    expected_statuses: tuple[int, ...] = (200,),
    **kwargs: object,
) -> dict:
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise SmokeFailure(step) from exc
    if response.status_code not in expected_statuses:
        raise SmokeFailure(step)
    try:
        payload = response.json()
    except ValueError as exc:
        raise SmokeFailure(step) from exc
    if not isinstance(payload, dict):
        raise SmokeFailure(step)
    return payload


def _token(payload: dict, key: str, step: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise SmokeFailure(step)
    return value


def _ok(step: str) -> None:
    print(json.dumps({"step": step, "status": "ok"}))


def _condition_is_true(conditions: dict, name: str, field: str) -> bool:
    condition = conditions.get(name)
    return isinstance(condition, dict) and condition.get(field) is True


def _login(client: httpx.Client, phone: str, password: str, role: str) -> tuple[str, str]:
    payload = _json_response(
        client,
        "POST",
        "/api/auth/login",
        f"{role}_login",
        json={"phone": phone, "password": password},
    )
    if payload.get("role") != role:
        raise SmokeFailure(f"{role}_login")
    return (
        _token(payload, "access_token", f"{role}_login"),
        _token(payload, "refresh_token", f"{role}_login"),
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def run_smoke(
    *,
    base_url: str,
    expected_sha: str,
    expected_role: str,
    probe: str,
    patient_username: str,
    patient_password: str,
    doctor_username: str,
    doctor_password: str,
    transport: httpx.BaseTransport | None = None,
) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", expected_sha):
        raise SmokeFailure("configuration")
    if not base_url.startswith(("http://", "https://")) or not probe:
        raise SmokeFailure("configuration")

    timeout = httpx.Timeout(20, connect=5)
    with httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=timeout,
        transport=transport,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        probe_headers = {"X-Internal-Probe": probe}
        health = _json_response(client, "GET", "/health", "health", headers=probe_headers)
        if (
            health.get("status") != "ok"
            or health.get("service_role") != expected_role
            or health.get("commit_sha") != expected_sha
        ):
            raise SmokeFailure("health")
        _ok("health")

        ready = _json_response(client, "GET", "/health/ready", "readiness", headers=probe_headers)
        conditions = ready.get("conditions")
        if (
            ready.get("status") != "ok"
            or ready.get("service_role") != expected_role
            or not isinstance(conditions, dict)
            or not _condition_is_true(conditions, "schema_head", "matches")
            or not _condition_is_true(conditions, "shared_rate_limit", "ready")
            or not _condition_is_true(conditions, "db_pool_budget", "fits")
        ):
            raise SmokeFailure("readiness")
        _ok("readiness")

        patient_access, patient_refresh = _login(
            client, patient_username, patient_password, "patient"
        )
        _ok("patient_login")
        doctor_access, _doctor_refresh = _login(client, doctor_username, doctor_password, "doctor")
        _ok("doctor_login")

        _json_response(
            client,
            "GET",
            "/api/patient/home",
            "patient_read",
            headers=_bearer(patient_access),
        )
        _ok("patient_read")
        _json_response(
            client,
            "GET",
            "/api/doctor/today",
            "doctor_read",
            headers=_bearer(doctor_access),
        )
        _ok("doctor_read")

        refreshed = _json_response(
            client,
            "POST",
            "/api/auth/refresh",
            "refresh",
            json={"refresh_token": patient_refresh},
        )
        rotated_access = _token(refreshed, "access_token", "refresh")
        rotated_refresh = _token(refreshed, "refresh_token", "refresh")
        if rotated_access == patient_access or rotated_refresh == patient_refresh:
            raise SmokeFailure("refresh")
        _ok("refresh")

        _json_response(
            client,
            "POST",
            "/api/auth/refresh",
            "rotated_token_reuse",
            expected_statuses=(401,),
            json={"refresh_token": patient_refresh},
        )
        _ok("rotated_token_reuse")

        logout_access, logout_refresh = _login(
            client, patient_username, patient_password, "patient"
        )
        _ok("patient_relogin")

        _json_response(
            client,
            "POST",
            "/api/auth/logout",
            "patient_logout",
            headers=_bearer(logout_access),
        )
        _json_response(
            client,
            "POST",
            "/api/auth/refresh",
            "logout_revocation",
            expected_statuses=(401,),
            json={"refresh_token": logout_refresh},
        )
        _json_response(
            client,
            "POST",
            "/api/auth/logout",
            "doctor_logout",
            headers=_bearer(doctor_access),
        )
        _ok("logout_revocation")


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SmokeFailure("configuration")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--expected-role", required=True)
    parser.add_argument("--patient-username-env", required=True)
    parser.add_argument("--patient-password-env", required=True)
    parser.add_argument("--doctor-username-env", required=True)
    parser.add_argument("--doctor-password-env", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        run_smoke(
            base_url=args.base_url,
            expected_sha=args.expected_sha,
            expected_role=args.expected_role,
            probe=_required_env("CRON_SECRET"),
            patient_username=_required_env(args.patient_username_env),
            patient_password=_required_env(args.patient_password_env),
            doctor_username=_required_env(args.doctor_username_env),
            doctor_password=_required_env(args.doctor_password_env),
        )
    except SmokeFailure as exc:
        print(json.dumps({"step": exc.step, "status": "failed"}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
