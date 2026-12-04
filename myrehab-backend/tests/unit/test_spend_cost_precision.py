"""Real Cyrillic415 ledger + explicit deployed-pricing reconstruction, no paid calls."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.durable_usage import (
    reconcile_durable_usage,
    stage_usage_for_read,
)


def capture():
    value = json.loads(
        (
            Path(__file__).resolve().parents[1] / "fixtures/cyrillic_415_cost_precision.json"
        ).read_text(encoding="utf-8")
    )
    for row in value["rows"]:
        row["estimated_cost_usd"] = Decimal(row["estimated_cost_usd"])
    value["prior_totals"]["estimated_cost_usd"] = Decimal(
        value["prior_totals"]["estimated_cost_usd"]
    )
    return value


def current_spend(data):
    raw = {r["id"]: r["raw_cost"] for r in data["deployed_pricing_reconstruction"]}
    spend_ledger.begin()
    for row in data["rows"]:
        token = spend_ledger._PHYSICAL_CALL_ID.set(row["id"])
        try:
            spend_ledger.record(
                SimpleNamespace(
                    **{
                        **row,
                        "cache_read_tokens": row["cached_tokens"],
                        "estimated_cost_usd": raw[row["id"]],
                    }
                ),
                generation_stage=row["stage"],
            )
        finally:
            spend_ledger._PHYSICAL_CALL_ID.reset(token)
    result = spend_ledger.totals()
    spend_ledger._CALLS.set(None)
    return result


def test_captured_round_before_sum_matches_physical_precision_without_phantom():
    data = capture()
    current = current_spend(data)
    assert current["estimated_cost_usd"] == 0.439249
    assert Decimal(str(current["estimated_cost_usd"])) == sum(
        Decimal(str(v["estimated_cost_usd"])) for v in current["by_stage"].values()
    )
    result = reconcile_durable_usage(data["rows"], current=current, attempt_no=1)
    assert result["physical_calls"] == 5
    assert result["estimated_cost_usd"] == 0.439249
    assert result["cost_is_partial"] is False
    assert "unattributed" not in result["by_stage"]


def test_precision_independent_of_stage_grouping():
    entries = [
        {
            "estimated_cost_usd": 0.0000005,
            "generation_stage": "same",
            "input_tokens": 1,
            "output_tokens": 1,
        }
        for _ in range(2)
    ]
    together = spend_ledger._aggregate_by_stage(entries)
    split = spend_ledger._aggregate_by_stage(
        [{**e, "generation_stage": str(i)} for i, e in enumerate(entries)]
    )
    assert together["same"]["estimated_cost_usd"] == 0.000002
    assert together["same"]["estimated_cost_usd"] == sum(
        v["estimated_cost_usd"] for v in split.values()
    )


def test_historical_positive_microfloor_is_not_erased_without_original_precision_provenance():
    data = capture()
    before = deepcopy(data)
    stages = stage_usage_for_read(
        data["rows"],
        attempt_no=1,
        prior_stages=data["prior_stages"],
        prior_totals=data["prior_totals"],
    )
    assert stages["unattributed"]["estimated_cost_usd"] == 0.000001
    assert stages["unattributed"]["cost_is_partial"] is True
    assert data == before


def test_real_additional_microdollar_still_remains_unattributed():
    data = capture()
    current = current_spend(data)
    current["estimated_cost_usd"] = Decimal("0.439250")
    result = reconcile_durable_usage(data["rows"], current=current, attempt_no=1)
    assert result["by_stage"]["unattributed"]["estimated_cost_usd"] == 0.000001
    assert result["cost_is_partial"] is True


def test_recorded_entries_also_match_result_metadata_and_scalar_precision():
    data = capture()
    current = current_spend(data)
    # CandidatePipeline's persisted physical_call_accounting sums these entries.
    raw_summary = sum(entry["estimated_cost_usd"] for entry in current["call_entries"])
    assert round(raw_summary, 6) == 0.439249
    scalar = Decimal(str(raw_summary)).quantize(Decimal("0.0001"))
    result = reconcile_durable_usage(
        data["rows"], current=current, attempt_no=1, prior_totals={"estimated_cost_usd": scalar}
    )
    assert result["cost_is_partial"] is False
    assert "unattributed" not in result["by_stage"]


def test_aborted_known_cost_uses_same_precision_and_null_remains_unknown():
    spend_ledger.begin()
    try:
        spend_ledger.record_aborted(
            stage="verify",
            outcome="truncated",
            estimated_cost_usd=0.0000005,
            input_tokens=1,
            output_tokens=1,
        )
        spend_ledger.record_aborted(stage="verify", outcome="timeout")
        value = spend_ledger.totals()
        assert value["estimated_cost_usd"] == 0.000001
        assert value["call_entries"][0]["estimated_cost_usd"] == 0.000001
        assert value["call_entries"][1]["estimated_cost_usd"] is None
        assert value["cost_is_partial"] is True
        assert value["unknown_usage_calls"] == 1
    finally:
        spend_ledger._CALLS.set(None)

