"""Closing the tab does not cancel the generation (owner decision HX C-C2 Gap2).

The doctor expects the plan: a generation is a durable server job, and only an
explicit cancel -- DELETE /jobs/{job_id} -- stops it. No poll, stream, receipt or
disconnect path may cancel a job, in this process or another. Asserted on every
call site in the engine tree, so a future "client lease" cannot slip in unseen.
"""

from __future__ import annotations

import ast
import pathlib

import app as app_package

_CANCELLERS = {"cancel_inflight_job", "cancel"}


def _cancel_call_sites() -> list[tuple[str, str]]:
    """(file, enclosing function) of every job-cancelling call in the engine."""
    root = pathlib.Path(app_package.__file__).resolve().parent
    sites: list[tuple[str, str]] = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(func):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                if name == "cancel_inflight_job":
                    sites.append((path.name, func.name))
                elif name == "cancel" and any(k.arg == "job_id" for k in node.keywords):
                    sites.append((path.name, func.name))
    return sites


def test_only_the_explicit_delete_route_cancels_a_job():
    from app.features.plan_generation.api import routes

    delete_handlers = {
        route.endpoint.__name__
        for route in routes.router.routes
        if "DELETE" in getattr(route, "methods", set()) and route.path.endswith("/jobs/{job_id}")
    }
    assert delete_handlers, "the explicit cancel route is gone"
    sites = _cancel_call_sites()
    assert sites, "no cancel call site found; the scan is broken"
    # The doctor's explicit Reject of a running job stops its paid work too
    # (C7-6): an explicit decision on a route, never a closed tab.
    explicit = {"reject_plan_job"}
    outside = [
        site for site in sites if site[1] not in delete_handlers | explicit | {"cancel_inflight_job"}
    ]
    assert outside == [], f"a job is cancelled outside an explicit doctor route: {outside}"


def test_no_route_watches_for_a_client_disconnect():
    root = pathlib.Path(app_package.__file__).resolve().parent / "features" / "plan_generation"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "is_disconnected" not in text, f"{path.name} reacts to a closed client"
