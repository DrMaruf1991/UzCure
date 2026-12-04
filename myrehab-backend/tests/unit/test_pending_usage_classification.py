from copy import deepcopy
from app.features.plan_generation.application.durable_usage import reconcile_durable_usage
from tests.unit.test_durable_usage_exact_costs import captured_usage


def test_pending_snapshot_can_be_completed_without_sticky_abort_or_pending_count():
    completed, _ = captured_usage()
    pending = deepcopy(completed)
    pending[-1].update(
        outcome="pending", input_tokens=None, output_tokens=None, estimated_cost_usd=None
    )
    first = reconcile_durable_usage(pending, current={}, attempt_no=1)
    bucket = first["by_stage"][pending[-1]["stage"]]
    assert bucket["pending_calls"] == 1
    assert bucket["aborted_calls"] == 0
    assert bucket["physical_calls"] == 1
    assert bucket["unknown_usage_calls"] == 1
    final = reconcile_durable_usage(
        completed, current={}, attempt_no=1, prior_stages=first["by_stage"]
    )
    assert final["physical_calls"] == 5
    assert final["unknown_usage_calls"] == 0
    assert final["cost_is_partial"] is False
    assert final["by_stage"][pending[-1]["stage"]]["pending_calls"] == 0
    assert final["by_stage"][pending[-1]["stage"]]["aborted_calls"] == 0


def test_pending_snapshot_can_end_in_a_real_abort_without_losing_unknown_billing():
    rows, _ = captured_usage()
    rows[-1].update(
        outcome="pending", input_tokens=None, output_tokens=None, estimated_cost_usd=None
    )
    first = reconcile_durable_usage(rows, current={}, attempt_no=1)
    rows[-1]["outcome"] = "cancelled"
    final = reconcile_durable_usage(rows, current={}, attempt_no=1, prior_stages=first["by_stage"])
    bucket = final["by_stage"][rows[-1]["stage"]]
    assert bucket["pending_calls"] == 0
    assert bucket["aborted_calls"] == 1
    assert bucket["calls"] == 0
    assert final["physical_calls"] == 5
    assert final["unknown_usage_calls"] == 1
    assert final["cost_is_partial"] is True
