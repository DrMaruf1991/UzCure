"""Project completeness from durable per-stage usage without inventing zeroes."""

from __future__ import annotations

import math
from typing import Any


def usage_completeness(stage_usage: Any) -> dict[str, bool | int | None]:
    buckets = list(stage_usage.values()) if isinstance(stage_usage, dict) else []
    if not buckets or any(not isinstance(bucket, dict) for bucket in buckets):
        return {"cost_is_partial": None, "unknown_usage_calls": None}

    flags = [bucket.get("cost_is_partial") for bucket in buckets]
    # One unpriced attempt makes the known subtotal partial even when an older
    # stage did not record completeness. False requires every stage to say so.
    partial = (
        True
        if any(flag is True for flag in flags)
        else (False if all(flag is False for flag in flags) else None)
    )
    counts = [bucket.get("unknown_usage_calls") for bucket in buckets]
    known_counts = all(
        type(count) in (int, float) and math.isfinite(count) and count >= 0 and count == int(count)
        for count in counts
    )
    return {
        "cost_is_partial": partial,
        "unknown_usage_calls": sum(int(count) for count in counts) if known_counts else None,
    }
