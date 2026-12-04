"""MDT + Teleconsult end-to-end smoke flow helpers."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import urllib.parse

import requests


@dataclass
class E2EConfig:
    base_url: str
    ws_base_url: str
    clinic_slug: str
    doctor_phone: str
    doctor_password: str
    patient_phone: str
    patient_password: str
    patient_enrollment_id: int
    doctor_user_id: int
    include_ws: bool = True


class E2EClient:
    def __init__(self, cfg: E2EConfig):
        self.cfg = cfg
        self.base_headers = {"X-Clinic-Slug": cfg.clinic_slug}

    def login(self, phone: str, password: str) -> str:
        response = requests.post(
            f"{self.cfg.base_url}/api/auth/login",
            headers={**self.base_headers, "Content-Type": "application/json"},
            json={"phone": phone, "password": password},
            timeout=20,
        )
        response.raise_for_status()
        return response.json()["access_token"]

    def call(self, method: str, path: str, token: str, *, expected: int | None = None, **kwargs):
        response = requests.request(
            method,
            f"{self.cfg.base_url}{path}",
            headers={**self.base_headers, "Authorization": f"Bearer {token}", **kwargs.pop("headers", {})},
            timeout=30,
            **kwargs,
        )
        if expected is not None and response.status_code != expected:
            raise AssertionError(
                f"{method} {path} expected {expected}, got {response.status_code}, body={response.text}"
            )
        # An explicitly expected status is the assertion; only an UNANNOUNCED
        # error is a failure. Without this an `expected=403` still raised, so a
        # refusal could not be asserted at all.
        if expected is None and response.status_code >= 400:
            raise AssertionError(f"{method} {path} failed {response.status_code}: {response.text}")

        if "application/json" in response.headers.get("content-type", ""):
            return response.json(), response.status_code
        return response.text, response.status_code

    async def ws_handshake(self, token: str, team_id: int) -> None:
        try:
            import websockets
        except ImportError as exc:  # pragma: no cover - optional dep guard
            raise RuntimeError("websockets package is required for --with-ws checks") from exc

        query = urllib.parse.urlencode({"token": token, "team_id": team_id})
        async with websockets.connect(f"{self.cfg.ws_base_url}/api/mdt/ws?{query}", open_timeout=10):
            await asyncio.sleep(0.5)


def run_flow(cfg: E2EConfig) -> dict:
    client = E2EClient(cfg)

    print("1) Login doctor + patient")
    doctor_token = client.login(cfg.doctor_phone, cfg.doctor_password)
    patient_token = client.login(cfg.patient_phone, cfg.patient_password)

    print("2) MDT team endpoints")
    my_teams, _ = client.call("GET", "/api/mdt/teams/my", doctor_token, expected=200)
    team = next((item for item in my_teams if item.get("patient_id") == cfg.patient_enrollment_id), None)
    if not team:
        team, _ = client.call(
            "POST",
            "/api/mdt/teams",
            doctor_token,
            expected=200,
            json={"patient_id": cfg.patient_enrollment_id, "team_name": "E2E MDT Team"},
        )
    team_id = int(team["id"])

    client.call("GET", "/api/mdt/roles", doctor_token, expected=200)
    client.call("GET", f"/api/mdt/teams/{team_id}", doctor_token, expected=200)
    client.call("GET", f"/api/mdt/teams/{team_id}/members", doctor_token, expected=200)
    client.call("GET", f"/api/mdt/teams/{team_id}/eligible-doctors?search=do", doctor_token, expected=200)
    client.call(
        "PATCH",
        f"/api/mdt/teams/{team_id}",
        doctor_token,
        expected=200,
        json={"team_name": f"E2E MDT Team {datetime.now(timezone.utc).strftime('%H%M%S')}"},
    )

    print("3) MDT meetings endpoints")
    meeting, _ = client.call(
        "POST",
        "/api/mdt/meetings",
        doctor_token,
        expected=200,
        json={
            "team_id": team_id,
            "meeting_date": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
            "meeting_type": "regular",
            "agenda": "E2E agenda",
        },
    )
    meeting_id = int(meeting["id"])

    meetings, _ = client.call("GET", f"/api/mdt/meetings/team/{team_id}", doctor_token, expected=200)
    assert any(item["id"] == meeting_id for item in meetings), "Created meeting not returned in list"

    client.call("GET", f"/api/mdt/meetings/{meeting_id}", doctor_token, expected=200)
    client.call(
        "PUT",
        f"/api/mdt/meetings/{meeting_id}",
        doctor_token,
        expected=200,
        json={"status": "in_progress", "discussion_notes": "started"},
    )

    join_doctor, _ = client.call("POST", f"/api/mdt/meetings/{meeting_id}/join", doctor_token, expected=200)
    assert join_doctor["video_sdk"]["token"], "Doctor meeting join token is empty"
    # A PATIENT MUST NOT REACH THE MDT SURFACE AT ALL. app/main.py mounts
    # mdt_router behind require_roles(doctor/admin/clinic_admin/nurse) with the
    # comment "patients must never see MDT existed". This flow used to assert
    # the patient joined with 200 -- written before that hardening, and skipped
    # ever since, so nobody noticed it now encodes the opposite of the security
    # model. Anyone un-skipping it and "fixing" the failure by relaxing the
    # guard would reintroduce the leak. It asserts the refusal instead.
    client.call("POST", f"/api/mdt/meetings/{meeting_id}/join", patient_token, expected=403)

    client.call(
        "POST",
        f"/api/mdt/meetings/{meeting_id}/recording",
        doctor_token,
        expected=200,
        json={"is_recorded": True, "recording_url": "https://example.local/recording.mp4"},
    )
    client.call("DELETE", f"/api/mdt/meetings/{meeting_id}", doctor_token, expected=200)

    print("4) MDT notes/chat endpoints")
    note, _ = client.call(
        "POST",
        "/api/mdt/notes",
        doctor_token,
        expected=200,
        json={
            "team_id": team_id,
            "note_type": "general",
            "content": "E2E note",
            "is_urgent": False,
            "requires_response": False,
        },
    )
    client.call("GET", f"/api/mdt/notes/team/{team_id}", doctor_token, expected=200)
    client.call(
        "PATCH",
        f"/api/mdt/notes/{note['id']}",
        doctor_token,
        expected=200,
        json={"content": "E2E note edited"},
    )

    msg_1, _ = client.call(
        "POST",
        f"/api/mdt/teams/{team_id}/chat/messages",
        doctor_token,
        expected=200,
        json={"content": "doctor hello", "message_type": "text"},
    )
    msg_2, _ = client.call(
        "POST",
        f"/api/mdt/teams/{team_id}/chat/messages",
        doctor_token,
        expected=200,
        json={"content": "second clinician reply", "message_type": "text",
              "reply_to_message_id": msg_1["id"]},
    )
    # Same guard, on the chat surface: a patient can neither write to an MDT
    # team's chat nor read it.
    client.call(
        "POST",
        f"/api/mdt/teams/{team_id}/chat/messages",
        patient_token,
        expected=403,
        json={"content": "patient reply", "message_type": "text"},
    )
    client.call(
        "GET", f"/api/mdt/teams/{team_id}/chat/messages?limit=50", patient_token, expected=403
    )

    client.call("GET", f"/api/mdt/teams/{team_id}/chat/messages?limit=50", doctor_token, expected=200)
    client.call("GET", f"/api/mdt/teams/{team_id}/chat/unread-count", doctor_token, expected=200)
    client.call("POST", f"/api/mdt/teams/{team_id}/chat/messages/{msg_2['id']}/read", doctor_token, expected=200)
    client.call(
        "POST",
        f"/api/mdt/teams/{team_id}/chat/messages/mark-read",
        doctor_token,
        expected=200,
        json={"message_ids": [msg_2["id"]]},
    )
    client.call(
        "PATCH",
        f"/api/mdt/teams/{team_id}/chat/messages/{msg_1['id']}",
        doctor_token,
        expected=200,
        json={"content": "doctor hello edited"},
    )
    client.call(
        "DELETE", f"/api/mdt/teams/{team_id}/chat/messages/{msg_2['id']}", patient_token, expected=403
    )
    client.call(
        "DELETE", f"/api/mdt/teams/{team_id}/chat/messages/{msg_2['id']}", doctor_token, expected=200
    )

    if cfg.include_ws:
        print("5) MDT WS handshake")
        asyncio.run(client.ws_handshake(doctor_token, team_id))

    print("6) Teleconsult endpoints")
    book, _ = client.call(
        "POST",
        "/api/teleconsult/book",
        patient_token,
        expected=200,
        json={
            "doctor_id": cfg.doctor_user_id,
            # Keep booked session inside the teleconsult early-start window.
            "scheduled_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
            "duration_minutes": 30,
            "title": "E2E teleconsult",
        },
    )
    teleconsult_id = int(book["session_id"])
    assert book["status"] == "pending", "Teleconsult booking status mismatch"

    doctor_sessions, _ = client.call("GET", "/api/teleconsult/doctor/sessions", doctor_token, expected=200)
    assert any(item["id"] == teleconsult_id for item in doctor_sessions), "Booked teleconsult missing from doctor sessions"

    client.call(
        "POST",
        f"/api/teleconsult/doctor/sessions/{teleconsult_id}/decision",
        doctor_token,
        expected=200,
        json={"decision": "accept"},
    )

    start, _ = client.call("POST", f"/api/teleconsult/doctor/sessions/{teleconsult_id}/start", doctor_token, expected=200)
    assert start["video_sdk"]["token"], "Teleconsult doctor start token is empty"
    join, _ = client.call("POST", f"/api/teleconsult/patient/sessions/{teleconsult_id}/join", patient_token, expected=200)
    assert join["video_sdk"]["token"], "Teleconsult patient join token is empty"

    client.call(
        "POST",
        f"/api/teleconsult/doctor/sessions/{teleconsult_id}/recording",
        doctor_token,
        expected=200,
        json={"is_recorded": True, "recording_url": "https://example.local/tele.mp4"},
    )
    client.call("POST", f"/api/teleconsult/doctor/sessions/{teleconsult_id}/complete", doctor_token, expected=200)
    client.call(
        "POST",
        f"/api/teleconsult/my/sessions/{teleconsult_id}/feedback?rating=5&feedback=Great",
        patient_token,
        expected=200,
    )
    client.call("GET", "/api/teleconsult/my/sessions", patient_token, expected=200)
    # /api/teleconsult/my/upcoming was removed in the monorepo merge (ac48cbcb)
    # and this flow kept calling it. The skip hid the 404 for the whole time.

    return {
        "team_id": team_id,
        "meeting_id": meeting_id,
        "teleconsult_id": teleconsult_id,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run MDT + Teleconsult E2E checks")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Backend base URL")
    parser.add_argument("--ws-base-url", default="ws://localhost:8000", help="WebSocket base URL")
    parser.add_argument("--clinic-slug", default="default", help="Clinic slug header value")
    parser.add_argument("--doctor-phone", default="+998901110001", help="Doctor login phone")
    parser.add_argument("--doctor-password", default="Doctor123!", help="Doctor login password")
    parser.add_argument("--patient-phone", default="+998901110002", help="Patient login phone")
    parser.add_argument("--patient-password", default="Patient123!", help="Patient login password")
    parser.add_argument("--patient-enrollment-id", type=int, default=2, help="Patient enrollment id for MDT team")
    parser.add_argument("--doctor-user-id", type=int, default=6, help="Doctor user id for teleconsult booking")
    parser.add_argument("--no-ws", action="store_true", help="Skip MDT websocket handshake check")
    return parser.parse_args()


def cli_main() -> int:
    args = parse_args()
    cfg = E2EConfig(
        base_url=args.base_url.rstrip("/"),
        ws_base_url=args.ws_base_url.rstrip("/"),
        clinic_slug=args.clinic_slug,
        doctor_phone=args.doctor_phone,
        doctor_password=args.doctor_password,
        patient_phone=args.patient_phone,
        patient_password=args.patient_password,
        patient_enrollment_id=args.patient_enrollment_id,
        doctor_user_id=args.doctor_user_id,
        include_ws=not args.no_ws,
    )

    result = run_flow(cfg)
    print("\nE2E RESULT: PASS")
    print(json.dumps(result, indent=2))
    return 0
