"""The mobile composition root must be an explicit, reviewed route surface."""

import json
from pathlib import Path

from fastapi import FastAPI

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "mobile-api-contract.json"


def _mobile_paths() -> set[str]:
    from app.bootstrap.mobile_routes import register_mobile_routes

    app = FastAPI()
    register_mobile_routes(app)
    return set(app.openapi()["paths"])


def _mobile_operations() -> set[tuple[str, str]]:
    from app.bootstrap.mobile_routes import register_mobile_routes

    app = FastAPI()
    register_mobile_routes(app)
    operations: set[tuple[str, str]] = set()
    for path, path_item in app.openapi()["paths"].items():
        for method in path_item:
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                operations.add((method.upper(), path))
    return operations


def test_mobile_router_manifest_registers_a_non_empty_clinical_surface() -> None:
    """Removing or emptying the manifest would produce a green but useless service."""
    from app.bootstrap.mobile_routes import (
        MOBILE_ROUTER_REGISTRATIONS,
        register_mobile_routes,
    )

    app = FastAPI()
    register_mobile_routes(app)
    paths = set(app.openapi()["paths"])
    assert MOBILE_ROUTER_REGISTRATIONS
    assert "/api/auth/login" in paths
    assert "/api/dashboard/daily-plan" in paths
    assert "/api/patient/home" in paths
    assert "/api/doctor/today" in paths


def test_mobile_surface_excludes_unreviewed_and_worker_coupled_routes() -> None:
    """Mounting broad source routers must not leak web-only or coupled operations."""
    paths = _mobile_paths()

    forbidden_paths = {
        "/api/auth/workspace-access",
        "/api/doctor/activity-feed/export.csv",
        "/api/doctor/audit/activity/export.csv",
        "/api/doctor/audit/finance/export.csv",
        "/api/doctor/plan-workspace",
        "/api/devices",
        "/api/messages/ws",
        "/api/admin/users",
        "/api/internal/rewards",
    }
    assert paths.isdisjoint(forbidden_paths)
    assert not any(path.startswith("/api/admin") for path in paths)
    assert not any(path.startswith("/api/internal") for path in paths)
    assert not any(path.startswith("/api/cron") for path in paths)


def test_mobile_openapi_exactly_matches_the_reviewed_contract() -> None:
    """Adding or removing a mounted operation requires an explicit contract review."""
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    reviewed = {(item["method"], item["path"]) for item in contract["operations"]}

    assert reviewed == _mobile_operations()


def test_every_contract_operation_has_bounded_security_and_rollout_metadata() -> None:
    """An operation without ownership/retry metadata cannot enter a rollout cohort."""
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    required = {
        "application",
        "transport",
        "method",
        "path",
        "route_group",
        "auth_mode",
        "required_role",
        "migration_phase",
        "worker_dependency",
        "storage_dependency",
        "retry_class",
        "rollout_status",
    }
    allowed_groups = {
        "shared_auth",
        "patient_read",
        "patient_write",
        "doctor_read",
        "doctor_write",
        # The caregiver app is a third client, not a variant of the other two:
        # its whole surface is scoped by CaregiverLink permissions rather than
        # by ownership or assignment. Folding it into "patient_read" would have
        # made the manifest describe the wrong tenancy rule.
        "caregiver_read",
        "caregiver_write",
        # The inbox and the nurse-visit list answer the SAME operation
        # differently depending on who calls it — a patient sees their own
        # rows, a doctor sees their caseload, a nurse sees neither. Filing them
        # under "patient_read" or "doctor_read" would name a tenancy rule that
        # is not the one the handler applies.
        "shared_read",
        "shared_write",
        "device_sync",
    }
    allowed_retry = {
        "safe_client_retry",
        "server_idempotent",
        "one_time_credential",
        "no_automatic_retry",
        "requires_idempotency_key",
    }

    for operation in contract["operations"]:
        assert required <= operation.keys(), operation
        assert operation["application"] in {"doctor", "patient", "caregiver", "shared"}
        assert operation["transport"] == "http"
        assert operation["route_group"] in allowed_groups
        assert operation["auth_mode"] in {"public", "bearer"}
        assert operation["required_role"] in {
            "public",
            "authenticated",
            "doctor",
            "patient",
            "caregiver",
        }
        assert operation["migration_phase"] in {"phase_1", "phase_3"}
        assert operation["worker_dependency"] in {"none", "notification_delivery"}
        assert operation["storage_dependency"] in {"database", "shared_volume"}
        # A shared volume is a deployment promise (one UPLOAD_ROOT across the web
        # and mobile processes); keep it to the reviewed chat-attachment routes.
        if operation["storage_dependency"] == "shared_volume":
            assert operation["path"].startswith("/api/messages/")
        assert operation["retry_class"] in allowed_retry
        assert operation["rollout_status"] in {"shadow", "disabled"}


def test_the_messages_websocket_never_reaches_the_mobile_service() -> None:
    """A websocket is invisible to every other check in this file.

    `_mobile_paths` reads `app.openapi()`, and OpenAPI has no concept of a
    websocket — so `/api/messages/ws` sitting in `forbidden_paths` above proves
    nothing, and the contract lock cannot see it either. Now that `messages` is
    mounted, that blind spot is one `_without_operations` away from shipping a
    socket this service does not run: that helper's filter only inspects
    `APIRoute`, so it passes websockets through untouched.

    Inspecting the route objects is the only check that actually looks.
    """
    from fastapi.routing import APIWebSocketRoute

    from app.bootstrap.mobile_routes import register_mobile_routes

    app = FastAPI()
    register_mobile_routes(app)

    sockets = [r.path for r in app.routes if isinstance(r, APIWebSocketRoute)]
    assert sockets == []


def test_broad_web_routers_contribute_only_their_reviewed_patient_routes() -> None:
    """Six web routers are mounted for a minority of their routes.

    Each of these is a real operation in the source module that must NOT be on
    a phone: a clinician's review queue, another patient's conversation, the
    visiting nurse's write workflow, the whole teleconsult scheduling surface,
    and the caregiver management writes. They are absent because
    `_only_operations` names what to keep — if that ever becomes an
    exclude-list, this test is what fails.
    """
    operations = _mobile_operations()

    assert operations.isdisjoint(
        {
            # checkin: the clinician's queue and caseload reads
            ("GET", "/api/checkin/pending"),
            ("GET", "/api/checkin/patient/{patient_id}"),
            # messages: editing or deleting a sent clinical message
            ("PUT", "/api/messages/{message_id}"),
            ("DELETE", "/api/messages/{message_id}"),
            # inbox: doctor-only alert resolution
            ("POST", "/api/inbox/{item_type}/{item_id}/resolve"),
            ("POST", "/api/inbox/{item_type}/{item_id}/archive"),
            # nurse-visits: the visiting nurse's write workflow
            ("POST", "/api/nurse-visits/"),
            ("PATCH", "/api/nurse-visits/{visit_id}"),
            ("DELETE", "/api/nurse-visits/{visit_id}"),
            ("POST", "/api/nurse-visits/{visit_id}/vitals"),
            ("POST", "/api/nurse-visits/{visit_id}/location"),
            # teleconsult: the DOCTOR's scheduling surface. A phone is where a
            # consult is held; the clinician's calendar is still built on the
            # web. The patient's own request (`POST /book`) is mounted as of
            # v1114 -- see the manifest note and the presence assertion below.
            ("POST", "/api/teleconsult/doctor/sessions"),
            ("PATCH", "/api/teleconsult/doctor/sessions/{session_id}"),
            # caregivers: 13 of its 14 routes, including every write
            ("POST", "/api/caregivers/my/caregivers"),
            ("DELETE", "/api/caregivers/my/caregivers/{caregiver_id}"),
            ("POST", "/api/caregivers/accept"),
            ("GET", "/api/caregivers/dashboard"),
            ("GET", "/api/caregivers/patient/{patient_id}/progress"),
            ("POST", "/api/caregivers/patient/{patient_id}/task/{task_id}/log"),
        }
    )

    # ...and the ones that must be present, so a filter that accidentally
    # returns an EMPTY router still fails.
    assert {
        ("GET", "/api/checkin/today"),
        ("GET", "/api/messages/my"),
        ("POST", "/api/messages/my/send"),
        ("GET", "/api/messages/conversations"),
        ("POST", "/api/messages/send"),
        ("GET", "/api/inbox/"),
        ("GET", "/api/nurse-visits/"),
        ("GET", "/api/teleconsult/my/sessions"),
        # Both halves of the booking handshake: without /book the patient app
        # could join a consult it had no way to ask for, and the doctor's
        # /decision had no mobile-side input to decide on.
        ("POST", "/api/teleconsult/book"),
        ("POST", "/api/teleconsult/doctor/sessions/{session_id}/decision"),
        ("GET", "/api/teleconsult/doctor/sessions"),
        ("GET", "/api/caregivers/my/caregivers"),
    } <= operations


def test_the_doctor_can_act_not_only_read() -> None:
    """A read-only clinical client is a demo, not a tool.

    Before v1113 the doctor surface was 10 reads and 10 writes, and 7 of those
    writes were notification housekeeping — the app could show a doctor their
    whole caseload and let them change a plan in no way at all. Each operation
    below is a decision the doctor screens offer; losing any one of them
    silently returns the app to that state, which no other test in this file
    would notice.
    """
    operations = _mobile_operations()

    assert {
        # sign a plan, or refuse to
        ("POST", "/api/plan-approval/{plan_id}/approve"),
        ("POST", "/api/plan-approval/{plan_id}/reject"),
        ("GET", "/api/plan-approval/validate/{plan_id}"),
        # pause a plan AND resume it. `/lock` shipped without a partner;
        # `/unlock-phase` is a 307 to advance-phase, which moves the patient
        # forward rather than putting the plan back.
        ("POST", "/api/dashboard/lock/{plan_id}"),
        ("POST", "/api/dashboard/unlock/{plan_id}"),
        # open an alert and hand it on
        ("GET", "/api/doctor/notifications/{notification_id}"),
        ("POST", "/api/doctor/notifications/{notification_id}/escalate"),
        # reply to a patient
        ("POST", "/api/messages/send"),
        # release a held result
        ("GET", "/api/patient-labs/pending-review"),
        ("POST", "/api/patient-labs/results/{result_id}/release"),
        # the one patient screen behind a row in the caseload list
        ("GET", "/api/doctor-patient/patient/{patient_id}"),
    } <= operations


def test_mdt_is_mounted_from_the_self_guarded_module() -> None:
    """`mdt.py` must never be the module that supplies the mobile MDT surface.

    All 34 of its handlers take `get_current_user` and rely on a router-level
    `require_roles(...)` that `main.py` applies and this manifest does not.
    Mounting it here would publish a doctor-only collaboration surface to any
    authenticated caller — patients included, who must never learn that an MDT
    discussed them. `mdt_coordination` carries `require_verified_doctor()` on
    every handler, so it survives being mounted without a router-level guard.

    Both modules mount at `/api/mdt`, so the paths alone cannot tell them
    apart; this checks the source.
    """
    from app.bootstrap.mobile_routes import MOBILE_ROUTER_REGISTRATIONS

    mdt_regs = [r for r in MOBILE_ROUTER_REGISTRATIONS if r.prefix == "/api/mdt"]
    assert mdt_regs, "the MDT surface disappeared"
    for reg in mdt_regs:
        for route in reg.router.routes:
            module = getattr(route.endpoint, "__module__", "")
            assert module.endswith("mdt_coordination"), (route.path, module)
