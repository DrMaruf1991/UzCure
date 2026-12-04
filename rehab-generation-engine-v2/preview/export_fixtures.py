"""Export the preview fixtures by replaying v2's own live run OFFLINE through the real engine code.

Run (from the repository root):

    PYTHONPATH=. python preview/export_fixtures.py --live <v2shadow-live export.json> [--out preview/fixtures]

Nothing here calls a provider, a database or the network. What is replayed, and from where:

  * every model answer      <- the live run's recorded response for the same stage, in recorded order
                               (tests/replay/staging_corpus.RecordedProvider; an extra call raises RecordExhausted)
  * the registry pool       <- the live author request's `registry_candidates` (exactly what was offered),
                               with the registry's own four-language names and instructions from the
                               repository's reviewed catalogue text (alembic/data/registry_exercise_text_v1143.json)
                               and, for each exercise the live run bound, the media facts its own media ledger
                               recorded (registry version, content hash, video status, review candidate)
  * the evidence pack       <- the live author request's `evidence`, attributed by `query_ids`
  * the case                <- the live assess request's `case` (already de-identified by the engine)

What is captured, all from the real code paths:

  * progression  - every `report(...)` the pipeline makes (CandidatePipeline._run via run_candidate_generation's
                   `report_progress`) interleaved with every provider call the pipeline makes, in the order the
                   engine performs them. Times come ONLY from the live record: job created/started/completed,
                   each call's recorded start and latency, and the run's own recorded `segment_seconds`.
  * outcome      - candidate_runner.to_generation_outcome -> worker._outcome_to_result -> the real
                   `routes.get_plan_job` handler (the doctor's job poll), with the job row and call ledger
                   supplied from the live record instead of a database.
  * accounting   - per physical call: stage, model, input/cached/output/reasoning tokens, latency, cost,
                   from the live ledger rows.

Sanitisation: no patient name or record id leaves this script (see `_sanitise`). Job ids become
`preview-<language>`; the live export itself never enters the repository.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import subprocess
import sys
from collections import namedtuple
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.conftest  # noqa: E402,F401  hermetic test settings: SQLite, placeholder keys, no provider

from app.features.plan_generation.application.ports import RegistryExercise, RegistryPool  # noqa: E402
from tests.replay.staging_corpus import (  # noqa: E402
    RecordedEvidence,
    RecordedJob,
    RecordedProvider,
    RecordedRegistry,
    load_corpus,
    policy_for,
)

FIXTURE_VERSION = 1
LANGUAGE_FILES = {"en": "en", "ru": "ru", "uz": "uz", "uz-cyrl": "uz-cyrl"}
CATALOGUE_TEXT = ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json"
# The catalogue text keys Uzbek by script; the plan language codes are the product's.
_TEXT_KEY = {"en": "en", "ru": "ru", "uz": "uz-Latn", "uz-cyrl": "uz-Cyrl"}
_EXERCISE_FIELDS = {f.name for f in fields(RegistryExercise)}


# ── registry: what the live run offered, as the registry row the engine reads ─────────────────────


def _catalogue_text() -> dict[str, Any]:
    return json.loads(CATALOGUE_TEXT.read_text(encoding="utf-8"))


class LiveRegistry(RecordedRegistry):
    """The live author request's pool, completed with the repository's own registry text and the
    media facts the live run recorded for every exercise it bound."""

    def __init__(self, job: RecordedJob) -> None:
        super().__init__(job)
        self._text = _catalogue_text()
        meta = (job.job.get("result_json") or {}).get("__meta") or {}
        self._media = {
            str(b.get("registry_id")): b
            for b in ((meta.get("artifact") or {}).get("media_bindings") or [])
            if b.get("registry_id")
        }

    def _row(self, row: dict[str, Any]) -> RegistryExercise:
        rid = str(row.get("registry_id") or "")
        text = self._text.get(rid)
        if text is None:
            raise LookupError(f"{self.job.short}: catalogue text lacks offered id {rid}")
        names, instructions = text.get("name") or {}, text.get("instructions") or {}
        values = {key: row[key] for key in row if key in _EXERCISE_FIELDS}
        values.update(
            exercise_id=rid,
            canonical_name=str(names.get("en") or row.get("name") or rid),
            display_name_en=names.get("en"),
            display_name_ru=names.get("ru"),
            display_name_uz=names.get("uz-Latn"),
            display_name_uz_latn=names.get("uz-Latn"),
            display_name_uz_cyrl=names.get("uz-Cyrl"),
            instructions=dict(instructions),
            specialty=str(row.get("specialty") or ""),
            body_region=row.get("body_region"),
            category=row.get("category"),
            default_sets=row.get("default_sets"),
            default_reps=row.get("default_reps"),
            contraindications=list(row.get("contraindications") or []),
            has_verified_video=False,
            video_url=None,
        )
        media = self._media.get(rid)
        if media is not None:
            reason = str(media.get("reason") or "")
            status = reason.split("'")[1] if reason.count("'") >= 2 else None
            values.update(
                video_status=status,
                video_review_candidate_url=media.get("preview_candidate_url"),
                registry_version=media.get("registry_version"),
                registry_content_sha256=media.get("registry_content_sha256"),
            )
        return RegistryExercise(**values)

    async def pool_for(self, **kwargs: Any) -> RegistryPool:
        self.pool_requests.append(kwargs)
        rows = self.job.user_message("author_grounded_rehabilitation_plan").get("registry_candidates") or []
        return RegistryPool([self._row(row) for row in rows])


# ── provider: the recorded answers, with the engine's own call order observed ──────────────────────


class ObservedProvider(RecordedProvider):
    def __init__(self, job: RecordedJob, events: list[dict[str, Any]]) -> None:
        super().__init__(job)
        self._events = events

    async def call_with_tool(self, request: Any):
        stage = str(getattr(request, "generation_stage", None) or "unattributed")
        self._events.append({"kind": "call_start", "stage": stage})
        response = await super().call_with_tool(request)
        self._events.append({"kind": "call_end", "stage": stage})
        return response


# ── the run ─────────────────────────────────────────────────────────────────────────────────────


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def replay_job(job: RecordedJob) -> dict[str, Any]:
    from app.features.plan_generation.application import spend_ledger
    from app.features.plan_generation.application.candidate_runner import run_candidate_generation

    events: list[dict[str, Any]] = []

    async def report(step: str) -> None:
        events.append({"kind": "step", "step": step})

    assess = job.user_message("assess_patient_context")
    author = job.user_message("author_grounded_rehabilitation_plan")
    language = job.target_language
    case_text = assess.get("case") or ""
    sources = author.get("original_sources") or {"case_history": case_text}
    provider = ObservedProvider(job, events)
    spend_ledger.begin()
    outcome = asyncio.run(
        run_candidate_generation(
            llm=provider,
            evidence_retriever=RecordedEvidence(job),
            exercise_repo=LiveRegistry(job),
            policy=policy_for(job),
            case_text=case_text,
            target_language=language,
            source_ids=list(assess.get("source_ids") or ()),
            source_texts=sources,
            subject={"patient_id": None, "clinic_id": None, "doctor_id": None, "job_id": f"preview-{language}"},
            report_progress=report,
        )
    )
    if provider.exhausted:
        raise RuntimeError(f"{job.short}: replay asked for calls the live run never made: {provider.exhausted}")
    return {"outcome": outcome, "events": events, "case_text": case_text, "language": language,
            "source_ids": list(assess.get("source_ids") or ())}


def _command(case_text: str, language: str):
    from app.features.plan_generation.domain.entities import GeneratePlanCommand

    return GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        patient_id=None,
        case_history_text=case_text,
        output_language=language,
        output_language_requested=language,
        output_language_source="request",
    )


_LedgerRow = namedtuple(
    "_LedgerRow",
    "id stage started_at ended_at latency_ms outcome attempt_no model input_tokens output_tokens "
    "cached_tokens reasoning_tokens estimated_cost_usd",
)


class LedgerRow(_LedgerRow):
    """A `plan_generation_calls` projection row (stage_timeline.ledger_projection_columns), from the record."""

    @property
    def _mapping(self) -> dict[str, Any]:
        return self._asdict()


def _ledger(job: RecordedJob):
    from app.features.plan_generation.infrastructure.stage_timeline import LedgerRows

    rows = []
    for index, call in enumerate(sorted(job.calls, key=lambda c: (c.get("attempt_no") or 0, c["call_index"]))):
        started = _ts(call.get("created_at"))
        latency = call.get("latency_ms")
        rows.append(
            LedgerRow(
                index + 1,
                call["stage"],
                started,
                started + timedelta(milliseconds=int(latency)) if started and latency is not None else None,
                latency,
                call.get("outcome"),
                call.get("attempt_no") or 1,
                call.get("model"),
                call.get("input_tokens"),
                call.get("output_tokens"),
                call.get("cached_tokens"),
                call.get("reasoning_tokens"),
                call.get("estimated_cost_usd"),
            )
        )
    return LedgerRows(rows, read_available=True)


def poll_response(job: RecordedJob, result: dict[str, Any], language: str) -> dict[str, Any]:
    """The doctor's GET /jobs/{id}, through the real route handler, for the replayed result."""
    from types import SimpleNamespace

    from app.features.plan_generation.api import routes
    from app.features.plan_generation.application.ports import JobRecord

    row = job.job
    job_id = f"preview-{language}"
    record = JobRecord(
        job_id=job_id,
        status=row["status"],
        progress_step="done",  # job_repo.mark_succeeded writes "done" with the terminal status
        result=result,
        error_code=row.get("error_code"),
        error_message=None,
        created_at=row["created_at"],
        started_at=row.get("started_at"),
        completed_at=row.get("completed_at"),
        liveness="unknown",
        attempt_count=1,
        stage_usage=copy.deepcopy(row.get("stage_usage_json")),
        output_language=language,
        physical_calls_recorded=len(job.calls),
        usage_totals={
            "input_tokens": row.get("input_tokens"),
            "output_tokens": row.get("output_tokens"),
            "cache_read_tokens": row.get("cache_read_tokens"),
        },
    )
    ledger = _ledger(job)

    class Repository:
        def __init__(self, db):
            pass

        async def poll_fingerprint(self, **scope):
            return (record.status, record.progress_step, None, 0, "", record.physical_calls_recorded, None, False)

        async def get(self, **scope):
            return record

    completed = _ts(row.get("completed_at"))

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # server_time = the recorded completion instant (determinism)
            return completed if tz is None else completed.astimezone(tz)

    from app.features.plan_generation.application import poll_condition as condition_module

    # The two clocks the poll reads (server_time, condition.observed_at) are frozen at the recorded
    # completion instant, so the export is byte-for-byte reproducible.
    with mock.patch.object(routes, "SqlJobRepo", Repository), \
            mock.patch.object(routes, "stage_timeline_rows", lambda db, *, job_id: ledger), \
            mock.patch.object(routes, "datetime", FrozenDateTime), \
            mock.patch.object(condition_module, "datetime", FrozenDateTime), \
            mock.patch("app.features.plan_generation.infrastructure.registry_media_projection."
                       "current_registry_media_reviews", lambda db, result: {}), \
            mock.patch("app.features.plan_generation.infrastructure.clinical_stages._projection_events",
                       lambda db, job_id: []), \
            mock.patch("app.features.plan_generation.infrastructure.clinical_stages.clinical_stages",
                       lambda db, job_id, *, events=None: []):
        response = asyncio.run(
            routes.get_plan_job(
                job_id=job_id, if_none_match=None, db=None,
                current_user=SimpleNamespace(id=1), clinic_id=1,
            )
        )
    return json.loads(response.body)


# ── progression on the recorded time base ───────────────────────────────────────────────────────


_GAP_SEGMENTS = {"match_exercises": "registry_retrieval", "retrieve_evidence": "evidence_retrieval"}


def progression(job: RecordedJob, events: list[dict[str, Any]]) -> dict[str, Any]:
    """Engine order from the replay; times from the live record only.

    Anchors (recorded instants): job created, job claimed, each call's start and start+latency, job
    completed. A server step between two anchors with its own recorded `segment_seconds` entry
    (registry retrieval, evidence retrieval) gets that duration, placed against the next anchor; the
    rest of the gap belongs to the step that opened it. `timing` says which is which.
    """
    row = job.job
    t0 = _ts(row["created_at"])
    claimed = _ts(row["started_at"])
    completed = _ts(row["completed_at"])
    meta = (row.get("result_json") or {}).get("__meta") or {}
    safety = meta.get("safety") or {}
    segments = safety.get("segment_seconds") or {}
    wall = safety.get("wall_seconds")
    calls = sorted(job.calls, key=lambda c: (c.get("attempt_no") or 0, c["call_index"]))
    by_stage: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        by_stage.setdefault(call["stage"], []).append(call)

    def ms(at: datetime) -> int:
        return int(round((at - t0).total_seconds() * 1000))

    timeline: list[dict[str, Any]] = [
        {"kind": "lifecycle", "step": "queued", "source": "worker", "at_ms": 0, "timing": "recorded:job.created_at"},
        {"kind": "lifecycle", "step": "running", "source": "worker", "at_ms": ms(claimed),
         "timing": "recorded:job.started_at"},
    ]
    # Instants of every call, in the engine's order.
    cursor = claimed
    pending_steps: list[dict[str, Any]] = []
    call_no = 0

    def close_gap(until: datetime) -> None:
        """Place the steps reported since the last anchor inside [cursor, until]."""
        nonlocal pending_steps
        if not pending_steps:
            return
        end = until
        placed: list[tuple[dict[str, Any], datetime, str]] = []
        for step in reversed(pending_steps[1:]):
            seg = _GAP_SEGMENTS.get(step["step"])
            seconds = segments.get(seg) if seg else None
            if seconds is None:
                placed.append((step, end, "order-only:no separate measurement in the record"))
                continue
            start = max(cursor, end - timedelta(seconds=float(seconds)))
            placed.append((step, start, f"recorded:segment_seconds.{seg}={seconds}"))
            end = start
        placed.append((pending_steps[0], cursor, "recorded:gap start (previous anchor)"))
        for step, at, timing in reversed(placed):
            step["at_ms"] = ms(at)
            step["timing"] = timing
            timeline.append(step)
        pending_steps = []

    stage_seen: dict[str, int] = {}
    for event in events:
        if event["kind"] == "step":
            pending_steps.append({"kind": "step", "step": event["step"], "source": "pipeline"})
        elif event["kind"] == "call_start":
            stage = event["stage"]
            index = stage_seen.get(stage, 0)
            stage_seen[stage] = index + 1
            call = by_stage[stage][index]
            start = _ts(call["created_at"])
            announced = pending_steps.pop() if pending_steps and pending_steps[-1]["step"] == stage else None
            close_gap(start)
            if announced is not None:
                # The pipeline reports a layer immediately before calling it (candidate_pipeline._run).
                announced.update(at_ms=ms(start),
                                 timing="recorded:call.created_at (reported immediately before the call)")
                timeline.append(announced)
            call_no += 1
            timeline.append({
                "kind": "call_start", "stage": stage, "call_no": call_no, "at_ms": ms(start),
                "timing": "recorded:call.created_at",
            })
            cursor = start
        elif event["kind"] == "call_end":
            stage = event["stage"]
            call = by_stage[stage][stage_seen[stage] - 1]
            end = _ts(call["created_at"]) + timedelta(milliseconds=int(call["latency_ms"]))
            timeline.append({
                "kind": "call_end", "stage": stage, "call_no": call_no, "at_ms": ms(end),
                "duration_ms": int(call["latency_ms"]), "timing": "recorded:call.created_at+latency_ms",
            })
            cursor = end
    # The pipeline's last steps run until its recorded wall time ends; the worker then saves the review.
    pipeline_end = claimed + timedelta(seconds=float(wall)) if wall is not None else completed
    pipeline_end = max(cursor, min(pipeline_end, completed))
    close_gap(pipeline_end)
    timeline.append({
        "kind": "lifecycle", "step": "prepare_review", "source": "worker", "at_ms": ms(pipeline_end),
        "timing": "derived:job.started_at+safety.wall_seconds" if wall is not None else "recorded:job.completed_at",
    })
    timeline.append({"kind": "lifecycle", "step": "done", "source": "worker", "at_ms": ms(completed),
                     "timing": "recorded:job.completed_at"})
    for seq, entry in enumerate(timeline):
        entry["seq"] = seq
    return {
        "time_base": "milliseconds since the live job was created (job.created_at)",
        "total_ms": ms(completed),
        "segment_seconds": segments,
        "pipeline_wall_seconds": wall,
        "timeline": timeline,
    }


def accounting(job: RecordedJob) -> dict[str, Any]:
    calls = []
    for call in sorted(job.calls, key=lambda c: (c.get("attempt_no") or 0, c["call_index"])):
        calls.append({
            "call_no": len(calls) + 1,
            "stage": call["stage"],
            "attempt_no": call.get("attempt_no"),
            "outcome": call.get("outcome"),
            "provider": call.get("provider"),
            "model": call.get("model"),
            "routing_tier": call.get("routing_tier"),
            "reasoning_effort": call.get("reasoning_effort"),
            "input_tokens": call.get("input_tokens"),
            "cached_tokens": call.get("cached_tokens"),
            "output_tokens": call.get("output_tokens"),
            "reasoning_tokens": call.get("reasoning_tokens"),
            "latency_ms": call.get("latency_ms"),
            "estimated_cost_usd": float(call["estimated_cost_usd"]) if call.get("estimated_cost_usd") is not None else None,
        })
    total = lambda key: sum(int(c[key] or 0) for c in calls)  # noqa: E731
    return {
        "physical_calls": len(calls),
        "logical_calls": len({c["stage"] for c in calls}),
        "calls": calls,
        "totals": {
            "input_tokens": total("input_tokens"),
            "cached_tokens": total("cached_tokens"),
            "output_tokens": total("output_tokens"),
            "reasoning_tokens": total("reasoning_tokens"),
            "latency_ms": total("latency_ms"),
            "estimated_cost_usd": round(sum(c["estimated_cost_usd"] or 0 for c in calls), 6),
            "wall_ms": int(round((_ts(job.job["completed_at"]) - _ts(job.job["created_at"])).total_seconds() * 1000)),
        },
    }


def patient_preview(result: dict[str, Any]) -> dict[str, Any]:
    """GET /jobs/{id}/patient-preview's own builder (routes.get_patient_preview), without a database.

    The writer's media lookup is the real `SqlPlanWriter._media_for_exercise` over an empty media-record
    cache: no plan exercise carries an attached video and no registry row passed content review on
    2026-10-04, so the lookup answers from the plan alone. A demo patient has no active medicines on
    record here, so every medicine is `pending_reconciliation`, as approval would propose it.
    """
    from app.features.plan_generation.application.patient_projection import patient_preview as build
    from app.features.plan_generation.domain.retired_plan_fields import without_retired_plan_fields
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter, _build_provenance_resolver

    result = without_retired_plan_fields(copy.deepcopy(result))
    writer = SqlPlanWriter(None, commit_on_write=False)
    writer._media_records = {}
    return build(
        result,
        media_for=lambda path, exercise_id, exercise: writer._media_for_exercise(result, path, exercise_id, exercise),
        exercise_id_for=_build_provenance_resolver(result),
        active_medications=set(),
    )


def _pmids_under(value: Any, keys: tuple[str, ...], out: set[str]) -> set[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in keys and isinstance(item, list):
                out.update(str(pmid) for pmid in item if isinstance(pmid, (str, int)))
            else:
                _pmids_under(item, keys, out)
    elif isinstance(value, list):
        for item in value:
            _pmids_under(item, keys, out)
    return out


def _cited_pmids(value: Any, out: set[str]) -> set[str]:
    return _pmids_under(value, ("evidence_pmids",), out)


def evidence_pack(job: RecordedJob, result: dict[str, Any]) -> dict[str, Any]:
    """Bibliographic rows for the PMIDs the plan cites, from the evidence the live author was given.

    The doctor's job read carries PMIDs only (the evidence pack is operator-only in the signed
    artifact); titles come from the same recorded rows the replay fed the pipeline.
    """
    cited = _cited_pmids(result, set())
    # PMIDs the doctor's record names anywhere (retrieval audit included), cited by the plan or not.
    named = _pmids_under(result, ("evidence_pmids", "pmids"), set())
    rows = {}
    for row in job.user_message("author_grounded_rehabilitation_plan").get("evidence") or []:
        pmid = str(row.get("pmid") or "")
        if pmid in named and pmid not in rows:
            rows[pmid] = {key: row.get(key) for key in (
                "pmid", "title", "year", "url", "source", "domain", "publication_types",
                "is_guideline", "is_systematic_review", "is_meta_analysis", "is_rct", "retraction_status",
            )}
            rows[pmid]["cited_by_plan"] = pmid in cited
    return {
        "source": "live author request `evidence` (the pack the plan was written from)",
        "cited_pmids": sorted(cited),
        "articles": [rows[pmid] for pmid in sorted(rows, key=lambda p: (p not in cited, p))],
        "named_without_record": sorted(named - set(rows)),
    }


# ── replay fidelity: the replayed plan against the plan the live run delivered ────────────────────

# Written after generation by the worker's identity binding (patient_identity.bind_plan_patient_identity),
# which needs the patient table; the replay has none and the fixture must not carry them anyway.
IDENTITY_PATHS = ("plan_metadata.patient_name", "plan_metadata.patient_id")
# Server clock / ledger ids, not engine output.
_VOLATILE = {"completed_at", "evidence_ledger_id", "artifact_signature", "signature", "signed_at"}


def _diff(a: Any, b: Any, path: str = "", out: list[str] | None = None) -> list[str]:
    out = [] if out is None else out
    if path in IDENTITY_PATHS or path.rsplit(".", 1)[-1] in _VOLATILE:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            _diff(a.get(key, "<absent>"), b.get(key, "<absent>"), f"{path}.{key}" if path else key, out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} != {len(b)}")
        for index, (x, y) in enumerate(zip(a, b)):
            _diff(x, y, f"{path}.{index}", out)
    elif a != b:
        out.append(path)
    return out


def fidelity(job: RecordedJob, result: dict[str, Any]) -> dict[str, Any]:
    live = {k: v for k, v in (job.job.get("result_json") or {}).items() if k != "__meta"}
    replayed = {k: v for k, v in result.items() if k != "__meta"}
    differences = _diff(live, replayed)
    return {
        "compared": "every top-level plan field except __meta (operator record) and the identity fields "
                    "the worker binds from the patient table",
        "identical": not differences,
        "differences": differences[:50],
    }


# ── sanitisation ────────────────────────────────────────────────────────────────────────────────


def _sanitise(poll: dict[str, Any]) -> dict[str, Any]:
    poll = copy.deepcopy(poll)
    poll["patient_id"] = None
    poll["worker_id"] = None
    result = poll.get("result") or {}
    metadata = result.get("plan_metadata")
    if isinstance(metadata, dict):
        if "patient_name" in metadata:
            metadata["patient_name"] = ""
        if "patient_id" in metadata:
            metadata["patient_id"] = None
    return poll


def _sanitise_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """Registry exercise ids are catalogue identifiers, not patient data; nothing else to strip, but the
    identity fields are cleared wherever they appear so the rule holds by construction."""
    preview = copy.deepcopy(preview)
    for key in ("patient_name", "patient_id"):
        if isinstance(preview.get("phase"), dict) and key in preview["phase"]:
            preview["phase"][key] = None
    return preview


def _assert_clean(payload: Any, forbidden: list[str], where: str) -> None:
    text = json.dumps(payload, ensure_ascii=False)
    leaked = [value for value in forbidden if value and value in text]
    if leaked:
        raise AssertionError(f"{where}: identifying value(s) survived sanitisation ({len(leaked)})")


def _forbidden_values(job: RecordedJob) -> list[str]:
    metadata = (job.job.get("result_json") or {}).get("plan_metadata") or {}
    values = [str(metadata.get("patient_name") or "").strip()]
    values += [part for part in values[0].split() if len(part) >= 4]
    values.append(job.job_id)
    return [v for v in values if v]


ENGINE_INPUTS = ("app", "policy_bundles", "alembic/data", "tests/replay", "tests/conftest.py")


def engine_commit() -> str:
    """The last commit that changed engine code or replay inputs (not HEAD: a preview-only commit must
    not make the committed fixtures stale)."""
    try:
        return subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--", *ENGINE_INPUTS],
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


RECORDED_INFRASTRUCTURE_OBSERVATIONS = (
    "segment_seconds",
    "wall_seconds",
    "evidence_ncbi_http_requests",
    "evidence_ncbi_http_retries",
    "evidence_ncbi_http_429s",
    "evidence_ncbi_http_accounting_complete",
    "evidence_query_audit",
    "physical_call_accounting",
    "registry_targeting",
)


def build_fixture(job: RecordedJob) -> dict[str, Any]:
    from app.features.plan_generation.jobs.worker import _outcome_to_result

    run = replay_job(job)
    language = run["language"]
    result = _outcome_to_result(run["outcome"], ledger_id=None, cmd=_command(run["case_text"], language))
    # Observations of infrastructure the offline replay does not perform (the stopwatch of a ~50 ms
    # offline run, PubMed HTTP counters and query audit, the provider leaf ledger, the SQL registry's
    # functional-target read) come from the live run's own record, never from the replay.
    live_safety = ((job.job.get("result_json") or {}).get("__meta") or {}).get("safety") or {}
    for key in RECORDED_INFRASTRUCTURE_OBSERVATIONS:
        if key in live_safety:
            result["__meta"]["safety"][key] = copy.deepcopy(live_safety[key])
    poll = _sanitise(poll_response(job, result, language))
    live_poll = _sanitise(poll_response(job, copy.deepcopy(job.job.get("result_json") or {}), language))
    case_text = run["case_text"]
    fixture = {
        "fixture_version": FIXTURE_VERSION,
        "language": language,
        "provenance": {
            "kind": "v2 live run (2026-10-04) replayed offline through the real engine code",
            "engine_commit": engine_commit(),
            "policy_version": run["outcome"].artifact.get("policy_version") if run["outcome"].artifact else None,
            "recorded_job_status": job.job.get("status"),
            "projection": "app.features.plan_generation.api.routes.get_plan_job (job poll), job row and call "
                          "ledger supplied from the live record",
            "not_in_the_live_export": [
                "clinical_stages and lifecycle events (plan_generation_events table): projected empty",
                "current registry media content reviews: none (0 rows passed content review on 2026-10-04)",
            ],
            "sanitised": ["job_id", "patient_id", "worker_id", *IDENTITY_PATHS],
            "recorded_not_replayed": [f"result.__meta.safety.{key}" for key in RECORDED_INFRASTRUCTURE_OBSERVATIONS],
        },
        "case": {
            "text": case_text,
            "source_ids": run["source_ids"],
            "word_count": len(case_text.split()),
        },
        "progression": progression(job, run["events"]),
        "engine_steps": [e["step"] for e in run["events"] if e["kind"] == "step"],
        "accounting": accounting(job),
        "replay_fidelity": {
            **fidelity(job, result),
            "doctor_view_differences": _diff(live_poll.get("result"), poll.get("result"))[:50],
            "doctor_view_compared": "routes.get_plan_job(result) for the replayed result against the same "
                                    "projection of the result the live run stored",
        },
        "poll": poll,
        "patient_preview": _sanitise_preview(patient_preview(result)),
        "evidence_pack": evidence_pack(job, result),
    }
    _assert_clean(fixture, _forbidden_values(job), f"fixture {language}")
    return fixture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--live", required=True, help="the v2 live export (outside the repository)")
    parser.add_argument("--out", default=str(ROOT / "preview" / "fixtures"))
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = load_corpus(Path(args.live))
    if not jobs:
        print(f"no jobs in {args.live}", file=sys.stderr)
        return 2
    written = []
    for job in jobs:
        fixture = build_fixture(job)
        name = LANGUAGE_FILES[fixture["language"]]
        path = out / f"{name}.json"
        path.write_text(json.dumps(fixture, ensure_ascii=False, indent=1, sort_keys=False) + "\n", encoding="utf-8",
                        newline="\n")
        written.append(path)
        print(f"{name}: steps={len(fixture['engine_steps'])} calls={fixture['accounting']['physical_calls']} "
              f"fidelity={'identical' if fixture['replay_fidelity']['identical'] else 'DIFFERS'} -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
