"""Rebuild job usage from physical rows across process attempts, without rebilling.

The call ledger commits before dispatch and after responses; process-local
totals and canonical telemetry may vanish on an OS kill. These are known
subtotals: NULL vendor usage is never presented as a priced/free call. A best-
effort recording gap retains known aggregate floors and marks partial coverage.
"""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from typing import Any

from .call_ledger import NEVER_SENT_OUTCOMES
from .spend_ledger import _aggregate_by_stage

_ADDITIVE = (
    "calls",
    "aborted_calls",
    "physical_calls",
    "unknown_usage_calls",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "reasoning_tokens",
    "latency_ms",
    "estimated_cost_usd",
)


def _exact_costs(values: dict[str, Any]) -> dict[str, Any]:
    """Compare money at the physical ledger's NUMERIC(...,6) precision.

    Binary float sums can leave a positive sub-microdollar remainder even when
    every physical call is represented. Keep real one-microdollar differences;
    do not use a tolerance that would suppress genuinely unattributed spend.
    """
    result = dict(values)
    if result.get("estimated_cost_usd") is not None:
        result["estimated_cost_usd"] = Decimal(str(result["estimated_cost_usd"])).quantize(
            Decimal("0.000001")
        )
    return result


def stage_usage_for_read(
    rows: list[dict[str, Any]],
    *,
    attempt_no: int,
    prior_stages: Any = None,
    prior_totals: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Refresh a public read without claiming unknown legacy coverage is zero.

    A historical summary without physical lineage may omit completeness. The
    numeric reconciliation retains its floors; reading it cannot manufacture
    the missing completeness assertion, even when newer calls are measured.
    """
    if not rows and not any((prior_totals or {}).get(field) for field in _ADDITIVE):
        return deepcopy(prior_stages) or None
    stages = reconcile_durable_usage(
        rows,
        current={},
        attempt_no=attempt_no,
        prior_stages=prior_stages,
        prior_totals=prior_totals,
    ).get("by_stage")
    for stage, prior in (prior_stages or {}).items():
        if not isinstance(prior, dict):
            continue
        target = (stages or {}).get(stage)
        if target is None:
            continue
        # The lightweight status ledger intentionally excludes encrypted provider
        # observations. Its absence cannot erase a persisted reservation label.
        if prior.get("estimated_usage_calls") and not any(
            "usage_basis" in row or "provider_observation_json" in row for row in rows
        ):
            target["estimated_usage_calls"] = prior["estimated_usage_calls"]
            target["usage_is_estimated"] = True
        if prior.get("ledger_snapshot_complete") and target.get("ledger_snapshot_complete"):
            continue
        if prior.get("cost_is_partial") is None and target.get("cost_is_partial") is False:
            target["cost_is_partial"] = None
        if prior.get("unknown_usage_calls") is None:
            target["unknown_usage_calls"] = None
    return stages


def reconcile_durable_usage(
    rows: list[dict[str, Any]],
    *,
    current: dict[str, Any],
    attempt_no: int,
    prior_stages: Any = None,
    prior_totals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prior_totals = prior_totals or {}
    if (
        not rows
        and not current.get("by_stage")
        and not prior_stages
        and not any(prior_totals.get(field) for field in _ADDITIVE)
    ):
        # Legacy/provider doubles may expose only aggregate fields. Do not
        # invent a physical row or per-stage completeness for that shape.
        return {**current, "by_stage": prior_stages or None}
    current = _exact_costs(current)
    current["by_stage"] = {
        stage: _exact_costs(value) if isinstance(value, dict) else value
        for stage, value in (current.get("by_stage") or {}).items()
    }
    prior_totals = _exact_costs(prior_totals)
    prior_stages = {
        stage: _exact_costs(value) if isinstance(value, dict) else value
        for stage, value in (prior_stages or {}).items()
    }
    memory_entries = [entry for entry in current.get("call_entries", []) if isinstance(entry, dict)]
    memory_by_id = {
        entry["physical_call_id"]: entry
        for entry in memory_entries
        if isinstance(entry.get("physical_call_id"), int)
    }
    entries = [
        {
            "physical_call_id": row.get("id"),
            "generation_stage": row["stage"],
            "model": row.get("model") or "",
            # A write-ahead reservation has no terminal outcome yet. It still
            # consumes a physical slot and has unknown usage; it is neither a
            # successful response nor an aborted request.
            "pending": row.get("outcome") == "pending",
            "aborted": row.get("outcome") not in {"completed", "pending"},
            "physical_call": row.get("outcome") not in NEVER_SENT_OUTCOMES,
            "input_tokens": row.get("input_tokens"),
            "output_tokens": row.get("output_tokens"),
            "cache_read_tokens": row.get("cached_tokens"),
            "reasoning_tokens": row.get("reasoning_tokens"),
            "latency_ms": row.get("latency_ms"),
            "estimated_cost_usd": row.get("estimated_cost_usd"),
            "usage_basis": row.get("usage_basis") or (row.get("provider_observation_json") or {}).get("usage_basis"),
        }
        for row in rows
    ]
    current_entries = []
    represented_ids = {row.get("id") for row in rows if row.get("id") is not None}
    for index, row in enumerate(rows):
        entry = entries[index]
        memory = memory_by_id.get(row.get("id"))
        if (
            row["attempt_no"] == attempt_no
            and row.get("outcome") == "pending"
            and memory
            and memory.get("generation_stage") == row["stage"]
        ):
            # A finalization write can fail after the response was received.
            # Account the same physical identity once using its known result;
            # this does not change the operational call/checkpoint ledger.
            entry = entries[index] = dict(memory)
        if row["attempt_no"] == attempt_no:
            current_entries.append(entry)
    extra_identities = set()
    for memory in memory_entries:
        identity = memory.get("physical_call_id")
        if identity is not None and (identity in represented_ids or identity in extra_identities):
            continue
        entries.append(dict(memory))
        current_entries.append(dict(memory))
        if identity is not None:
            extra_identities.add(identity)
    stages = {stage: _exact_costs(value) for stage, value in _aggregate_by_stage(entries).items()}
    current_rows = {
        stage: _exact_costs(value) for stage, value in _aggregate_by_stage(current_entries).items()
    }
    if any(
        entry.get("physical_call", True)
        for entry in memory_entries
        if entry.get("physical_call_id") not in represented_ids
    ):
        for entry in memory_entries:
            if entry.get("physical_call_id") not in represented_ids:
                stages[entry.get("generation_stage") or "unattributed"][
                    "ledger_coverage_incomplete"
                ] = True
    represented_current = {
        field: sum(bucket.get(field) or 0 for bucket in current_rows.values())
        for field in _ADDITIVE
    }
    for stage, memory in (current.get("by_stage") or {}).items():
        if not isinstance(memory, dict):
            continue
        recorded = current_rows.get(stage, {})
        target = stages.setdefault(stage, {})
        # Add only information absent from THIS attempt's durable subtotal,
        # not the same in-memory calls on top of their already committed rows.
        missing = int(memory.get("physical_calls", memory.get("calls", 0)) or 0) > int(
            recorded.get("physical_calls", 0)
        )
        for field in _ADDITIVE:
            difference = max(0, (memory.get(field) or 0) - (recorded.get(field) or 0))
            target[field] = (target.get(field) or 0) + difference
            represented_current[field] += difference
        target["cost_is_partial"] = bool(
            target.get("cost_is_partial") or memory.get("cost_is_partial") or missing
        )
        if missing:
            target["ledger_coverage_incomplete"] = True

    # Legacy totals can know more spend than their incomplete stage map. Keep
    # that known residual explicitly unattributed, instead of dropping it or
    # assigning it to a clinical layer that did not report it.
    residual = {
        field: max(0, (current.get(field) or 0) - represented_current[field]) for field in _ADDITIVE
    }
    if any(residual.values()):
        target = stages.setdefault("unattributed", {})
        for field, value in residual.items():
            target[field] = (target.get(field) or 0) + value
        target["cost_is_partial"] = True
        target["ledger_coverage_incomplete"] = True

    for stage, target in stages.items():
        stage_entries = [
            entry for entry in entries if (entry.get("generation_stage") or "unattributed") == stage
        ]
        # The scoped call table is append-only for a retained job. A summary
        # made entirely from those rows can later replace pending outcome
        # counters with the canonical outcomes of the same retained calls.
        # Legacy aggregate floors and unlinked memory never earn this marker.
        target["ledger_snapshot_complete"] = (
            bool(stage_entries)
            and not target.get("ledger_coverage_incomplete")
            and all(
                isinstance(entry.get("physical_call_id"), int)
                and entry["physical_call_id"] in represented_ids
                for entry in stage_entries
            )
        )

    for stage, prior in (prior_stages or {}).items():
        if not isinstance(prior, dict):
            continue
        if (
            stage == "unattributed"
            and all(
                isinstance(prior.get(field), (int, float, Decimal))
                and not isinstance(prior.get(field), bool)
                and prior.get(field) == 0
                for field in _ADDITIVE
            )
            and stages
            and all(
                bucket.get("ledger_snapshot_complete") and not bucket.get("cost_is_partial")
                for bucket in stages.values()
            )
        ):
            # Older terminal snapshots persisted a rounded-to-zero float
            # residual with a sticky partial flag. Current complete physical
            # rows supersede that empty warning: it asserts no missing call,
            # token, time or spend. An absent/NULL quantity or any positive
            # floor is NOT empty and still follows conservative reconciliation.
            continue
        target = stages.setdefault(stage, {})
        snapshot_covers_prior = bool(
            prior.get("ledger_snapshot_complete") and target.get("ledger_snapshot_complete")
        ) and all(
            (prior.get(field) or 0) <= (target.get(field) or 0)
            for field in _ADDITIVE
            if field
            not in {
                "calls",
                "aborted_calls",
                "unknown_usage_calls",
                "cache_read_tokens",
                "reasoning_tokens",
                "latency_ms",
            }
        )
        if snapshot_covers_prior:
            # These are reclassified existing dispatches, not new paid calls.
            # Retain known auxiliary usage if the canonical backfill lacks it,
            # while recomputing pending/aborted/partial from current evidence.
            for field in ("cache_read_tokens", "reasoning_tokens", "latency_ms"):
                target[field] = max(target.get(field) or 0, prior.get(field) or 0)
            continue
        # A legacy/unrecorded aggregate has no physical identity to union. Do
        # not add it blindly (a repeated terminal write would double-count).
        # Retain its known lower bound with an explicit completeness warning.
        uncovered = any(
            (prior.get(field) or 0) > (target.get(field) or 0)
            for field in _ADDITIVE
            if field not in {"cache_read_tokens", "reasoning_tokens", "latency_ms"}
        )
        for field in _ADDITIVE:
            target[field] = max(target.get(field) or 0, prior.get(field) or 0)
        if prior.get("ledger_coverage_incomplete") and prior.get("unknown_usage_calls") is None:
            target["unknown_usage_calls"] = None
        target["cost_is_partial"] = bool(
            target.get("cost_is_partial") or prior.get("cost_is_partial") or uncovered
        )
        if uncovered or prior.get("ledger_coverage_incomplete"):
            target["ledger_coverage_incomplete"] = True
            target["ledger_snapshot_complete"] = False

    # Pre-ledger jobs may have only scalar totals. Preserve these known lower
    # bounds without assigning an invented dispatch identity or adding them a
    # second time to durable rows that may already represent the same spend.
    for field in _ADDITIVE:
        known = sum(bucket.get(field) or 0 for bucket in stages.values())
        residual = max(0, (prior_totals.get(field) or 0) - known)
        if field == "estimated_cost_usd" and known and residual <= Decimal("0.00005001"):
            # Job scalars are NUMERIC(...,4); per-call/stage estimates retain
            # six decimals. Rounding a scalar is not an additional paid call.
            residual = 0
        if residual:
            target = stages.setdefault("unattributed", {})
            target[field] = (target.get(field) or 0) + residual
            target["cost_is_partial"] = True
            target["ledger_coverage_incomplete"] = True
            target["unknown_usage_calls"] = None
            target["ledger_snapshot_complete"] = False

    for bucket in stages.values():
        for field in _ADDITIVE:
            bucket.setdefault(field, 0)
        bucket["estimated_cost_usd"] = round(float(bucket.get("estimated_cost_usd") or 0), 6)
    result = {
        field: sum(bucket.get(field) or 0 for bucket in stages.values()) for field in _ADDITIVE
    }
    result["estimated_cost_usd"] = round(float(result["estimated_cost_usd"]), 6)
    models = list(
        dict.fromkeys(
            [entry["model"] for entry in entries if entry["model"]]
            + [
                m
                for value in (current, prior_totals)
                for m in str(value.get("model_route") or "").split(" -> ")
                if m
            ]
        )
    )
    return {
        **result,
        "by_stage": stages or None,
        "estimated_usage_calls": sum(bucket.get("estimated_usage_calls", 0) for bucket in stages.values()),
        "model_route": " -> ".join(models),
        "cost_is_partial": any(bucket.get("cost_is_partial") for bucket in stages.values()),
    }
