"""Per-stage request size of this engine on the recorded staging generations (offline, zero paid calls).

Writes REPLAY_SIZE_REPORT (JSON) when set: for every job and stage, the characters of system, tool schema and
user message this engine sends. Run the same file against the old engine to compare input size side by side.
Characters, not tokens: the provider's tokenizer is not called offline.
"""
import json
import os

import pytest

from tests.replay.staging_corpus import RecordedProvider, load_corpus, replay

JOBS = [job for job in load_corpus() if job.job.get("status") == "succeeded"]


@pytest.mark.skipif(not (JOBS and os.environ.get("REPLAY_SIZE_REPORT")), reason="corpus or REPLAY_SIZE_REPORT not set")
def test_write_request_size_report():
    rows = []
    original = RecordedProvider.call_with_tool

    async def measuring(self, req):
        rows.append({
            "job": self._job.short,
            "stage": str(req.generation_stage),
            "system": len(json.dumps(req.system, ensure_ascii=False)),
            "schema": len(json.dumps(req.tool_schema, ensure_ascii=False)),
            "user": len(req.user_message or ""),
        })
        return await original(self, req)

    RecordedProvider.call_with_tool = measuring
    try:
        for job in JOBS:
            replay(job)
    finally:
        RecordedProvider.call_with_tool = original
    with open(os.environ["REPLAY_SIZE_REPORT"], "w", encoding="utf-8") as handle:
        json.dump(rows, handle)
    assert rows
