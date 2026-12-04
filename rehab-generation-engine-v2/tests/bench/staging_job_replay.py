"""Replay one stored staging job through the real CandidatePipeline.

The recording (never committed: it holds the job's case text) is produced
read-only from staging by reading the job's completed call responses and its
checkpoint snapshots. Every provider stage answers with the job's own recorded
response; the registry and evidence answer from the job's own checkpoint
snapshots through the production checkpoint adapters, whose live inner
sources refuse to be called. A stage the job never reached raises
``StageNotRecorded`` so a replay can prove the pipeline got that far without
inventing an answer.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.ports import LLMResponse
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
    CheckpointExerciseRepo,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload

ROOT = Path(__file__).resolve().parents[2]
STAGING_POLICY = ROOT / "policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json"


class StageNotRecorded(BaseException):
    """The pipeline asked for a stage the stored job never dispatched.

    A BaseException, so the pipeline's own provider-error handling cannot turn
    "the replay has no answer" into a technical failure of the run.
    """

    def __init__(self, stage):
        super().__init__(stage)
        self.stage = stage


class _Snapshots:
    def __init__(self, entries: dict[str, Any]):
        self.entries = dict(entries)

    async def read(self, key):
        if key in self.entries:
            return self.entries[key]
        # THE POOL THE LIVE JOB RECEIVED. A registry pool snapshot is keyed by a hash of the pool request's
        # arguments; W4 (task-phrase targeting) changed those arguments, so a recording taken before it is
        # filed under a different key and the replay would fall through to a live source (V2-T1). Each
        # recording holds exactly one pool snapshot: serve it, so the replay stays the job's own run.
        if key.startswith("registry:") and key != "registry:vocabulary":
            pools = [k for k in self.entries if k.startswith("registry:") and k != "registry:vocabulary"]
            if len(pools) == 1:
                return self.entries[pools[0]]
        return None

    async def write(self, key, value):
        raise AssertionError(f"replay must not take a new snapshot ({key[:24]})")


class _NoLiveSource:
    query_audit: list = []
    # Discovering an absent optional hook is not an attempt to use a live source.
    authorize_articles = None

    def __getattr__(self, name):
        raise AssertionError(f"replay must not reach a live source ({name})")


def load(path: str | Path, job: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))[job]


def replay(recording: dict[str, Any], *, policy_payload: dict | None = None):
    records = recording["records"]
    assess_input = json.loads(records["assess_patient_context"][0]["request"]["user_message"])
    author = records.get("author_grounded_rehabilitation_plan")
    original_sources = (
        json.loads(author[0]["request"]["user_message"]).get("original_sources") if author else None
    )
    calls: list[str] = []

    class Provider:
        async def call_with_tool(self, request):
            stage = request.generation_stage
            calls.append(stage)
            if stage not in records:
                raise StageNotRecorded(stage)
            row = records[stage][0]
            return LLMResponse(
                tool_input=copy.deepcopy(row["response"]), raw_text="", input_tokens=0,
                output_tokens=0, cache_read_tokens=0, cache_creation_tokens=0, latency_ms=0,
                model="recorded-no-api", estimated_cost_usd=0,
            )

    snapshots = _Snapshots(recording["snapshots"])
    policy = policy_payload or json.loads(STAGING_POLICY.read_text(encoding="utf-8"))
    pipeline = CandidatePipeline(
        llm=Provider(),
        exercise_repo=CheckpointExerciseRepo(_NoLiveSource(), snapshots),
        evidence_retriever=CheckpointEvidenceRetriever(_NoLiveSource(), snapshots),
        policy=bundle_from_payload(policy),
        provider_name="openai",
    )
    kwargs = {}
    if original_sources is not None:
        kwargs["source_texts"] = original_sources
    try:
        outcome = asyncio.run(pipeline.run(
            case_text=assess_input["case"], target_language=assess_input["target_language"],
            source_ids=assess_input["source_ids"], **kwargs,
        ))
    except StageNotRecorded as exc:
        return None, calls, exc.stage
    return outcome, calls, None
