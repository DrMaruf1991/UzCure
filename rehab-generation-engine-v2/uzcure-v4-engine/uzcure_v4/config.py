"""All settings come from the environment (or an env file named by V4_ENV_FILE). Secrets are never logged."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


def _env_file() -> dict[str, str]:
    p = os.environ.get("V4_ENV_FILE")
    out: dict[str, str] = {}
    if p and Path(p).exists():
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


_FILE = _env_file()


def get(name: str, default: str = "") -> str:
    return os.environ.get(name) or _FILE.get(name, default)


_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
_IMAGE = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _is_sha256(value: str | None) -> bool:
    return isinstance(value, str) and bool(_SHA256.match(value))


def _optional_setting(name: str) -> str | None:
    value = get(name).strip().lower()
    return value or None


def _identity(name: str, shape: re.Pattern) -> str | None:
    """A build identity the deploy passes in. A value that is not a well-formed identity is ABSENT (None): the
    build default "unknown", an empty or a malformed variable is never recorded as if it named a build."""
    value = get(name).strip().lower()
    return value if shape.match(value) else None


# USD per 1M tokens: (input, output, cached input). Default for gpt-6-sol = 5/20, the tariff the platform's own
# cost estimates use (lab finding F9); the provider's published table may differ — override with V4_PRICES_JSON.
DEFAULT_PRICES = {
    "gpt-6-sol": [5.0, 20.0, 0.5],
    "text-embedding-3-small": [0.02, 0.0, 0.02],
}


@dataclass
class Settings:
    openai_api_key: str = field(default_factory=lambda: get("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    # registry: "postgres" (exercise_library, read-only) or "file" (JSONL export)
    registry_source: str = field(default_factory=lambda: get("V4_REGISTRY_SOURCE", "postgres"))
    database_url: str = field(default_factory=lambda: get("DATABASE_URL"))
    registry_file: str = field(default_factory=lambda: get("V4_REGISTRY_FILE", ""))
    # Explicit rollout-configured SHA-256 baseline for legacy jobs that predate per-job registry_hash.
    # Unset (None) disables legacy fallback rather than silently inferring that historical jobs used startup state.
    legacy_registry_hash: str | None = field(default_factory=lambda: _optional_setting("V4_LEGACY_REGISTRY_HASH"))
    # Explicit rollout-configured JSON manifest for multi-epoch / per-job verified legacy bindings.
    # Mutually exclusive with V4_LEGACY_REGISTRY_HASH (setting both fails closed for legacy jobs).
    legacy_registry_bindings_file: str = field(default_factory=lambda: get("V4_LEGACY_REGISTRY_BINDINGS_FILE", ""))
    # Bounded LRU capacity for hash-verified historical registry snapshot views used by platform_answer.
    snapshot_cache_size: int = field(default_factory=lambda: max(0, int(get("V4_SNAPSHOT_CACHE_SIZE", "8"))))
    # AUTOMATIC DIRECT-POSTGRES SYNC (concurrent v1259 release, merged 2026-11-29). Every this many seconds the
    # service reads the catalog fingerprint and reloads when it changed; 0 = no watcher (reload by the admin call
    # only). Only for V4_REGISTRY_SOURCE=postgres.
    registry_sync_interval_s: int = field(default_factory=lambda: max(0, int(get("V4_REGISTRY_SYNC_INTERVAL_S", "60"))))
    # Optional file that always holds the rows of the registry in service (JSONL, replaced atomically). It is
    # written only AFTER a registry passed its integrity and vector checks and was swapped in; a failed load leaves
    # it alone. The per-version files registry-<hash>.jsonl in V4_DATA_DIR are separate and never replaced.
    registry_snapshot_file: str = field(default_factory=lambda: get("V4_REGISTRY_SNAPSHOT_FILE", ""))
    # WHERE DIRECT-POSTGRES RECEIPTS COME FROM (backend-receipt-projection-contract.md):
    #   required               (default) the backend-owned table exercise_registry_dose_receipts must exist and be
    #                          readable; without it the service refuses to load rather than serve unreceipted rows.
    #   legacy_verified_absent a database from before that table: served only while the loader itself can prove
    #                          that no acceptance and no source enrichment exists there (it must be able to read
    #                          audit_logs, so the read-only engine role cannot use this mode).
    registry_receipt_projection: str = field(
        default_factory=lambda: get("V4_REGISTRY_RECEIPT_PROJECTION", "required").strip().lower())
    # job store: "memory" (lost on restart) or "postgres" (table uzcure_v4_jobs, sql/001_uzcure_v4_jobs.sql)
    job_store: str = field(default_factory=lambda: get("V4_JOB_STORE", "memory"))
    jobs_database_url: str = field(default_factory=lambda: get("V4_JOBS_DATABASE_URL") or get("DATABASE_URL"))
    data_dir: str = field(default_factory=lambda: get("V4_DATA_DIR", "./v4-data"))
    host: str = field(default_factory=lambda: get("V4_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(get("V4_PORT", "8080")))
    api_token: str = field(default_factory=lambda: get("V4_API_TOKEN"))
    workers: int = field(default_factory=lambda: int(get("V4_WORKERS", "2")))
    # back-pressure: jobs waiting beyond this are refused with 503 + Retry-After (never silently queued forever)
    max_queue: int = field(default_factory=lambda: int(get("V4_MAX_QUEUE", "20")))
    # owner D-1a: 240 s SLO, 360 s hard guardrail. A job past this deadline degrades (skips repair/retries) or stops.
    job_deadline_s: int = field(default_factory=lambda: int(get("V4_JOB_DEADLINE_S", "330")))
    call_timeout_s: int = field(default_factory=lambda: int(get("V4_CALL_TIMEOUT_S", "200")))
    # STALL DETECTION (2026-11-24, A8): > 0 streams each provider answer and abandons a call that sends nothing for
    # this many seconds (then the usual retry runs). Without streaming a stalled call is only noticed at the stage cap
    # (production job c21f0a83: ASSESS stalled 90 s, retried, 159 s in all). 0 = off (plain requests, as before).
    stream_idle_s: float = field(default_factory=lambda: float(get("V4_STREAM_IDLE_S", "0")))
    # provider calls in flight across ALL jobs of this process (one plan makes up to ~9 at once while translating):
    # many simultaneous plans queue here instead of all hitting the provider's rate limit at the same moment
    max_parallel_calls: int = field(default_factory=lambda: int(get("V4_MAX_PARALLEL_CALLS", "32")))
    ncbi_api_key: str = field(default_factory=lambda: get("V4_NCBI_API_KEY") or get("NCBI_API_KEY"))
    # PubMed/openFDA answers kept on disk across restarts (core.EVIDENCE_CACHE); empty = memory only
    pubmed_cache_file: str = field(default_factory=lambda: get("V4_PUBMED_CACHE_FILE"))
    # stable name of this service instance: on restart it closes only ITS OWN unfinished jobs (several instances may
    # share one jobs table). Set it explicitly when the container hostname changes between restarts.
    instance_id: str = field(default_factory=lambda: get("V4_INSTANCE_ID") or __import__("socket").gethostname())
    # WHICH BUILD THIS IS (platform ledger, 2026-11-23): ENGINE_VERSION names a release line, not a build - two
    # images of one version are different code. The image cannot know its own id, so the deploy that starts the
    # container passes it (`docker image inspect --format '{{.Id}}'`); the commit is baked in at build
    # (Dockerfile ARG GIT_COMMIT_SHA). Both are stamped on every job and stated in /v1/meta; None when not given.
    image_id: str | None = field(default_factory=lambda: _identity("V4_IMAGE_ID", _IMAGE))
    commit: str | None = field(default_factory=lambda: _identity("V4_GIT_COMMIT", _COMMIT))
    test_ui: bool = field(default_factory=lambda: get("V4_TEST_UI", "0") == "1")
    # optional hard cap on cumulative provider spend recorded by this service (0 = off)
    budget_usd: float = field(default_factory=lambda: float(get("V4_BUDGET_USD", "0")))
    prices: dict = field(default_factory=lambda: {**DEFAULT_PRICES, **json.loads(get("V4_PRICES_JSON", "{}") or "{}")})
    engine: dict = field(default_factory=lambda: {
        "assess_model": get("V4_ASSESS_MODEL", "gpt-6-sol"), "assess_effort": get("V4_ASSESS_EFFORT", "low"),
        "author_model": get("V4_AUTHOR_MODEL", "gpt-6-sol"), "author_effort": get("V4_AUTHOR_EFFORT", "medium"),
        "verify_model": get("V4_VERIFY_MODEL", "gpt-6-sol"), "verify_effort": get("V4_VERIFY_EFFORT", "low"),
        "k": int(get("V4_CANDIDATES_PER_NEED", "6")), "max_evidence": int(get("V4_MAX_EVIDENCE", "8")),
        "index_codes": int(get("V4_INDEX_CODES", "3")),
    })

    def __post_init__(self) -> None:
        if self.registry_receipt_projection not in ("required", "legacy_verified_absent"):
            raise ValueError("V4_REGISTRY_RECEIPT_PROJECTION must be 'required' or 'legacy_verified_absent'")

    def public(self) -> dict:
        """Settings safe to show (no secrets, no connection strings)."""
        legacy = self.legacy_registry_hash.strip().lower() if isinstance(self.legacy_registry_hash, str) else None
        if self.registry_source == "file":
            capability = "exported_file"
        elif self.registry_receipt_projection == "legacy_verified_absent":
            capability = "unreceipted_only"
        else:
            capability = "postgres_receipt_projection"
        return {"registry_source": self.registry_source,
                "registry_receipt_capability": capability,
                "registry_sync_interval_s": self.registry_sync_interval_s if self.registry_source == "postgres" else 0,
                "registry_snapshot_file": self.registry_snapshot_file or None,
                "registry_file": self.registry_file or None,
                "legacy_registry_hash": legacy if _is_sha256(legacy) else None,
                "legacy_registry_bindings_file": self.legacy_registry_bindings_file or None,
                "job_store": self.job_store, "workers": self.workers,
                "max_parallel_calls": self.max_parallel_calls,
                "max_queue": self.max_queue, "job_deadline_s": self.job_deadline_s,
                "test_ui": self.test_ui, "budget_usd": self.budget_usd, "engine": self.engine,
                "openai_key_configured": bool(self.openai_api_key),
                "database_configured": bool(self.database_url)}
