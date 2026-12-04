"""Every layer's system prompt is the same bytes for every case, and long
enough for a provider prefix cache to hold.

Production 2026-09-05 (jobs cedd73ec, 80cd759c): layers 1 and 2 cached 2.5k
and 5k prompt tokens on the second run; layer 3 cached 0 on both — 47k and
51k input tokens billed in full — because its second system block was the
per-case SHARED_CONTEXT and the static part in front of it was 472 tokens,
under OpenAI's 1,024-token cache minimum. Nothing asserted on the shape, so
the miss was found in the billing ledger, not in a test.

This asserts the condition directly: run two different cases through the
three layers and require, per stage, byte-identical system blocks and a
static prefix of at least 1,024 o200k tokens.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import tiktoken

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks as h
from tests.bench.candidate import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import STAGES, Capture
from tests.unit.test_refuteD_candidate_controls import SUBJECT

CACHE_MINIMUM_TOKENS = 1024
# THE BUNDLE PRODUCTION RUNS (PLAN_V3_POLICY_BUNDLE on api.uzcure.com), not the
# bench's minimal one: the policy block is part of the static prefix, so its
# size decides whether the prefix reaches the cache minimum.
PRODUCTION_BUNDLE = (
    Path(__file__).resolve().parents[2] / "policy_bundles" / "uzcure-rehab-policy-2026-09-05-draft.json"
)


def _requests_for(case_text: str):
    provider = Capture(hooks=dict(zip(STAGES, [h.assess, h.author, h.verify, h.repair])))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(json.loads(PRODUCTION_BUNDLE.read_text(encoding="utf-8"))),
        # The production provider name: the bundle's privacy policy is per provider.
        provider_name="openai",
    )
    asyncio.run(
        pipeline.run(case_text=case_text, target_language="en", source_ids=["src-1", "src-2"], subject=SUBJECT)
    )
    return provider.requests


def _system_text(request) -> str:
    return "\n".join(str(block.get("text") or "") for block in (request.system or []))


def test_system_blocks_are_identical_across_cases_and_long_enough_to_cache():
    first = _requests_for(
        "Patient name: Anvar. 64-year-old man, right total knee arthroplasty 10 days ago, "
        "hypertension on amlodipine 5 mg, pain 4/10 on walking, knee flexion 0-80 degrees."
    )
    second = _requests_for(
        "Patient name: Dilnoza. 52-year-old woman, ischaemic stroke 3 weeks ago with left "
        "hemiparesis, type 2 diabetes on metformin 1000 mg twice daily, walks 20 m with a frame."
    )
    by_stage_first = {r.generation_stage: r for r in first}
    by_stage_second = {r.generation_stage: r for r in second}
    encoder = tiktoken.get_encoding("o200k_base")
    checked = 0
    for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"):
        a, b = by_stage_first.get(stage), by_stage_second.get(stage)
        assert a is not None and b is not None, f"{stage} was not called for both cases"
        assert _system_text(a) == _system_text(b), (
            f"{stage}: the system prompt differs between two cases, so it cannot be cached"
        )
        tokens = len(encoder.encode(_system_text(a)))
        assert tokens >= CACHE_MINIMUM_TOKENS, (
            f"{stage}: static prefix is {tokens} tokens, under the {CACHE_MINIMUM_TOKENS} cache minimum"
        )
        # The case never leaks into the prefix.
        for leak in ("Anvar", "Dilnoza", "amlodipine", "metformin"):
            assert leak not in _system_text(a), f"{stage}: case content {leak!r} is in the system prompt"
        checked += 1
    assert checked == 3
