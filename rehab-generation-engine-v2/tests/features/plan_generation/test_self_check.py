"""The self-reports must be ASSERTED, not merely emitted.

WHY THIS FILE EXISTS
--------------------
`__meta.language` states a condition — and nothing ever evaluated it. That left
the last mile to a human reading JSON, which is how every defect in this
feature has actually been found: by eye, by luck, one job at a time. A
description nobody checks is not an assertion. `language.consistent` false
("uz-cyrl" truncated to "uz-cy" in the DB) sat in a real job result unnoticed.

The incumbent's `__meta.budget` report is gone (review M7): it compared the sum
of every call's latency with the per-call ceiling and escalated slow but
healthy three-layer plans.

`__meta.self_check.ok` collapses all of it to one boolean any caller can assert
without knowing the internals. These tests exist to prove it goes FALSE when the
system is actually broken — a check that always says "ok" is worse than none,
because it converts an unknown into a false assurance.
"""

from __future__ import annotations

from app.features.plan_generation.jobs.worker import _self_check


def test_a_healthy_generation_reports_ok_and_names_what_it_checked():
    report = _self_check({"language": {"consistent": True, "mismatches": []}})

    assert report["ok"] is True
    assert report["violations"] == []
    # "ok" must never be readable as "everything is fine" when a report was
    # simply absent — it says which ones it actually looked at.
    assert report["checked"] == ["language"]


def test_language_drift_trips_the_check():
    report = _self_check(
        {"language": {"consistent": False, "mismatches": ["stamped=uz-cy requested=uz-cyrl"]}}
    )

    assert report["ok"] is False
    assert report["violations"][0]["code"] == "language_inconsistent"
    assert "uz-cy" in report["violations"][0]["detail"][0]


def test_a_stored_budget_report_is_no_longer_judged():
    """A result written before M7 still carries `budget`; it is not a check."""
    report = _self_check({"budget": {"matches": False, "headroom_s": -12.4}})

    assert report == {"ok": True, "violations": [], "checked": []}


def test_a_missing_report_is_not_silently_treated_as_passing():
    """Absence must be visible as absence.

    A legacy call site omits `language`. That is honest, but the check must not
    let an empty meta read as a clean bill of health — `checked` stays empty so
    the caller can tell "nothing was wrong" from "nothing was examined".
    """
    report = _self_check({})

    assert report["ok"] is True
    assert report["checked"] == [], "an empty meta must not claim to have checked anything"


def test_a_slow_but_healthy_plan_is_not_escalated_as_self_check_failed(monkeypatch):
    """The incumbent's budget report compared the SUM of every call's latency
    with the per-call provider ceiling, so a healthy three-layer plan whose
    calls took eleven minutes between them read as `budget_exceeded` and was
    escalated `plan_self_check_failed` (review M7)."""
    from dataclasses import replace

    from app.features.plan_generation.jobs import worker
    from tests.features.plan_generation.jobs.test_worker import _good_outcome

    monkeypatch.setattr(
        worker, "resolve_timeout_budget", lambda: ("gpt-5.5", (1020, 660), "actual_model")
    )
    outcome = replace(_good_outcome(), llm_latency_ms=700_000)

    meta = worker._outcome_to_result(outcome)["__meta"]

    assert meta["self_check"]["ok"] is True, meta["self_check"]["violations"]
    assert "plan_self_check_failed" not in [r.get("code") for r in meta["escalation_reasons"]]
