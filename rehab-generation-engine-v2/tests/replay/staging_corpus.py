"""Replay recorded staging generations through the v2 pipeline with no provider, database or network.

The corpus is an export of `plan_generation_calls` (request_json/response_json per call) plus the job rows,
read from staging. It is PHI-shaped and never enters this repository: the path comes from the environment
variable STAGING_REPLAY_CORPUS and tests skip when it is absent.

What is replayed, and from where in the record:
  * every model answer          <- the recorded response of the same stage, in recorded order
  * the registry vocabulary     <- the assess request (`registry_vocabulary`)
  * the registry pool           <- the author request (`registry_candidates`, exactly what was offered)
  * the evidence pack           <- the author request (`evidence`, attributed by `query_ids`)
  * the case                    <- the assess request (`case`, already de-identified on staging)

A stage the live run never bought raises RecordExhausted instead of being synthesised: a pipeline change
that would make an extra paid call shows up as that exception, by stage name.
"""

from __future__ import annotations

import copy
import json
import os
from collections import Counter
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    LLMResponse,
    RegistryExercise,
    RegistryPool,
    RegistryVocabulary,
)

CORPUS_ENV = "STAGING_REPLAY_CORPUS"
LOGICAL_STAGES = ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")
BOUNDED_FOLLOWUPS = ("repair_rejected_artifact_paths", "recheck_repaired_artifact_paths")


class RecordExhausted(RuntimeError):
    """The pipeline asked for a model call the recorded live run never made."""


@dataclass
class RecordedJob:
    job_id: str
    job: dict[str, Any]
    calls: list[dict[str, Any]]

    @property
    def short(self) -> str:
        return self.job_id[:8]

    def request(self, stage: str) -> dict[str, Any] | None:
        for call in self.calls:
            if call["stage"] == stage and isinstance(call.get("request_json"), dict):
                return call["request_json"]
        return None

    def user_message(self, stage: str) -> dict[str, Any]:
        request = self.request(stage) or {}
        try:
            return json.loads(request.get("user_message") or "{}")
        except (TypeError, ValueError):
            return {}

    @property
    def stages(self) -> list[str]:
        return [call["stage"] for call in self.calls]

    @property
    def target_language(self) -> str:
        return str(self.user_message("assess_patient_context").get("target_language") or "")

    @property
    def live_wall_s(self) -> float | None:
        from datetime import datetime

        started, completed = self.job.get("started_at"), self.job.get("completed_at")
        if not (started and completed):
            return None
        return (datetime.fromisoformat(completed) - datetime.fromisoformat(started)).total_seconds()

    @property
    def live_cost_usd(self) -> float:
        return sum(float(call.get("estimated_cost_usd") or 0) for call in self.calls)


def corpus_path() -> Path | None:
    raw = (os.environ.get(CORPUS_ENV) or "").strip()
    return Path(raw) if raw else None


def load_corpus(path: Path | None = None) -> list[RecordedJob]:
    path = path or corpus_path()
    if path is None or not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    jobs = [RecordedJob(str(j["job_id"]), j.get("job") or {}, list(j.get("calls") or [])) for j in data["jobs"]]
    return sorted(jobs, key=lambda j: str(j.job.get("created_at") or ""))


class RecordedProvider:
    """Answers each stage with the recorded response of that stage, in recorded order."""

    def __init__(self, job: RecordedJob) -> None:
        self._job = job
        self._pending: dict[str, list[dict[str, Any]]] = {}
        for call in job.calls:
            self._pending.setdefault(call["stage"], []).append(call)
        self.requests: list[Any] = []
        self.stages: list[str] = []
        # Calls the live run never bought. The pipeline may catch the exception as a failed layer, so
        # it is also recorded here and reported, never mistaken for a model fault.
        self.exhausted: list[str] = []

    async def call_with_tool(self, request: Any) -> LLMResponse:
        stage = str(getattr(request, "generation_stage", None) or "unattributed")
        self.requests.append(request)
        self.stages.append(stage)
        bucket = self._pending.get(stage) or []
        if not bucket:
            self.exhausted.append(stage)
            raise RecordExhausted(f"{self._job.short}: live run made no further {stage!r} call")
        call = bucket.pop(0)
        if call.get("outcome") != "completed" or not isinstance(call.get("response_json"), dict):
            raise RecordExhausted(f"{self._job.short}: recorded {stage!r} did not complete ({call.get('outcome')})")
        return LLMResponse(
            tool_input=copy.deepcopy(call["response_json"]),
            raw_text="",
            input_tokens=int(call.get("input_tokens") or 0),
            output_tokens=int(call.get("output_tokens") or 0),
            cache_read_tokens=int(call.get("cached_tokens") or 0),
            cache_creation_tokens=0,
            latency_ms=0,
            model="replay-of-recorded-output",
            estimated_cost_usd=0.0,
            provider="replay",
        )

    async def preflight(self) -> dict[str, Any]:
        return {"ok": True, "transient": False, "model": "replay", "error_type": None, "message": "replay",
                "latency_ms": 0}

    def get_status_map(self) -> dict[str, Any]:
        return {}


_EXERCISE_FIELDS = {f.name for f in fields(RegistryExercise)}
REGISTRY_ENV = "STAGING_REPLAY_REGISTRY"
_SNAPSHOT: dict[str, dict[str, Any]] | None = None


def registry_snapshot() -> dict[str, dict[str, Any]]:
    """Full registry rows (all four display names, instructions, media state) for every offered id.

    Exported read-only from the staging registry through the repository's own row mapping. The author
    request carries only the fields the author sees; binding a plan in ru/uz/uz-Cyrl matches on the
    localized display names, which only the registry row holds.
    """
    global _SNAPSHOT
    if _SNAPSHOT is None:
        raw = (os.environ.get(REGISTRY_ENV) or "").strip()
        _SNAPSHOT = json.loads(Path(raw).read_text(encoding="utf-8")) if raw and Path(raw).is_file() else {}
    return _SNAPSHOT


def _exercise(row: dict[str, Any]) -> RegistryExercise:
    values = {key: row[key] for key in row if key in _EXERCISE_FIELDS}
    values.update(
        exercise_id=str(row.get("registry_id") or ""),
        canonical_name=str(row.get("name") or row.get("registry_id") or ""),
        display_name_uz=None,
        display_name_ru=None,
        display_name_en=None,
        specialty=str(row.get("specialty") or ""),
        body_region=row.get("body_region"),
        category=row.get("category"),
        default_sets=row.get("default_sets"),
        default_reps=row.get("default_reps"),
        contraindications=list(row.get("contraindications") or []),
        has_verified_video=False,
        video_url=None,
    )
    return RegistryExercise(**values)


@dataclass
class RecordedRegistry:
    job: RecordedJob
    pool_requests: list[dict[str, Any]] = field(default_factory=list)
    logged: list[Any] = field(default_factory=list)

    async def vocabulary(self) -> RegistryVocabulary:
        vocab = self.job.user_message("assess_patient_context").get("registry_vocabulary") or {}
        return RegistryVocabulary(**{key: tuple(value) for key, value in vocab.items()
                                     if key in RegistryVocabulary._fields})

    async def pool_for(self, **kwargs: Any) -> RegistryPool:
        self.pool_requests.append(kwargs)
        rows = self.job.user_message("author_grounded_rehabilitation_plan").get("registry_candidates") or []
        snapshot = registry_snapshot()
        if not snapshot:
            return RegistryPool([_exercise(row) for row in rows])
        missing = [row.get("registry_id") for row in rows if row.get("registry_id") not in snapshot]
        if missing:
            raise LookupError(f"{self.job.short}: registry snapshot lacks offered ids {missing[:5]}")
        return RegistryPool([RegistryExercise(**snapshot[row["registry_id"]]) for row in rows])

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(f"recorded registry has no {name!r}; the replay must not reach the database")


_ARTICLE_FIELDS = {f.name for f in fields(EvidenceArticle)}


@dataclass
class RecordedEvidence:
    job: RecordedJob
    queries: list[Any] = field(default_factory=list)

    async def retrieve(self, query: Any) -> list[EvidenceArticle]:
        self.queries.append(query)
        rows = self.job.user_message("author_grounded_rehabilitation_plan").get("evidence") or []
        out = []
        for row in rows:
            if query.query_id and query.query_id not in (row.get("query_ids") or []):
                continue
            values = {key: row[key] for key in row if key in _ARTICLE_FIELDS}
            values.setdefault("journal", "")
            for key in ("query_ids", "publication_types"):
                values[key] = tuple(values.get(key) or ())
            out.append(EvidenceArticle(**values))
        return out


@dataclass
class ReplayResult:
    job: RecordedJob
    outcome: Any
    stages: list[str]
    error: BaseException | None
    exhausted: list[str] = field(default_factory=list)

    @property
    def logical_calls(self) -> int:
        return sum(1 for stage in self.stages if stage in LOGICAL_STAGES)

    @property
    def stage_counts(self) -> Counter:
        return Counter(self.stages)


def policy_for(job: RecordedJob):
    from app.features.plan_generation.policy.bundle import bundle_from_payload

    recorded = {c["response_json"].get("policy_version") for c in job.calls if isinstance(c.get("response_json"), dict)}
    root = Path(__file__).resolve().parents[2] / "policy_bundles"
    for bundle in sorted(root.glob("*.json")):
        payload = json.loads(bundle.read_text(encoding="utf-8"))
        if payload.get("policy_version") in recorded:
            return bundle_from_payload(payload)
    raise LookupError(f"{job.short}: no policy bundle for {sorted(recorded)}")


def replay(job: RecordedJob) -> ReplayResult:
    import asyncio

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    llm = RecordedProvider(job)
    pipe = CandidatePipeline(llm=llm, exercise_repo=RecordedRegistry(job), evidence_retriever=RecordedEvidence(job),
                             policy=policy_for(job), provider_name="openai")
    assess = job.user_message("assess_patient_context")
    author = job.user_message("author_grounded_rehabilitation_plan")
    sources = author.get("original_sources") or {"case_history": assess.get("case") or ""}
    try:
        outcome = asyncio.run(pipe.run(case_text=assess.get("case") or "", target_language=job.target_language,
                                       source_ids=assess.get("source_ids") or (), source_texts=sources))
        return ReplayResult(job, outcome, llm.stages, None, llm.exhausted)
    except Exception as exc:  # reported per job, never swallowed by the test
        return ReplayResult(job, None, llm.stages, exc, llm.exhausted)
