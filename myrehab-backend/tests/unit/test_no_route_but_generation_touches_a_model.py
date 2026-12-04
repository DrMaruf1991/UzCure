"""Exactly one route launches paid model work: POST /plans/jobs.

POST /plans/readiness ran the incumbent interpreter as a separate paid call
from the input screen — a fourth call outside the three-call contract, with a
12 s client timeout in front of a ~50 s answer. POST /plans/jobs/{id}/
resolve-context launched a whole second generation from a fourth screen.
Both are gone (2026-09-05). This asserts the condition on the router itself,
so the next convenience endpoint that builds an LLM provider fails here.
"""
from __future__ import annotations

import inspect

from app.features.plan_generation.api import routes


def test_the_readiness_and_reconciliation_routes_do_not_exist():
    paths = {getattr(route, "path", "") for route in routes.router.routes}
    assert not any(p.endswith("/readiness") for p in paths), paths
    assert not any(p.endswith("/resolve-context") for p in paths), paths
    assert not hasattr(routes, "assess_generation_readiness")
    assert not hasattr(routes, "resolve_clinical_context")


def test_no_route_builds_a_model_provider_or_interpreter():
    src = inspect.getsource(routes)
    body = src.split("\nrouter = APIRouter()", 1)[1]
    for forbidden in ("build_llm_provider(", "LLMEvidenceSafetyInterpreter(", ".interpret("):
        assert forbidden not in body, f"a route calls {forbidden!r}; only the worker may spend on a model"
