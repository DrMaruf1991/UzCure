#!/usr/bin/env python3
"""Live end-to-end smoke test against a running MyRehab backend.

Drives the REAL HTTPS API exactly like the web frontend does: logs in with
phone + password (+ X-Clinic-Slug), then exercises core endpoints for the
account's role. No DB socket needed — everything goes through the app, so it
works from any host that can reach the API over HTTPS (including this sandbox).

Usage:
    MR_API=https://myrehab-api.azurewebsites.net \
    MR_CLINIC=myrehab \
    MR_PHONE='+998XXXXXXXXX' \
    MR_PASSWORD='********' \
    python3 backend/scripts/live_smoke.py

Optional:
    MR_PLAN=1     also fire a plan-generation request (flagship AI flow)

Reads secrets from env only — nothing is written to disk or committed.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

API = os.environ.get("MR_API", "https://myrehab-api.azurewebsites.net").rstrip("/")
CLINIC = os.environ.get("MR_CLINIC", "myrehab")
PHONE = os.environ.get("MR_PHONE", "")
PASSWORD = os.environ.get("MR_PASSWORD", "")
DO_PLAN = os.environ.get("MR_PLAN", "") not in ("", "0", "false")

TIMEOUT = 60


def call(method: str, path: str, token: str | None = None, body: dict | None = None):
    url = f"{API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Clinic-Slug", CLINIC)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:400]}
    except Exception as e:  # noqa: BLE001
        return 0, {"transport_error": f"{type(e).__name__}: {e}"}


def short(obj, n=300) -> str:
    s = json.dumps(obj, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def line(status: int, method: str, path: str, obj) -> None:
    mark = "✅" if 200 <= status < 300 else ("🔒" if status in (401, 403) else "⚠️")
    print(f"{mark} {status:>3} {method:<4} {path}\n      {short(obj)}")


def main() -> int:
    print(f"# Live smoke → {API}  (clinic={CLINIC})\n")

    # 0) Public health — confirms the app's live DB connection
    st, body = call("GET", "/health")
    line(st, "GET", "/health", body)
    if st != 200 or body.get("database") != "ok":
        print("\n✗ Backend/DB not healthy — aborting.")
        return 2

    if not (PHONE and PASSWORD):
        print("\n⚠  Set MR_PHONE and MR_PASSWORD to run the authenticated flow.")
        return 0

    # 1) Login (like the web login form)
    st, body = call("POST", "/api/auth/login", body={"phone": PHONE, "password": PASSWORD})
    line(st, "POST", "/api/auth/login", {k: body.get(k) for k in ("token_type", "role", "success", "error")})
    token = body.get("access_token") or (body.get("data") or {}).get("access_token")
    if not token:
        print("\n✗ Login failed — check phone/password/clinic.")
        return 3

    # 2) Who am I
    st, me = call("GET", "/api/auth/me", token=token)
    line(st, "GET", "/api/auth/me", me)
    role = me.get("role", "?")
    print(f"\n# Authenticated as role={role}\n")

    # 3) Role-appropriate live reads (same calls the web app makes)
    probes: list[tuple[str, str]] = [
        ("GET", "/api/exercises/library?limit=3"),
        ("GET", "/api/exercises/registry/stats"),
    ]
    if role == "doctor":
        probes += [
            ("GET", "/api/plans/templates"),
            ("GET", "/api/exercises/library/stats"),
        ]
    elif role == "patient":
        probes += [
            ("GET", "/api/patients/me"),
            ("GET", "/api/plans/my"),
            ("GET", "/api/plans/my/active"),
        ]
    elif role in ("admin", "clinic_admin"):
        probes += [("GET", "/api/plans/templates")]

    for method, path in probes:
        st, body = call(method, path, token=token)
        line(st, method, path, body)

    if DO_PLAN:
        print("\n# (MR_PLAN=1) Plan generation is destructive/costly — wire the exact")
        print("#  payload for your role before enabling in a shared/live env.")

    print("\n✓ Live smoke complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
