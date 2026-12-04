"""LM-11 / LM-12: the engine sends byte-identical requests for one case, in any process.

Run-to-run variance has two possible sources: the model's sampling, which no
Responses parameter pins (no `seed`; see test_the_request_offers_no_sampling_knob_it_drops),
and the engine's own request construction. The second is the engine's to remove:
a set or dict iterated into a prompt, schema enum or cache key would make two
runs of one case ask two different questions. Python randomises string hashing
per process, so two interpreters with different PYTHONHASHSEED values expose
any such leak as a byte difference.

The capture covers every call of an offline bench generation (assess, author,
verify) and, for each, both the engine's LLMRequest and the OpenAI Responses
keyword arguments the adapter builds from it: instructions, input, strict
schema, reasoning effort, output ceiling, service tier and prompt_cache_key.
Only the wall-clock budget (`timeout`/`deadline_s`) is excluded: it is time,
not content.

Measured before the bench fix in this change: the bench evidence source made
its PMIDs with the per-process `hash()`, so the author and verify requests
differed between processes for a reason that was the test's own; with that
made stable the engine's requests were identical, and this file keeps them so.

Offline: no provider, PubMed or database call.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_no_setting_promises_the_engine_a_sampling_control_it_does_not_send():
    """LLM_TEMPERATURE read "LLM temperature for plan generation. 0=deterministic";
    no engine module reads it and the wire carries no temperature. It is a host
    setting (non-engine LLM router) and says so."""
    from app.core.config import Settings

    description = Settings.model_fields["LLM_TEMPERATURE"].description or ""
    assert "plan generation does not read it" in description, description
    assert "deterministic" not in description
    engine = ROOT / "app" / "features" / "plan_generation"
    readers = [
        str(path.relative_to(ROOT))
        for path in engine.rglob("*.py")
        if "LLM_TEMPERATURE" in path.read_text(encoding="utf-8")
    ]
    assert readers == []


def _capture(seed: str) -> list[dict]:
    env = dict(os.environ, PYTHONHASHSEED=seed)
    done = subprocess.run(
        [sys.executable, "-m", "tests.request_capture_support"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
    )
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout)


def test_two_processes_send_byte_identical_requests_for_one_case():
    first = _capture("1")
    second = _capture("2")
    stages = [row["request"]["generation_stage"] for row in first]
    assert stages[:3] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ], stages
    assert [row["request"]["generation_stage"] for row in second] == stages
    for stage, a, b in zip(stages, first, second):
        for part in ("request", "wire"):
            differing = sorted(key for key in set(a[part]) | set(b[part]) if a[part].get(key) != b[part].get(key))
            assert not differing, f"{stage}: {part} fields differ between processes: {differing}"
    # The wire was actually built: the adapter's own request, not an empty capture.
    for row in first:
        wire = row["wire"]
        assert wire.get("input") and wire.get("text", {}).get("format", {}).get("strict") is True, row["request"]["generation_stage"]
        assert wire.get("prompt_cache_key"), row["request"]["generation_stage"]
        assert "temperature" not in wire and "seed" not in wire and "top_p" not in wire
