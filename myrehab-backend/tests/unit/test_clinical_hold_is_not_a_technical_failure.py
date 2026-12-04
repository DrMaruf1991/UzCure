"""A clinical stop and a technical crash must never look the same.

The canonical spec (§19) names four terminal states and forbids conflating
them. The backend already KNEW the difference — `generation_episode` classifies
every failure code, and `job_repo.mark_failed` stores `failure_class` on every
failure. It simply never left the database: the field appeared ZERO times in
`api/schemas.py` and `api/routes.py`.

So `LATERALITY_MISMATCH` — a wrong-side never-event, classified `clinical` —
reached the doctor as the same red "stopped before a plan was written" pill as
an `UNEXPECTED_ERROR` crash, beside a retry affordance. Retrying a laterality
contradiction is exactly the wrong clinical action.
"""

from __future__ import annotations

import pathlib
import re

from app.services.generation_episode import class_for_code

_API = pathlib.Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation" / "api"


def test_a_wrong_side_contradiction_is_classified_clinical_not_transient():
    assert class_for_code("LATERALITY_MISMATCH") == "clinical"


def test_a_provider_stall_is_classified_transient():
    assert class_for_code("PROVIDER_TIMEOUT") == "transient"
    assert class_for_code("PROVIDER_RATE_LIMIT") == "transient"


def test_the_two_do_not_share_a_class():
    """The whole point: retry advice must differ between them."""
    assert class_for_code("LATERALITY_MISMATCH") != class_for_code("PROVIDER_TIMEOUT")


def test_an_unknown_code_is_reported_unknown_not_guessed():
    assert class_for_code("SOMETHING_NOBODY_MAPPED") is None


def test_the_api_actually_returns_the_class():
    schema = (_API / "schemas.py").read_text(encoding="utf-8")
    routes = (_API / "routes.py").read_text(encoding="utf-8")
    assert re.search(r"^\s*failure_class:", schema, re.M), (
        "JobStatusResponse must expose failure_class, or the doctor's screen "
        "cannot distinguish a clinical hold from a crash"
    )
    assert "failure_class=record.failure_class" in routes, (
        "the status route must return it; computing and storing it is useless "
        "if it never reaches the client"
    )
