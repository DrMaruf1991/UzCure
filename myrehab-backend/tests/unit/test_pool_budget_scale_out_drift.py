"""Scaling out must not silently re-create the connection overcommit (RC-45).

The pool is sized from DB_EXPECTED_INSTANCES. That is a hand-set number, and it
is the SAME class of defect as DB_MAX_CONNECTIONS=859 against a server that
allowed 50 (RC-43): an assumption that can drift from reality, where the drift
is only discovered as HTTP 500s under load.

Adding a second App Service instance doubles real demand while the app still
believes it is alone. At the production shape on 2026-08-31 --
50 max_connections, 4 workers, 5+3 pools -- one instance needs 40 of 50. A
second instance needs 80, and the database has 50.

The app already KNOWS both numbers and never compared them:

  * `app/core/rate_middleware.py:524` `_observed_instances()` returns the live
    instance count from a shared heartbeat table;
  * `compute_pool_budget()` returns the count the pool was sized for.

So the platform can state its own condition on every request instead of waiting
for the failure. These tests pin that comparison.
"""

from __future__ import annotations

from app.db.database import compute_pool_budget, evaluate_pool_budget_against_server


def _budget(monkeypatch, *, max_conn=50, instances=1, workers=4, reserved=8, processes=None):
    monkeypatch.delenv("DB_EXPECTED_PROCESSES", raising=False)
    monkeypatch.setenv("DB_MAX_CONNECTIONS", str(max_conn))
    monkeypatch.setenv("DB_EXPECTED_INSTANCES", str(instances))
    monkeypatch.setenv("WEB_CONCURRENCY", str(workers))
    monkeypatch.setenv("DB_RESERVED_CONNECTIONS", str(reserved))
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "postgres")
    if processes is not None:
        monkeypatch.setenv("DB_EXPECTED_PROCESSES", str(processes))
    return compute_pool_budget()


def test_fleet_override_keeps_local_scale_available_for_diagnostics(monkeypatch) -> None:
    budget = _budget(monkeypatch, instances=2, workers=3, processes=7)

    assert budget["processes"] == 7
    assert budget["instances"] == 2
    assert budget["workers"] == 3
    assert budget["process_source"] == "fleet_override"


def test_the_budget_reports_the_scale_it_was_sized_for(monkeypatch) -> None:
    """Without these, no consumer can compare assumption against reality."""
    budget = _budget(monkeypatch, instances=2, workers=4)
    assert budget["instances"] == 2
    assert budget["workers"] == 4
    assert budget["processes"] == 8


def test_running_more_instances_than_configured_is_DETECTED(monkeypatch) -> None:
    """THE REGRESSION. One instance fits; a second silently doubles demand."""
    budget = _budget(monkeypatch, max_conn=50, instances=1, workers=4)
    assert evaluate_pool_budget_against_server(budget, 50)["fits"] is True

    scaled = evaluate_pool_budget_against_server(budget, 50, observed_instances=2)
    assert scaled["observed_instances"] == 2
    assert scaled["understates_instances"] is True
    assert scaled["worst_case_at_observed_scale"] > scaled["worst_case_total"]
    assert scaled["fits"] is False, "a second instance must not look safe"


def test_matching_scale_is_unchanged(monkeypatch) -> None:
    budget = _budget(monkeypatch, max_conn=50, instances=1, workers=4)
    at_one = evaluate_pool_budget_against_server(budget, 50, observed_instances=1)
    assert at_one["understates_instances"] is False
    assert at_one["fits"] is True
    assert at_one["worst_case_at_observed_scale"] == at_one["worst_case_total"]


def test_an_unavailable_instance_count_never_raises_a_false_alarm(monkeypatch) -> None:
    """`_observed_instances()` returns 0 when the shared table is unreachable.

    Treating 0 as "zero instances" would report a fault whenever the counter is
    unavailable, which is exactly when the platform is least able to act on it.
    """
    budget = _budget(monkeypatch, max_conn=50, instances=1, workers=4)
    for unavailable in (0, None):
        report = evaluate_pool_budget_against_server(budget, 50, observed_instances=unavailable)
        assert report["understates_instances"] is False
        assert report["fits"] is True


def test_scaling_IN_does_not_relax_the_verdict(monkeypatch) -> None:
    """Fewer live instances than configured is safe, and must not be used to
    excuse a configuration that does not fit at its own declared scale."""
    budget = _budget(monkeypatch, max_conn=20, instances=4, workers=4)
    strict = evaluate_pool_budget_against_server(budget, 20)
    relaxed = evaluate_pool_budget_against_server(budget, 20, observed_instances=1)
    assert relaxed["fits"] == strict["fits"]
    assert relaxed["understates_instances"] is False


def test_the_report_still_carries_the_server_comparison(monkeypatch) -> None:
    """RC-43's fields must survive: both drifts are reported together."""
    budget = _budget(monkeypatch, max_conn=859, instances=1, workers=4)
    report = evaluate_pool_budget_against_server(budget, 50, observed_instances=2)
    assert report["configured_max_connections"] == 859
    assert report["actual_max_connections"] == 50
    assert report["overstates_capacity"] is True
    assert report["understates_instances"] is True
    assert report["fits"] is False


def test_health_reports_the_observed_scale() -> None:
    """The condition must reach /health, or nothing asserts on it."""
    import inspect

    from app import main

    source = inspect.getsource(main._db_pool_budget_condition)
    assert "observed_instances" in source
