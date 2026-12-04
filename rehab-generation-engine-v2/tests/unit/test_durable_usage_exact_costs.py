"""Numeric-only ledger rows from synthetic staging canary 92de, 2026-09-24."""

import copy
import json
from decimal import Decimal
from pathlib import Path

from app.features.plan_generation.application.durable_usage import reconcile_durable_usage
from app.features.plan_generation.application.spend_ledger import _aggregate_by_stage


def captured_usage():
    rows = json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/canary_92de_usage_rows.json").read_text(encoding="utf-8")
    )
    for row in rows:
        row["estimated_cost_usd"] = Decimal(row["estimated_cost_usd"])
    entries = [
        {
            **row,
            "physical_call_id": row["id"],
            "generation_stage": row["stage"],
            "cache_read_tokens": row["cached_tokens"],
            "aborted": False,
        }
        for row in rows
    ]
    stages = _aggregate_by_stage(entries)
    # The real spend ledger rounds the flat total, while reconciliation sums
    # already-rounded stage floats: these differ by 1.1e-16 for this capture.
    current = {
        "estimated_cost_usd": round(sum(float(x["estimated_cost_usd"]) for x in rows), 6),
        "by_stage": stages,
        "call_entries": entries,
    }
    return rows, current


def test_captured_five_calls_do_not_create_zero_cost_unattributed_stage():
    rows, current = captured_usage()
    original = copy.deepcopy(current)
    result = reconcile_durable_usage(rows, current=current, attempt_no=1)
    assert result["physical_calls"] == 5
    assert result["estimated_cost_usd"] == 0.698258
    assert result["cost_is_partial"] is False
    assert "unattributed" not in result["by_stage"]
    assert all(x["ledger_snapshot_complete"] for x in result["by_stage"].values())
    assert current == original
    assert (
        reconcile_durable_usage(
            rows, current=current, attempt_no=1, prior_stages=result["by_stage"]
        )
        == result
    )


def test_one_real_unattributed_microdollar_is_not_discarded_as_rounding():
    rows, current = captured_usage()
    current["estimated_cost_usd"] = Decimal("0.698259")
    result = reconcile_durable_usage(rows, current=current, attempt_no=1)
    assert result["cost_is_partial"] is True
    assert result["by_stage"]["unattributed"]["estimated_cost_usd"] == 0.000001
    assert result["estimated_cost_usd"] == 0.698259


def test_missing_token_and_call_still_mark_incomplete_when_cost_is_zero():
    rows, current = captured_usage()
    current["physical_calls"] = 6
    current["input_tokens"] = sum(x["input_tokens"] for x in rows) + 1
    result = reconcile_durable_usage(rows, current=current, attempt_no=1)
    assert result["cost_is_partial"] is True
    assert result["physical_calls"] == 6
    assert result["by_stage"]["unattributed"]["input_tokens"] == 1


def test_actual_stored_canary_summary_does_not_resurrect_empty_rounding_gap():
    rows, _ = captured_usage()
    prior = json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/canary_92de_prior_usage.json").read_text(encoding="utf-8")
    )
    result = reconcile_durable_usage(rows, current={}, attempt_no=1, prior_stages=prior)
    assert result["physical_calls"] == 5
    assert result["unknown_usage_calls"] == 0
    assert result["estimated_cost_usd"] == 0.698258
    assert result["cost_is_partial"] is False
    assert "unattributed" not in result["by_stage"]


def test_empty_prior_warning_without_proven_complete_rows_is_preserved():
    prior = json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/canary_92de_prior_usage.json").read_text(encoding="utf-8")
    )
    result = reconcile_durable_usage([], current={}, attempt_no=1, prior_stages=prior)
    assert result["cost_is_partial"] is True


def test_prior_unquantified_or_nonzero_gap_is_never_erased():
    rows, _ = captured_usage()
    prior = json.loads(
        (Path(__file__).resolve().parents[1] / "fixtures/canary_92de_prior_usage.json").read_text(encoding="utf-8")
    )
    for field, value in (("unknown_usage_calls", None), ("input_tokens", 1),
                         ("physical_calls", 1), ("estimated_cost_usd", 0.000001)):
        changed = copy.deepcopy(prior)
        changed["unattributed"][field] = value
        result = reconcile_durable_usage(rows, current={}, attempt_no=1, prior_stages=changed)
        assert result["cost_is_partial"] is True, field
        assert "unattributed" in result["by_stage"], field
