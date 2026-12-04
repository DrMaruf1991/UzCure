"""Separate process delivers only the exact persisted fixture provider response."""

import asyncio
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.application.ports import LLMResponse
    from app.features.plan_generation.infrastructure.call_recorder import (
        RecordingLLMProvider,
        _usage_from,
    )

    receipt = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    call_ledger.begin(receipt["job_id"], receipt["attempt_no"])
    response = LLMResponse(**receipt["response"])
    asyncio.run(
        RecordingLLMProvider(object())._finalise(
            receipt["call_id"],
            "completed",
            _usage_from(response),
            None,
            response.latency_ms,
            response,
            reservation_token=receipt["reservation_token"],
        )
    )
