#!/usr/bin/env python3
"""Regenerate ``Bruno/`` from the mobile composition root.

The collection is GENERATED, never hand-maintained. 146 requests typed by hand
drift from the API within a sprint, and the drift is silent: a stale Bruno file
looks exactly like a live one. Here the URL, the query parameters, the request
body and the documented status codes all come from ``app.openapi()`` built by
``register_mobile_routes`` -- the same function the deployed service calls -- and
the role, retry class and rollout label come from the reviewed contract at
``contracts/mobile-api-contract.json``.

    python3 scripts/generate_bruno_collection.py
    python3 scripts/generate_bruno_collection.py --check

Regenerating overwrites every ``.bru`` under ``Bruno/`` except the environment
files, which hold whatever hostnames and ids the developer has filled in.
``tests/api/test_bruno_collection_contract.py`` fails if the two ever disagree.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "Bruno"
CONTRACT = REPO / "contracts" / "mobile-api-contract.json"

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


# ---------------------------------------------------------------------------
# 1. The spec, from the real composition root
# ---------------------------------------------------------------------------


def build_spec() -> dict:
    """Import the mobile app the way the deployed service does."""
    # Config validation is import-time, so the generator has to satisfy it. These
    # are the placeholder values `tests/conftest.py` uses -- none is a real key.
    os.environ["MYREHAB_ENV_FILE"] = ""
    # S1: every process declares its class; generating documentation is a test process
    # (an undeclared class is a real deployment, which refuses SQLite and test keys).
    os.environ["DEPLOYMENT_CLASS"] = "test"
    os.environ["ENVIRONMENT"] = "test"
    # Forced, not defaulted: generating documentation has no business opening a
    # database, and a developer's real DATABASE_URL must not be inherited here.
    os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.gettempdir()}/bruno_gen_unused.db"
    os.environ["APP_DATABASE_URL"] = ""
    defaults = {
        "SECRET_KEY": "test-only-secret-key-not-for-production-use!!",
        "ENCRYPTION_KEY_V1": "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
        "BLIND_INDEX_KEY_V1": "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
        "MYREHAB_SIGNING_KEY_V1": "test-only-signing-key-not-for-production-use!!!",
        "CRON_SECRET": "test-cron-secret-not-for-production-use",
        "ANTHROPIC_API_KEY": "sk-ant-test-placeholder-not-used-in-mocks",
        "RATE_LIMIT_ENABLED": "false",
    }
    for key, value in defaults.items():
        os.environ.setdefault(key, value)

    sys.path.insert(0, str(REPO))
    from fastapi import FastAPI

    from app.bootstrap.mobile_routes import register_mobile_routes

    app = FastAPI(title="UzCure Mobile API", version="1.0.0")
    register_mobile_routes(app)
    return app.openapi()


# ---------------------------------------------------------------------------
# 2. Where each operation goes
# ---------------------------------------------------------------------------

# Ordered: the first prefix that matches wins, so a longer, more specific path
# must be listed above the shorter one it starts with.
PATIENT_FOLDERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "01 Home and Today",
        (
            "/api/patient/home",
            "/api/patient/upcoming",
            "/api/dashboard/today",
            "/api/dashboard/window",
            "/api/dashboard/preview",
        ),
    ),
    (
        "02 Daily Plan and Phases",
        (
            "/api/dashboard/daily-plan",
            "/api/dashboard/phases",
            "/api/dashboard/adaptive-status",
            "/api/dashboard/unlock-check",
            "/api/patient/plan",
        ),
    ),
    (
        "03 Exercises and Check-in",
        (
            "/api/patient/exercises",
            "/api/checkin/",
            "/api/patients/complete-day",
            "/api/patients/miss-day",
        ),
    ),
    (
        "04 Progress and Results",
        (
            "/api/patient/results",
            "/api/patient/progress",
            "/api/dashboard/progress",
            "/api/dashboard/streak",
            "/api/patients",
        ),
    ),
    (
        "05 My Disease and Care Team",
        (
            "/api/patient/my-disease",
            "/api/patient/care-team",
            "/api/patient/about-safety",
            "/api/patient/safety-reports",
            "/api/patient/emergency-alert",
        ),
    ),
    (
        "06 Health Record",
        (
            "/api/patient-vitals",
            "/api/patient-medications",
            "/api/patient-labs",
            "/api/patient-allergies",
        ),
    ),
    ("07 Symptoms and Documents", ("/api/patient/symptoms", "/api/patient/documents")),
    ("08 Education and Learning", ("/api/patient/education", "/api/patient/learning")),
    ("09 Messages", ("/api/messages/",)),
    ("10 Notifications", ("/api/patient/notifications",)),
    ("11 Family and Caregivers", ("/api/patient/family-access", "/api/caregivers/")),
    ("12 Teleconsult", ("/api/teleconsult/",)),
    ("13 Settings", ("/api/patient/settings",)),
)

DOCTOR_FOLDERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "01 Today and Dashboard",
        ("/api/doctor/today", "/api/doctor/dashboard", "/api/doctor/activity-feed"),
    ),
    (
        "02 Patients and Journey",
        ("/api/doctor/patients", "/api/doctor/patient-journey", "/api/doctor/monitoring"),
    ),
    (
        "03 Approvals, Safety and Rewards",
        ("/api/doctor/approvals", "/api/doctor/safety-results", "/api/doctor/rewards"),
    ),
    ("04 Notifications and Devices", ("/api/doctor/notifications",)),
    (
        "05 Plan Progression Controls",
        (
            "/api/dashboard/lock",
            "/api/dashboard/unlock",
            "/api/dashboard/unlock-phase",
            "/api/dashboard/visibility",
        ),
    ),
    ("06 Plan Approval", ("/api/plan-approval/",)),
    ("07 Patient Detail", ("/api/doctor-patient/",)),
    ("08 Messages", ("/api/messages/",)),
    ("09 Results Review", ("/api/patient-labs/",)),
    ("10 MDT", ("/api/mdt/",)),
    ("11 Teleconsult", ("/api/teleconsult/",)),
    ("12 MyHub and Education", ("/api/doctor/education",)),
    ("13 Profile and Certifications", ("/api/doctors/me", "/api/certifications/")),
    ("14 AI Audit Trail", ("/api/audit/",)),
    ("15 Work and Earnings Audit", ("/api/doctor/audit/",)),
)

SHARED_FOLDERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("01 Inbox", ("/api/inbox/",)),
    ("02 Nurse Visits", ("/api/nurse-visits/",)),
    ("03 Push Devices", ("/api/notifications/devices/",)),
    ("05 Notification Preferences", ("/api/notifications/preferences",)),
    ("04 Offline Sync", ("/api/sync/",)),
    # Downloading a chat attachment is one operation for both roles, so it is
    # filed here rather than twice under the patient and doctor Messages
    # folders, which hold the two role-specific upload routes.
    ("06 Chat Files", ("/api/messages/files/",)),
)

# Auth is one flat folder because the order IS the documentation: sign in, use
# the session, then the operations that end it.
AUTH_ORDER: tuple[str, ...] = (
    "GET /api/public/client-config",
    "POST /api/auth/login",
    "GET /api/auth/me",
    "GET /api/auth/session-context",
    "PATCH /api/auth/me",
    "GET /api/auth/sessions",
    "POST /api/auth/refresh",
    "POST /api/auth/password/change",
    "POST /api/auth/register",
    "POST /api/auth/register/verify",
    "POST /api/auth/otp/resend",
    "POST /api/auth/setup-password",
    "POST /api/auth/password/forgot",
    "POST /api/auth/password/verify",
    "POST /api/auth/password/reset",
    "DELETE /api/auth/sessions/{session_id}",
    "POST /api/auth/sessions/revoke-others",
    "POST /api/auth/logout",
)

TOP_LEVEL: tuple[tuple[str, int], ...] = (
    ("00 Service Health", 1),
    ("01 Auth and Session", 2),
    ("02 Patient App", 3),
    ("03 Doctor App", 4),
    ("04 Caregiver App", 5),
    ("05 Shared", 6),
)


def folder_for(application: str, path: str) -> tuple[str, str | None]:
    """(top-level folder, sub-folder or None) for one operation."""
    if path.startswith("/api/auth/") or path == "/api/public/client-config":
        return "01 Auth and Session", None
    table = {
        "patient": ("02 Patient App", PATIENT_FOLDERS),
        "doctor": ("03 Doctor App", DOCTOR_FOLDERS),
        "shared": ("05 Shared", SHARED_FOLDERS),
    }
    if application == "caregiver":
        return "04 Caregiver App", None
    top, rules = table[application]
    for name, prefixes in rules:
        if any(path.startswith(prefix) for prefix in prefixes):
            return top, name
    # Loud, not silent: an unrouted operation would otherwise vanish from the
    # collection while every count still looked right.
    raise SystemExit(f"no Bruno folder for {application} {path} -- add a rule")


# ---------------------------------------------------------------------------
# 3. Values: path params, query params, request bodies
# ---------------------------------------------------------------------------

# Path parameters are collection variables, not literals, so one edit in the
# environment re-points every request that uses the id.
PATH_VARS: dict[str, str] = {
    "patient_id": "{{patientId}}",
    "plan_id": "{{planId}}",
    "task_id": "{{taskId}}",
    "med_id": "{{medId}}",
    "vital_id": "{{vitalId}}",
    "session_id": "{{sessionId}}",
    "notification_id": "{{notificationId}}",
    "alert_id": "{{alertId}}",
    "link_id": "{{linkId}}",
    "education_id": "{{educationId}}",
    "card_id": "{{cardId}}",
    "visit_id": "{{visitId}}",
    "item_type": "{{inboxItemType}}",
    "item_id": "{{inboxItemId}}",
    "test_name": "{{labTestName}}",
}

# Query parameters the environment already answers, so the request shows the
# variable rather than a placeholder the developer has to look up.
ENV_BACKED_QUERY: frozenset[str] = frozenset({"lang"})

RETRY_NOTES: dict[str, str] = {
    "safe_client_retry": (
        "Safe to retry on timeout or 5xx with exponential backoff. Nothing changes server-side."
    ),
    "server_idempotent": (
        "Repeating the call produces the same end state, so a retry is safe -- but it "
        "is a WRITE, so retry with backoff, not in a tight loop."
    ),
    "requires_idempotency_key": (
        "Repeating the call can create a DUPLICATE row. The server does not de-duplicate "
        "these today, so never retry automatically -- surface the failure and let the "
        "person decide."
    ),
    "no_automatic_retry": (
        "Never retry automatically. A repeat has a consequence outside the database -- "
        "an alert fires, a lockout counter increments, somebody's phone rings."
    ),
    "one_time_credential": (
        "The response carries a credential that is valid once -- an OTP, a join token, a "
        "rotated refresh token. Retrying invalidates the one you already have. Store the "
        "first response before doing anything else."
    ),
}

ROLLOUT_NOTES: dict[str, str] = {
    "shadow": "reviewed and mounted; the client may build against it.",
    "disabled": (
        "reviewed and mounted, but NOT cleared for client rollout. It answers if you "
        "call it -- confirm with the backend team before shipping a screen on it."
    ),
}


def deref(schema: dict, spec: dict, seen: frozenset[str] = frozenset()) -> dict:
    ref = schema.get("$ref")
    if not ref:
        return schema
    name = ref.rsplit("/", 1)[-1]
    if name in seen:
        return {}
    return deref(spec["components"]["schemas"].get(name, {}), spec, seen | {name})


def example_for(
    schema: dict, spec: dict, depth: int = 0, seen: frozenset[str] = frozenset()
) -> Any:
    """A plausible value for one JSON-Schema node.

    Not a fuzzer: the point is a body a human can edit, so declared examples,
    defaults and the first enum member always win over a synthesised value.
    """
    if not schema or depth > 6:
        return None
    ref = schema.get("$ref")
    if ref:
        name = ref.rsplit("/", 1)[-1]
        if name in seen:
            return None
        return example_for(deref(schema, spec), spec, depth, seen | {name})
    for key in ("example", "default"):
        if key in schema:
            return schema[key]
    if schema.get("examples"):
        return schema["examples"][0]
    if schema.get("enum"):
        return schema["enum"][0]
    for combinator in ("allOf", "oneOf", "anyOf"):
        options = schema.get(combinator)
        if not options:
            continue
        if combinator == "allOf":
            merged: dict[str, Any] = {}
            for option in options:
                part = example_for(option, spec, depth, seen)
                if isinstance(part, dict):
                    merged.update(part)
            return merged or None
        # anyOf/oneOf is how FastAPI spells Optional[T]; take the real branch.
        real = [o for o in options if deref(o, spec).get("type") != "null"]
        return example_for((real or options)[0], spec, depth, seen)

    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if kind == "object" or "properties" in schema:
        properties = schema.get("properties") or {}
        if not properties:
            return {}
        return {name: example_for(sub, spec, depth + 1, seen) for name, sub in properties.items()}
    if kind == "array":
        item = example_for(schema.get("items", {}), spec, depth + 1, seen)
        return [item] if item is not None else []
    if kind == "integer":
        return int(schema.get("minimum") or 1)
    if kind == "number":
        return float(schema.get("minimum") or 1)
    if kind == "boolean":
        return False
    if kind == "string":
        fmt = schema.get("format")
        return {
            "date": "2026-09-05",
            "date-time": "2026-09-05T09:00:00Z",
            "time": "09:00:00",
            "uuid": "00000000-0000-0000-0000-000000000000",
            "email": "patient@example.com",
            "binary": "",
        }.get(fmt, f"<{schema.get('title') or 'string'}>")
    return None


def query_params(operation: dict, spec: dict) -> list[dict]:
    """Every documented query parameter, the optional ones switched off.

    Disabled rather than omitted: the mobile developer can see the whole knob
    panel for a screen without having to open the OpenAPI spec to find it.
    """
    out: list[dict] = []
    for parameter in operation.get("parameters", []):
        if parameter.get("in") != "query":
            continue
        schema = parameter.get("schema", {})
        value = example_for(schema, spec)
        if isinstance(value, (dict, list)):
            value = ""
        if parameter["name"] in ENV_BACKED_QUERY:
            value = "{{" + parameter["name"] + "}}"
        out.append(
            {
                "name": parameter["name"],
                "value": "" if value is None else str(value),
                "enabled": bool(parameter.get("required")),
            }
        )
    return out


def request_body(operation: dict, spec: dict) -> str | None:
    content = (operation.get("requestBody") or {}).get("content") or {}
    schema = (content.get("application/json") or {}).get("schema")
    if schema is None:
        return None
    return json.dumps(example_for(schema, spec), indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. Chaining: the ids a later request needs come from an earlier response
# ---------------------------------------------------------------------------

# Without these the collection is 146 URLs; with them it is a run. Each snippet
# is written defensively -- an empty list on a fresh account must not throw and
# abort the runner, it must simply leave the variable alone.
CAPTURE_HELPER = """const first = (v) => Array.isArray(v) ? v[0] : undefined;
const pick = (o, ...keys) => { for (const k of keys) { if (o && o[k] !== undefined && o[k] !== null) return o[k]; } };
const save = (name, value) => { if (value !== undefined && value !== null) bru.setEnvVar(name, String(value)); };"""

CAPTURES: dict[str, str] = {
    "POST /api/auth/login": """// One login fills the token every other request in this collection reads.
const body = res.getBody() || {};
const role = body.role || "patient";
bru.setEnvVar("accessToken", body.access_token);
bru.setEnvVar("refreshToken", body.refresh_token);
bru.setEnvVar(role + "AccessToken", body.access_token);
bru.setEnvVar(role + "RefreshToken", body.refresh_token);
if (body.user_id) bru.setEnvVar(role + "UserId", String(body.user_id));
if (body.current_clinic_slug) bru.setEnvVar("clinicSlug", body.current_clinic_slug);
console.log("signed in as " + role + ", token valid " + body.expires_in + "s");""",
    "POST /api/auth/refresh": """const body = res.getBody() || {};
if (body.access_token) {
  bru.setEnvVar("accessToken", body.access_token);
  bru.setEnvVar("refreshToken", body.refresh_token);
  const role = body.role || "patient";
  bru.setEnvVar(role + "AccessToken", body.access_token);
  bru.setEnvVar(role + "RefreshToken", body.refresh_token);
}""",
    "GET /api/patient/home": """const b = res.getBody() || {};
save("patientId", pick(b.patient || {}, "id", "patient_id") ?? pick(b, "patient_id"));""",
    "GET /api/patient/exercises": """const b = res.getBody() || {};
const ex = first(b.exercises) || first(b.tasks) || first(b.items) || first(b);
save("taskId", pick(ex || {}, "task_id", "id"));""",
    "GET /api/dashboard/daily-plan": """const b = res.getBody() || {};
save("planId", pick(b, "plan_id") ?? pick(b.plan || {}, "id", "plan_id"));
const t = first(b.tasks) || first(b.exercises) || first((b.plan || {}).tasks);
save("taskId", pick(t || {}, "task_id", "id"));""",
    "GET /api/patient/plan": """const b = res.getBody() || {};
save("planId", pick(b, "plan_id", "id") ?? pick(b.plan || {}, "id", "plan_id"));""",
    "GET /api/patient-medications/my": """const b = res.getBody() || {};
const m = first(b.medications) || first(b.items) || first(b);
save("medId", pick(m || {}, "id", "med_id", "medication_id"));""",
    "GET /api/patient-vitals/my": """const b = res.getBody() || {};
const v = first(b.vitals) || first(b.items) || first(b);
save("vitalId", pick(v || {}, "id", "vital_id"));""",
    "GET /api/patient/education": """const b = res.getBody() || {};
const e = first(b.items) || first(b.education) || first(b.content) || first(b);
save("educationId", pick(e || {}, "id", "education_id"));""",
    "GET /api/patient/learning/cards": """const b = res.getBody() || {};
const c = first(b.cards) || first(b.items) || first(b);
save("cardId", pick(c || {}, "card_id", "id"));""",
    "GET /api/patient/notifications": """const b = res.getBody() || {};
const n = first(b.notifications) || first(b.items) || first(b);
save("notificationId", pick(n || {}, "id", "notification_id"));""",
    "GET /api/patient/family-access": """const b = res.getBody() || {};
const l = first(b.members) || first(b.links) || first(b.items) || first(b);
save("linkId", pick(l || {}, "link_id", "id"));""",
    "GET /api/teleconsult/my/sessions": """const b = res.getBody() || {};
const s = first(b.sessions) || first(b.items) || first(b);
save("sessionId", pick(s || {}, "id", "session_id"));""",
    "GET /api/nurse-visits/": """const b = res.getBody() || {};
const v = first(b.visits) || first(b.items) || first(b);
save("visitId", pick(v || {}, "id", "visit_id"));""",
    "GET /api/inbox/": """const b = res.getBody() || {};
const i = first(b.items) || first(b.inbox) || first(b);
save("inboxItemType", pick(i || {}, "item_type", "type"));
save("inboxItemId", pick(i || {}, "item_id", "id"));""",
    "GET /api/doctor/patients": """const b = res.getBody() || {};
const p = first(b.patients) || first(b.items) || first(b.results) || first(b);
save("patientId", pick(p || {}, "patient_id", "id"));""",
    "GET /api/doctor/notifications": """const b = res.getBody() || {};
const n = first(b.notifications) || first(b.items) || first(b);
save("notificationId", pick(n || {}, "id", "notification_id"));""",
    "GET /api/caregiver/patients": """const b = res.getBody() || {};
const p = first(b.patients) || first(b.items) || first(b);
save("patientId", pick(p || {}, "patient_id", "id"));""",
    "GET /api/caregiver/notifications": """const b = res.getBody() || {};
const a = first(b.notifications) || first(b.alerts) || first(b.items) || first(b);
save("alertId", pick(a || {}, "id", "alert_id"));""",
}

# Bodies the generated example cannot know: credentials live in .env, and the
# refresh token is whatever the last login returned.
BODY_OVERRIDES: dict[str, str] = {
    "POST /api/auth/refresh": """{
  "refresh_token": "{{refreshToken}}"
}""",
}

# One login per role, because the collection references three different tokens.
# A single "Login" request would leave `{{doctorAccessToken}}` permanently empty
# and every doctor request 401ing for a reason nobody could see.
LOGIN_VARIANTS: tuple[tuple[str, str], ...] = (
    ("Login as patient", "PATIENT"),
    ("Login as doctor", "DOCTOR"),
    ("Login as caregiver", "CAREGIVER"),
)

# The requests that end or start an account lifecycle. Kept in the collection --
# the mobile team has to build these screens -- but sequenced last so a whole-
# collection run does not log itself out halfway through.
DESTRUCTIVE: frozenset[str] = frozenset(
    {
        "POST /api/auth/logout",
        "POST /api/auth/sessions/revoke-others",
        "DELETE /api/auth/sessions/{session_id}",
        "POST /api/auth/register",
        "POST /api/auth/register/verify",
        "POST /api/auth/password/forgot",
        "POST /api/auth/password/verify",
        "POST /api/auth/password/reset",
        "POST /api/auth/password/change",
        "POST /api/auth/setup-password",
        "POST /api/auth/otp/resend",
        "POST /api/patient/emergency-alert",
    }
)


# ---------------------------------------------------------------------------
# 5. .bru serialisation
# ---------------------------------------------------------------------------


def indent(text: str, spaces: int = 2) -> str:
    pad = " " * spaces
    return "\n".join(pad + line if line.strip() else "" for line in text.split("\n"))


def dict_block(name: str, entries: Iterable[tuple[str, str, bool]]) -> str:
    entries = list(entries)
    if not entries:
        return ""
    lines = [f"  {'' if enabled else '~'}{key}:" + (f" {value}" if value != "" else "")
             for key, value, enabled in entries]
    return name + " {\n" + "\n".join(lines) + "\n}\n"


def text_block(name: str, body: str | None) -> str:
    if not body:
        return ""
    return name + " {\n" + indent(body) + "\n}\n"


def bru_request(
    *,
    name: str,
    seq: int,
    method: str,
    url: str,
    body_json: str | None,
    auth: str,
    token: str | None,
    params: list[dict],
    path_params: list[tuple[str, str]],
    script_post: str | None,
    assertions: list[tuple[str, str]],
    docs: str,
) -> str:
    blocks = [
        dict_block("meta", [("name", name, True), ("type", "http", True), ("seq", str(seq), True)]),
        dict_block(
            method.lower(),
            [
                ("url", url, True),
                ("body", "json" if body_json else "none", True),
                ("auth", auth, True),
            ],
        ),
    ]
    blocks.append(
        dict_block("params:query", [(p["name"], p["value"], p["enabled"]) for p in params])
    )
    blocks.append(dict_block("params:path", [(k, v, True) for k, v in path_params]))
    if auth == "bearer" and token:
        blocks.append(dict_block("auth:bearer", [("token", token, True)]))
    blocks.append(text_block("body:json", body_json))
    blocks.append(dict_block("assert", [(k, v, True) for k, v in assertions]))
    blocks.append(text_block("script:post-response", script_post))
    blocks.append(text_block("docs", docs))
    return "\n".join(block for block in blocks if block)


def bru_folder(name: str, seq: int) -> str:
    return dict_block("meta", [("name", name, True), ("seq", str(seq), True)])


# ---------------------------------------------------------------------------
# 6. Docs written into each request
# ---------------------------------------------------------------------------


def captured_by() -> dict[str, str]:
    """variable -> the request whose response fills it in."""
    found: dict[str, str] = {}
    for key, snippet in CAPTURES.items():
        for name in re.findall(r'(?:save|bru\.setEnvVar)\("([A-Za-z0-9_]+)"', snippet):
            found.setdefault(name, key)
    return found


CAPTURED_BY = None  # set in main(), once


def request_docs(
    *, method: str, path: str, operation: dict, meta: dict, token: str | None, spec: dict
) -> str:
    summary = operation.get("summary") or ""
    description = (operation.get("description") or "").strip()
    lines = [f"# {summary}".rstrip(), "", f"`{method} {path}`", ""]
    if description:
        lines += [description, ""]

    if meta["auth_mode"] == "public":
        auth_line = "public - no token"
    elif token:
        auth_line = f"Bearer `{token}`"
    else:
        auth_line = "Bearer `{{accessToken}}` - whichever role signed in last"
    lines += [
        "| | |",
        "|---|---|",
        f"| App | `{meta['application']}` |",
        f"| Role required | `{meta['required_role']}` |",
        f"| Auth | {auth_line} |",
        f"| Route group | `{meta['route_group']}` |",
        f"| Rollout | `{meta['rollout_status']}` - {ROLLOUT_NOTES[meta['rollout_status']]} |",
        "",
        f"**Retry ({meta['retry_class']}).** {RETRY_NOTES[meta['retry_class']]}",
        "",
    ]
    if meta["worker_dependency"] != "none":
        lines += [
            f"**Background work.** Depends on `{meta['worker_dependency']}`. A 2xx means the "
            "request was accepted, not that the push was delivered.",
            "",
        ]

    responses = operation.get("responses") or {}
    if responses:
        lines.append("## Responses")
        for code in sorted(responses, key=lambda c: (not c.isdigit(), c)):
            lines.append(f"- `{code}` {responses[code].get('description', '')}".rstrip())
        lines.append("")

    variables = sorted({PATH_VARS.get(p, "") for p in re.findall(r"\{([a-z_]+)\}", path)} - {""})
    if variables:
        lines.append("## Variables")
        for variable in variables:
            source = (CAPTURED_BY or {}).get(variable.strip("{}"))
            lines.append(
                f"- `{variable}` - filled in by `{source}`"
                if source
                else f"- `{variable}` - set it in the environment"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# 7. Collection scaffolding
# ---------------------------------------------------------------------------

COLLECTION_BRU = """auth {
  mode: bearer
}

auth:bearer {
  token: {{accessToken}}
}

headers {
  Accept: application/json
  X-Clinic-Slug: {{clinicSlug}}
}

script:post-response {
  // One place to explain the two failures that cost a mobile developer an
  // afternoon, instead of 146 copies of the same comment.
  if (res.getStatus() === 401) {
    console.log("401 - run '01 Auth and Session > Login' first, or the 30-minute access token expired.");
  }
  if (res.getStatus() === 404 && String(req.getUrl()).includes("api.uzcure.com")) {
    console.log("404 on api.uzcure.com is expected: patient-screen endpoints are mounted ONLY on the mobile service. Switch the environment.");
  }
}

tests {
  test("the service answered without a server error", function () {
    expect(res.getStatus()).to.be.below(500);
  });

  test("a JSON body parsed", function () {
    if (res.getStatus() === 204 || !res.getBody()) return;
    expect(res.getBody()).to.not.equal(null);
  });
}

docs {
  # UzCure Mobile API

  Every request the patient, doctor and caregiver apps are allowed to call --
  generated from `app/bootstrap/mobile_routes.py`, the same manifest the deployed
  service mounts.

  ## Start here
  1. Pick an environment (top right). `Local` needs the API running on port 8000.
  2. Copy `.env.example` to `.env` and fill in the phone numbers and passwords.
  3. Run `01 Auth and Session > Login`. It stores the token every other request uses.
  4. Run the relevant list/create request to capture a record ID before sending a dependent request.

  Fresh collections scaffold only Local. Add a separately verified isolated staging
  environment yourself; inherited environment files are never overwritten.

  ## Two things that surprise everyone
  - **These endpoints are mobile-only.** `api.uzcure.com` returns 404 for
    `/api/patient/*`. The mobile service is a separate deployment of the same image
    with a smaller route table.
  - **The access token lasts 30 minutes.** When requests start returning 401, send
    Login again (or `Refresh access token`).

  Current guide: `Bruno/README.md`. Older mobile guides are historical context.
}
"""

BRUNO_JSON = {
    "version": "1",
    "name": "UzCure Mobile API",
    "type": "collection",
    "ignore": ["node_modules", ".git", ".env"],
    "presets": {"requestType": "http", "requestUrl": "{{baseUrl}}"},
}

ENVIRONMENTS: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "Local",
        {
            "baseUrl": "http://localhost:8000",
            "clinicSlug": "default",
            "lang": "uz",
        },
        "Your machine. Start the mobile service with ./start-mobile.sh (port 8000).",
    ),
)

# List/create responses capture IDs. A fresh request must never presume a live row.
ID_SEEDS: dict[str, str] = {
    "patientId": "",
    "planId": "",
    "taskId": "",
    "medId": "",
    "vitalId": "",
    "sessionId": "",
    "notificationId": "",
    "alertId": "",
    "linkId": "",
    "educationId": "",
    "cardId": "",
    "visitId": "",
    "inboxItemType": "notification",
    "inboxItemId": "",
    "labTestName": "hemoglobin",
}

TOKEN_SEEDS: tuple[str, ...] = (
    "accessToken",
    "refreshToken",
    "patientAccessToken",
    "patientRefreshToken",
    "doctorAccessToken",
    "doctorRefreshToken",
    "caregiverAccessToken",
    "caregiverRefreshToken",
    "patientUserId",
    "doctorUserId",
    "caregiverUserId",
)


def environment_bru(name: str, base: dict[str, str], note: str) -> str:
    """Bruno's environment grammar has no comments, so the note is a disabled var.

    It still shows in the environment editor, which is where someone about to
    point the collection at production will actually be looking.
    """
    lines = [f"  ~README: {note}"] if note else []
    lines += [f"  {key}:" + (f" {value}" if value != "" else "") for key, value in base.items()]
    # Written by Login; left blank on purpose.
    lines += [f"  {key}:" for key in TOKEN_SEEDS]
    # Written by the list endpoints; edit to pin one.
    lines += [f"  {key}:" + (f" {value}" if value != "" else "") for key, value in ID_SEEDS.items()]
    # CRON_SECRET, for the commit_sha in /health. Optional.
    lines.append("  ~internalProbe:")
    return "vars {\n" + "\n".join(lines) + "\n}\n"


ENV_EXAMPLE = """# Copy to Bruno/.env and fill in. Bruno reads this file automatically and
# exposes each value as {{process.env.NAME}}. It is gitignored -- credentials
# never belong in an environment file, which IS committed.

PATIENT_PHONE=+998900000001
PATIENT_PASSWORD=

DOCTOR_PHONE=+998900000002
DOCTOR_PASSWORD=

CAREGIVER_PHONE=+998900000003
CAREGIVER_PASSWORD=
"""

GITIGNORE = """.env
*.log
results.json
"""


# ---------------------------------------------------------------------------
# 8. Generate
# ---------------------------------------------------------------------------


# Exactly what this script owns. The collection is tracked with its API owner,
# so a plain source archive includes it. The developer's `.env`, README,
# environments and Sandbox remain human-owned and survive regeneration.
#
# This was once "delete everything except environments/", which quietly removed
# the README on the next run -- and would have deleted the submodule's `.git` the
# moment the collection became a separate repo. An allowlist cannot do that.
GENERATED_FILES: tuple[str, ...] = ("bruno.json", "collection.bru", ".env.example", ".gitignore")

SANDBOX = "99 Sandbox"

_GENERATED_DIR = re.compile(r"^\d{2} ")


def clear_generated(output: Path = OUT) -> None:
    """Remove the previous generation, and nothing else."""
    if not output.exists():
        return
    for child in output.iterdir():
        # Matched by NAMING convention, not by the current TOP_LEVEL list, so a
        # folder that was renamed here does not linger as a ghost duplicate.
        # Sandbox shares the convention and is explicitly spared -- it is the one
        # numbered folder a human owns.
        if child.is_dir() and child.name != SANDBOX and _GENERATED_DIR.match(child.name):
            shutil.rmtree(child)
    for name in GENERATED_FILES:
        (output / name).unlink(missing_ok=True)


def write_sandbox(output: Path = OUT) -> None:
    """A folder the generator never overwrites, for requests people add by hand."""
    directory = output / SANDBOX
    if directory.exists():
        return
    directory.mkdir(parents=True)
    (directory / "folder.bru").write_text(bru_folder(SANDBOX, 99), encoding="utf-8", newline="\n")
    (directory / "README.md").write_text(
        "Your own requests go here.\n\n"
        "`scripts/generate_bruno_collection.py` rewrites every other folder in this\n"
        "collection and leaves this one alone, so anything you add survives a\n"
        "regeneration. Copy a generated request in as a starting point.\n",
        encoding="utf-8", newline="\n",
    )


def sanitize(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 _().,-]", " ", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:80] or "request"


def token_for(required_role: str) -> tuple[str, str | None]:
    if required_role == "public":
        return "none", None
    if required_role == "authenticated":
        # Inherits the collection's {{accessToken}}: whoever signed in last.
        return "inherit", None
    return "bearer", f"{{{{{required_role}AccessToken}}}}"


def generate(output: Path = OUT) -> int:
    global CAPTURED_BY
    CAPTURED_BY = captured_by()
    spec = build_spec()
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    meta_by_op = {(o["method"], o["path"]): o for o in contract["operations"]}

    operations: list[tuple[str, str, dict]] = []
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method in HTTP_METHODS:
                operations.append((method.upper(), path, operation))

    missing = {(m, p) for m, p, _ in operations} - set(meta_by_op)
    if missing:
        raise SystemExit(f"not in the contract: {sorted(missing)}")

    clear_generated(output)
    output.mkdir(parents=True, exist_ok=True)

    (output / "bruno.json").write_text(json.dumps(BRUNO_JSON, indent=2) + "\n", encoding="utf-8", newline="\n")
    (output / "collection.bru").write_text(COLLECTION_BRU, encoding="utf-8", newline="\n")
    (output / ".env.example").write_text(ENV_EXAMPLE, encoding="utf-8", newline="\n")
    (output / ".gitignore").write_text(GITIGNORE, encoding="utf-8", newline="\n")

    environments = output / "environments"
    environments.mkdir(exist_ok=True)
    for name, base, note in ENVIRONMENTS:
        target = environments / f"{name}.bru"
        if not target.exists():
            target.write_text(environment_bru(name, base, note), encoding="utf-8", newline="\n")

    # --- folders -----------------------------------------------------------
    for name, seq in TOP_LEVEL:
        directory = output / name
        directory.mkdir(exist_ok=True)
        (directory / "folder.bru").write_text(bru_folder(name, seq), encoding="utf-8", newline="\n")
    for top, rules in (
        ("02 Patient App", PATIENT_FOLDERS),
        ("03 Doctor App", DOCTOR_FOLDERS),
        ("05 Shared", SHARED_FOLDERS),
    ):
        for index, (name, _) in enumerate(rules, start=1):
            directory = output / top / name
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "folder.bru").write_text(bru_folder(name, index), encoding="utf-8", newline="\n")

    # --- health, which is deliberately absent from the OpenAPI schema ------
    write_health(output / "00 Service Health")
    write_sandbox(output)

    # --- one .bru per operation -------------------------------------------
    buckets: dict[tuple[str, str | None], list[tuple[str, str, dict]]] = {}
    for method, path, operation in operations:
        meta = meta_by_op[(method, path)]
        buckets.setdefault(folder_for(meta["application"], path), []).append(
            (method, path, operation)
        )

    written = 0
    for (top, sub), items in sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        directory = output / top / sub if sub else output / top
        if top == "01 Auth and Session":
            order = {key: i for i, key in enumerate(AUTH_ORDER)}
            items.sort(key=lambda t: order.get(f"{t[0]} {t[1]}", 999))
        else:
            items.sort(key=lambda t: (f"{t[0]} {t[1]}" in DESTRUCTIVE, t[1], t[0] != "GET", t[0]))
        # One entry per FILE, not per operation: login expands into three.
        planned: list[tuple[str, str, dict, str | None]] = []
        for method, path, operation in items:
            if f"{method} {path}" == "POST /api/auth/login":
                planned += [(method, path, operation, role) for _, role in LOGIN_VARIANTS]
            else:
                planned.append((method, path, operation, None))

        used_names: set[str] = set()
        for seq, (method, path, operation, variant) in enumerate(planned, start=1):
            meta = meta_by_op[(method, path)]
            key = f"{method} {path}"
            auth, token = token_for(meta["required_role"])
            if variant:
                name = next(n for n, role in LOGIN_VARIANTS if role == variant)
            else:
                name = sanitize(operation.get("summary") or f"{method} {path}")
            if name in used_names:
                name = sanitize(f"{name} ({method} {path.rsplit('/', 1)[-1]})")
            used_names.add(name)

            params = query_params(operation, spec)
            enabled = [p for p in params if p["enabled"]]
            query = "&".join(f"{p['name']}={p['value']}" for p in enabled)
            url = "{{baseUrl}}" + path + (f"?{query}" if query else "")
            for placeholder, variable in PATH_VARS.items():
                url = url.replace("{" + placeholder + "}", variable)

            if variant:
                body = (
                    "{\n"
                    f'  "phone": "{{{{process.env.{variant}_PHONE}}}}",\n'
                    f'  "password": "{{{{process.env.{variant}_PASSWORD}}}}"\n'
                    "}"
                )
            else:
                body = BODY_OVERRIDES.get(key, request_body(operation, spec))
            assertions = [("res.status", "eq 200")] if key == "POST /api/auth/login" else []
            capture = CAPTURES.get(key)
            script = f"{CAPTURE_HELPER}\n\n{capture}" if capture else None

            content = bru_request(
                name=name,
                seq=seq,
                method=method,
                url=url,
                body_json=body,
                auth=auth,
                token=token,
                params=params,
                path_params=[
                    (p, PATH_VARS.get(p, "{{" + p + "}}"))
                    for p in re.findall(r"\{([a-z_]+)\}", path)
                ],
                script_post=script,
                assertions=assertions,
                docs=request_docs(
                    method=method, path=path, operation=operation, meta=meta, token=token, spec=spec
                ),
            )
            (directory / f"{name}.bru").write_text(content, encoding="utf-8", newline="\n")
            written += 1

    print(f"wrote {written} request files + 3 health probes into {output}")
    return 0


def generated_bytes(output: Path) -> dict[str, bytes]:
    """The owned artifact only: local environments and Sandbox are not a drift."""
    if not output.is_dir():
        return {}
    found = {}
    for path in output.rglob("*"):
        relative = path.relative_to(output)
        owned = (len(relative.parts) == 1 and relative.name in GENERATED_FILES) or (
            relative.parts[0] != SANDBOX and bool(_GENERATED_DIR.match(relative.parts[0]))
        )
        if owned and path.is_file():
            if path.is_symlink():
                raise ValueError(f"generated artifact must not be a symlink: {relative.as_posix()}")
            found[relative.as_posix()] = path.read_bytes()
    return found


def collection_differences(actual: Path, expected: Path) -> list[str]:
    existing, generated = generated_bytes(actual), generated_bytes(expected)
    differences = []
    for name in existing.keys() | generated.keys():
        if name not in existing:
            differences.append(f"missing: {name}")
        elif name not in generated:
            differences.append(f"extra: {name}")
        elif existing[name] != generated[name]:
            differences.append(f"changed: {name}")
    return sorted(differences)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--check", action="store_true", help="regenerate separately and refuse committed artifact drift")
    args = parser.parse_args(argv)
    if not args.check:
        return generate(args.output)
    with tempfile.TemporaryDirectory(prefix="bruno-artifact-") as directory:
        expected = Path(directory)
        generate(expected)
        differences = collection_differences(args.output, expected)
    if differences:
        print("Bruno artifact is missing or stale; regenerate and review its diff:", file=sys.stderr)
        print("\n".join(differences), file=sys.stderr)
        return 1
    print("Bruno artifact matches the selected API composition and reviewed contract")
    return 0


HEALTH_REQUESTS: tuple[tuple[str, str, str, str], ...] = (
    (
        "Liveness",
        "/health/live",
        "Is the process up? Answers before the database is reachable, so a 200 here "
        "with a 503 from readiness means the container booted but cannot serve.",
        "",
    ),
    (
        "Health",
        "/health",
        "Service identity. With the internal probe header it also returns `commit_sha`, "
        "which is the only reliable way to tell WHICH build answered you -- the old "
        "container keeps serving for a minute or two after a deploy.",
        "internalProbe",
    ),
    (
        "Readiness",
        "/health/ready",
        "503 until the migration head matches, the shared rate limiter is reachable and "
        "the database pool budget fits. If the app is behaving strangely, check this first.",
        "internalProbe",
    ),
)


def write_health(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "folder.bru").write_text(bru_folder("00 Service Health", 1), encoding="utf-8", newline="\n")
    for seq, (name, path, note, probe) in enumerate(HEALTH_REQUESTS, start=1):
        headers = (
            dict_block("headers", [("X-Internal-Probe", "{{internalProbe}}", True)])
            if probe
            else ""
        )
        docs = (
            f"# {name}\n\n`GET {path}`\n\n{note}\n\n"
            "Not in the OpenAPI schema (`include_in_schema=False`) and not in the mobile "
            "contract -- these are operational probes, not app endpoints.\n"
        )
        blocks = [
            dict_block(
                "meta", [("name", name, True), ("type", "http", True), ("seq", str(seq), True)]
            ),
            dict_block(
                "get",
                [
                    ("url", "{{baseUrl}}" + path, True),
                    ("body", "none", True),
                    ("auth", "none", True),
                ],
            ),
            headers,
            text_block("docs", docs),
        ]
        (directory / f"{name}.bru").write_text("\n".join(b for b in blocks if b), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
