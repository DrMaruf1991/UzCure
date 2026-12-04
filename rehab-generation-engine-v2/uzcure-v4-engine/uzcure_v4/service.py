"""Job orchestration: validation, back-pressure, identical-request reuse (done AND in flight), deadline, progress
snapshots, stable error codes, accounting, one log line per job. The raw case never leaves this module unscrubbed."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid

from . import ENGINE_VERSION, core, engine
from .cache_contract import code_contract_hash

MAX_CASE_CHARS = 40000
DEFAULT_SNAPSHOT_CACHE_SIZE = 8
log = logging.getLogger("uzcure_v4.jobs")


class BadRequest(ValueError):
    pass


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    """The job exists but cannot be answered (still running, failed, or its registry snapshot is unavailable/unproven)."""


CONTRACTS = ("v4", "platform")


class Overloaded(RuntimeError):
    """More jobs are waiting than V4_MAX_QUEUE allows: the caller should retry later (HTTP 503 + Retry-After)."""


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _normalize_sha256(value) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if len(cleaned) == 64 and all(c in "0123456789abcdef" for c in cleaned):
        return cleaned
    return None


def _parse_utc_timestamp(value) -> float | None:
    """Parse an explicit ISO-8601 UTC timestamp (must include timezone; naive timestamps are rejected)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc).timestamp()


@dataclass(frozen=True)
class _LegacyJobBinding:
    job_id: str
    request_key: str
    created_at_s: int
    registry_hash: str
    provenance: str


@dataclass(frozen=True)
class _LegacyEpochBinding:
    name: str
    created_at_from: float
    created_at_to: float
    registry_hash: str
    provenance: str


@dataclass(frozen=True)
class _LegacyBindingManifest:
    path: Path
    stat_key: tuple[int, int, int, int]
    sha256: str
    jobs: dict[str, _LegacyJobBinding]
    epochs: tuple[_LegacyEpochBinding, ...]


_MANIFEST_TOP_KEYS = frozenset({"version", "jobs", "epochs", "notes"})
_MANIFEST_JOB_KEYS = frozenset({"job_id", "request_key", "created_at", "registry_hash", "provenance"})
_MANIFEST_EPOCH_KEYS = frozenset({"name", "created_at_from", "created_at_to", "registry_hash", "provenance"})


def _load_legacy_binding_manifest(path: Path) -> _LegacyBindingManifest:
    """Strictly load and validate a v1 legacy registry binding manifest; fail closed on any error."""
    stat_before = _file_stat_key(path)
    raw_bytes = path.read_bytes()
    stat_after = _file_stat_key(path)
    if stat_after != stat_before:
        raise ValueError("manifest changed concurrently while reading")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest root must be a JSON object")
    unknown_top = set(data) - _MANIFEST_TOP_KEYS
    if unknown_top:
        raise ValueError(f"manifest has unsupported top-level keys: {sorted(unknown_top)}")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("manifest version must be integer 1")

    raw_jobs = data.get("jobs", [])
    if not isinstance(raw_jobs, list):
        raise ValueError("manifest jobs must be a list")
    jobs: dict[str, _LegacyJobBinding] = {}
    for idx, entry in enumerate(raw_jobs):
        if not isinstance(entry, dict):
            raise ValueError(f"manifest jobs[{idx}] must be an object")
        unknown = set(entry) - _MANIFEST_JOB_KEYS
        if unknown:
            raise ValueError(f"manifest jobs[{idx}] has unsupported keys: {sorted(unknown)}")
        job_id = entry.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError(f"manifest jobs[{idx}] missing valid job_id")
        job_id = job_id.strip()
        if job_id in jobs:
            raise ValueError(f"manifest has duplicate job_id: {job_id}")
        request_key = entry.get("request_key")
        if not isinstance(request_key, str) or not request_key.strip():
            raise ValueError(f"manifest jobs[{idx}] missing valid request_key")
        created_ts = _parse_utc_timestamp(entry.get("created_at"))
        if created_ts is None:
            raise ValueError(f"manifest jobs[{idx}] missing valid UTC created_at")
        reg_hash = _normalize_sha256(entry.get("registry_hash"))
        if reg_hash is None:
            raise ValueError(f"manifest jobs[{idx}] missing valid SHA-256 registry_hash")
        prov = entry.get("provenance", "")
        if prov is not None and not isinstance(prov, str):
            raise ValueError(f"manifest jobs[{idx}] provenance must be a string")
        jobs[job_id] = _LegacyJobBinding(
            job_id=job_id,
            request_key=request_key.strip(),
            created_at_s=int(created_ts),
            registry_hash=reg_hash,
            provenance=(prov or "").strip(),
        )

    raw_epochs = data.get("epochs", [])
    if not isinstance(raw_epochs, list):
        raise ValueError("manifest epochs must be a list")
    epochs_list: list[_LegacyEpochBinding] = []
    seen_names: set[str] = set()
    for idx, entry in enumerate(raw_epochs):
        if not isinstance(entry, dict):
            raise ValueError(f"manifest epochs[{idx}] must be an object")
        unknown = set(entry) - _MANIFEST_EPOCH_KEYS
        if unknown:
            raise ValueError(f"manifest epochs[{idx}] has unsupported keys: {sorted(unknown)}")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"manifest epochs[{idx}] missing valid name")
        name = name.strip()
        if name in seen_names:
            raise ValueError(f"manifest has duplicate epoch name: {name}")
        seen_names.add(name)
        ts_from = _parse_utc_timestamp(entry.get("created_at_from"))
        ts_to = _parse_utc_timestamp(entry.get("created_at_to"))
        if ts_from is None or ts_to is None:
            raise ValueError(f"manifest epochs[{idx}] requires explicit UTC created_at_from and created_at_to")
        if ts_from > ts_to:
            raise ValueError(f"manifest epochs[{idx}] has created_at_from > created_at_to")
        reg_hash = _normalize_sha256(entry.get("registry_hash"))
        if reg_hash is None:
            raise ValueError(f"manifest epochs[{idx}] missing valid SHA-256 registry_hash")
        prov = entry.get("provenance", "")
        if prov is not None and not isinstance(prov, str):
            raise ValueError(f"manifest epochs[{idx}] provenance must be a string")
        epochs_list.append(_LegacyEpochBinding(
            name=name,
            created_at_from=ts_from,
            created_at_to=ts_to,
            registry_hash=reg_hash,
            provenance=(prov or "").strip(),
        ))

    epochs_list.sort(key=lambda ep: (ep.created_at_from, ep.created_at_to))
    for prev, cur in zip(epochs_list, epochs_list[1:]):
        if prev.created_at_to >= cur.created_at_from:
            raise ValueError(f"manifest epochs '{prev.name}' and '{cur.name}' overlap")

    return _LegacyBindingManifest(
        path=path,
        stat_key=stat_after,
        sha256=digest,
        jobs=jobs,
        epochs=tuple(epochs_list),
    )


def _fsync_dir(directory: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(str(directory), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        _fsync_dir(path.parent)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _canonical_jsonl(rows: list[dict]) -> tuple[str, str, list[dict]]:
    """Validate rows before sorting and produce the canonical JSONL + SHA-256 matching Registry.content_hash."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("Registry snapshot must contain at least one row")
    seen_ids: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Registry snapshot row must be a JSON object")
        eid = row.get("exercise_id")
        if not isinstance(eid, str) or not eid.strip():
            raise ValueError("Registry snapshot contains an invalid or empty exercise_id")
        if eid in seen_ids:
            raise ValueError("Registry snapshot contains duplicate exercise_id")
        seen_ids.add(eid)
    raw_sorted = sorted(rows, key=lambda r: r["exercise_id"])
    payload = "\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in raw_sorted)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return payload, digest, raw_sorted


def _load_verified_snapshot_rows(path: Path, expected_hash: str) -> dict[str, dict]:
    """Read a persisted registry snapshot from disk, validate every row, and verify its SHA-256 digest."""
    try:
        with path.open("r", encoding="utf-8") as source:
            rows = [json.loads(line) for line in source if line.strip()]
    except FileNotFoundError:
        raise Conflict(f"registry snapshot {expected_hash[:16]} is unavailable") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise Conflict(f"registry snapshot {expected_hash[:16]} is corrupt or unreadable") from None
    try:
        _, actual_hash, raw_sorted = _canonical_jsonl(rows)
    except ValueError:
        raise Conflict(f"registry snapshot {expected_hash[:16]} failed row validation") from None
    if actual_hash != expected_hash:
        raise Conflict(f"registry snapshot {expected_hash[:16]} does not match its expected hash")
    return {r["exercise_id"]: r for r in raw_sorted}


def _file_stat_key(path: Path) -> tuple[int, int, int, int]:
    st = path.stat()
    return (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)


def _job_exercise_ids(job: dict) -> set[str]:
    """Collect every exercise_id referenced in a job's authored plan or offered pool."""
    ids: set[str] = set()
    plan = job.get("plan")
    if isinstance(plan, dict):
        for phase in plan.get("phases") or []:
            if not isinstance(phase, dict):
                continue
            for ex in phase.get("exercises") or []:
                if isinstance(ex, dict):
                    eid = ex.get("exercise_id")
                    if isinstance(eid, str) and eid:
                        ids.add(eid)
    offered = job.get("offered_by_need")
    if isinstance(offered, dict):
        for pool in offered.values():
            if isinstance(pool, list):
                for eid in pool:
                    if isinstance(eid, str) and eid:
                        ids.add(eid)
    return ids


@dataclass(frozen=True)
class _SnapshotView:
    """Lightweight read-only registry view for historical platform_answer calls.

    Restores raw snapshot rows (by_id) without rebuilding BM25 or loading embedding vectors.
    Note: neutral_names still comes from the answering build's package data (not snapshotted per hash).
    """
    content_hash: str
    by_id: dict[str, dict]
    neutral: dict


class Service:
    def __init__(self, settings, registry, store, runner=None) -> None:
        self.s = settings
        self._lock = threading.Lock()
        self._snapshot_cache_lock = threading.Lock()
        self._snapshot_cache: OrderedDict[tuple[str, str], tuple[tuple[int, int, int, int], _SnapshotView]] = OrderedDict()
        self._snapshot_cache_size = max(0, int(getattr(settings, "snapshot_cache_size", DEFAULT_SNAPSHOT_CACHE_SIZE)))
        self._persisted_hashes: set[tuple[str, str]] = set()
        self._reg = registry
        self._try_persist_snapshot(registry, at_boot=True)
        self.legacy_registry_hash: str | None = None
        self.legacy_registry_error: str | None = None
        self.legacy_bindings_path: Path | None = None
        self.legacy_bindings: _LegacyBindingManifest | None = None
        self._init_legacy_baseline(settings, registry)
        self.store = store
        self.runner = runner or engine.run
        self.code_contract = code_contract_hash()
        self.pool = ThreadPoolExecutor(max(1, settings.workers), thread_name_prefix="v4job")
        self._in_flight: dict[str, str] = {}  # request_key -> job id (queued or running)
        self.recovered = store.recover_stale(settings.instance_id)
        if self.recovered:
            log.warning("closed %s job(s) left in progress by a previous process (SERVICE_RESTARTED)", self.recovered)

    @property
    def reg(self):
        return self._reg

    @reg.setter
    def reg(self, registry) -> None:
        if registry is None:
            raise ValueError("registry cannot be None")
        # Persist and verify the new registry's snapshot BEFORE swapping self._reg:
        # if snapshot storage fails (full or read-only volume), the reload is refused
        # and the previous registry remains in service.
        self._persist_snapshot_verified(registry)
        self._reg = registry

    def _invalidate_snapshot_cache(self, root: Path, content_hash: str) -> None:
        key = (str(root), content_hash)
        with self._snapshot_cache_lock:
            self._snapshot_cache.pop(key, None)

    def _persist_snapshot_verified(self, registry) -> bool:
        data_dir = getattr(registry, "data_dir", None)
        if data_dir is None:
            return False
        expected_hash = _normalize_sha256(getattr(registry, "content_hash", None))
        if not expected_hash:
            if hasattr(registry, "persist_snapshot"):
                registry.persist_snapshot()
                return True
            return False
        root = Path(data_dir)
        root.mkdir(parents=True, exist_ok=True)
        destination = root / f"registry-{expected_hash}.jsonl"
        persisted_key = (str(root), expected_hash)
        if destination.exists():
            try:
                _load_verified_snapshot_rows(destination, expected_hash)
                self._persisted_hashes.add(persisted_key)
                return True
            except Conflict:
                log.warning("repairing corrupt registry snapshot %s", destination.name)
                if not hasattr(registry, "raw_rows"):
                    raise RuntimeError(f"cannot repair corrupt registry snapshot {expected_hash[:16]} without raw_rows")
                payload, actual_hash, _ = _canonical_jsonl(registry.raw_rows)
                if actual_hash != expected_hash:
                    raise RuntimeError("in-memory registry raw_rows do not match its content_hash")
                _atomic_write_text(destination, payload + "\n", encoding="utf-8")
                self._invalidate_snapshot_cache(root, expected_hash)
                self._persisted_hashes.add(persisted_key)
                return True
        if hasattr(registry, "persist_snapshot"):
            registry.persist_snapshot()
            _fsync_dir(root)
            self._persisted_hashes.add(persisted_key)
            return True
        if hasattr(registry, "raw_rows"):
            payload, actual_hash, _ = _canonical_jsonl(registry.raw_rows)
            if actual_hash != expected_hash:
                raise RuntimeError("in-memory registry raw_rows do not match its content_hash")
            _atomic_write_text(destination, payload + "\n", encoding="utf-8")
            self._persisted_hashes.add(persisted_key)
            return True
        return False

    def _try_persist_snapshot(self, registry, *, at_boot: bool = False) -> bool:
        try:
            return self._persist_snapshot_verified(registry)
        except OSError as e:
            if at_boot:
                log.error("failed to persist startup registry snapshot (continuing boot): %s", e)
            else:
                log.warning("failed to persist registry snapshot during submit: %s", e)
            return False

    def _init_legacy_baseline(self, settings, registry) -> None:
        """Bind legacy (pre-registry_hash) fallback ONLY from explicit verified configuration.

        Never silently infer that historical jobs ran on whatever registry is loaded at boot, and never
        fail process boot because of a corrupt/mismatched marker or missing historical snapshot file.
        Even when configured, the baseline is a rollout-asserted snapshot (not cryptographic proof for
        pre-registry_hash jobs), so legacy answers also verify job exercise_id presence in that snapshot.
        """
        raw_configured = getattr(settings, "legacy_registry_hash", None)
        raw_bindings_file = getattr(settings, "legacy_registry_bindings_file", None)
        bindings_file = raw_bindings_file.strip() if isinstance(raw_bindings_file, str) and raw_bindings_file.strip() else None
        data_dir = getattr(registry, "data_dir", None)
        marker = Path(data_dir) / "legacy-registry-hash" if data_dir is not None else None

        if bindings_file is not None:
            self.legacy_bindings_path = Path(bindings_file)
            self.legacy_registry_hash = None
            if raw_configured is not None and (not isinstance(raw_configured, str) or raw_configured.strip()):
                self.legacy_bindings = None
                self.legacy_registry_error = (
                    "both V4_LEGACY_REGISTRY_BINDINGS_FILE and V4_LEGACY_REGISTRY_HASH are configured; "
                    "unset V4_LEGACY_REGISTRY_HASH"
                )
                log.error("%s; legacy fallback disabled", self.legacy_registry_error)
                return
            try:
                manifest = _load_legacy_binding_manifest(self.legacy_bindings_path)
            except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as e:
                self.legacy_bindings = None
                self.legacy_registry_error = f"legacy binding manifest invalid: {e}"
                log.error("%s; legacy fallback disabled", self.legacy_registry_error)
                return
            self.legacy_bindings = manifest
            self.legacy_registry_error = None
            if data_dir is not None:
                referenced_hashes = {b.registry_hash for b in manifest.jobs.values()} | {ep.registry_hash for ep in manifest.epochs}
                for h in sorted(referenced_hashes):
                    if registry.content_hash != h:
                        snap_path = Path(data_dir) / f"registry-{h}.jsonl"
                        try:
                            _load_verified_snapshot_rows(snap_path, h)
                        except Conflict as e:
                            log.error("manifest-referenced legacy snapshot %s is unavailable/corrupt at boot (%s); "
                                      "answers bound to it will return 409", h[:16], e)
            return

        if raw_configured is None or (isinstance(raw_configured, str) and not raw_configured.strip()):
            self.legacy_registry_hash = None
            self.legacy_registry_error = None
            if marker is not None and marker.exists():
                try:
                    raw_marker = marker.read_text(encoding="utf-8")
                    if _normalize_sha256(raw_marker) is None:
                        log.warning("ignoring corrupt legacy-registry-hash marker because V4_LEGACY_REGISTRY_HASH is unset")
                    else:
                        log.warning("legacy-registry-hash marker exists but V4_LEGACY_REGISTRY_HASH is unset; legacy fallback disabled")
                except (OSError, UnicodeDecodeError):
                    log.warning("ignoring unreadable legacy-registry-hash marker because V4_LEGACY_REGISTRY_HASH is unset")
            return

        configured = _normalize_sha256(raw_configured)
        if configured is None:
            self.legacy_registry_hash = None
            self.legacy_registry_error = "configured V4_LEGACY_REGISTRY_HASH is invalid"
            log.error("%s; legacy fallback disabled", self.legacy_registry_error)
            return

        if marker is not None:
            if marker.exists():
                try:
                    marker_text = marker.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    self.legacy_registry_hash = None
                    self.legacy_registry_error = "legacy registry marker is corrupt or unreadable"
                    log.error("%s (%s); legacy fallback disabled", self.legacy_registry_error, e)
                    return
                marker_hash = _normalize_sha256(marker_text)
                if marker_hash is None:
                    self.legacy_registry_hash = None
                    self.legacy_registry_error = "legacy registry marker is corrupt or truncated"
                    log.error("%s; legacy fallback disabled", self.legacy_registry_error)
                    return
                if marker_hash != configured:
                    self.legacy_registry_hash = None
                    self.legacy_registry_error = "legacy registry marker disagrees with configured V4_LEGACY_REGISTRY_HASH"
                    log.error("%s (marker=%s configured=%s); legacy fallback disabled",
                              self.legacy_registry_error, marker_hash[:16], configured[:16])
                    return
                self.legacy_registry_hash = configured
                if registry.content_hash != configured:
                    snap_path = Path(data_dir) / f"registry-{configured}.jsonl"
                    try:
                        _load_verified_snapshot_rows(snap_path, configured)
                    except Conflict as e:
                        log.error("configured legacy snapshot %s is unavailable/corrupt at boot (%s); legacy answers will return 409",
                                  configured[:16], e)
                return

            # Marker does not yet exist. Only create it when the startup registry matches configured baseline.
            if registry.content_hash == configured:
                if (str(Path(data_dir)), configured) in self._persisted_hashes:
                    try:
                        _atomic_write_text(marker, configured, encoding="ascii")
                    except OSError as e:
                        log.error("failed to write legacy-registry-hash marker atomically (continuing boot): %s", e)
                else:
                    log.error("refusing to create legacy-registry-hash marker before snapshot %s is persisted", configured[:16])
                self.legacy_registry_hash = configured
                return

            # Startup registry differs from configured baseline: refuse to create the marker.
            log.warning("startup registry %s does not match V4_LEGACY_REGISTRY_HASH %s; refusing to create legacy marker",
                        str(registry.content_hash)[:16], configured[:16])
            snap_path = Path(data_dir) / f"registry-{configured}.jsonl"
            try:
                _load_verified_snapshot_rows(snap_path, configured)
                self.legacy_registry_hash = configured
            except Conflict as e:
                self.legacy_registry_hash = None
                self.legacy_registry_error = str(e)
                log.error("configured legacy snapshot %s is unavailable/corrupt at boot (%s); legacy answers will return 409",
                          configured[:16], e)
            return

        # No data_dir (in-memory service): allow configured baseline only while startup registry matches it.
        if registry.content_hash == configured:
            self.legacy_registry_hash = configured
        else:
            self.legacy_registry_hash = None
            self.legacy_registry_error = "configured legacy registry snapshot storage is unavailable"
            log.error("%s; legacy fallback disabled", self.legacy_registry_error)

    def _get_verified_snapshot(self, target_hash: str, current_reg):
        """Return current_reg if hashes match, else a hash-verified _SnapshotView from bounded LRU cache or disk.

        Runs outside self._lock so historical snapshot I/O never stalls submit() or load().
        """
        if target_hash == current_reg.content_hash:
            return current_reg
        data_dir = getattr(current_reg, "data_dir", None)
        if data_dir is None:
            raise Conflict("registry snapshot storage is unavailable")
        root = Path(data_dir)
        path = root / f"registry-{target_hash}.jsonl"
        cache_key = (str(root), target_hash)

        if self._snapshot_cache_size > 0:
            with self._snapshot_cache_lock:
                cached = self._snapshot_cache.get(cache_key)
                if cached is not None:
                    self._snapshot_cache.move_to_end(cache_key)
            if cached is not None:
                cached_stat, cached_view = cached
                try:
                    current_stat = _file_stat_key(path)
                except FileNotFoundError:
                    self._invalidate_snapshot_cache(root, target_hash)
                    raise Conflict(f"registry snapshot {target_hash[:16]} is unavailable") from None
                except OSError:
                    self._invalidate_snapshot_cache(root, target_hash)
                    raise Conflict(f"registry snapshot {target_hash[:16]} is corrupt or unreadable") from None
                if current_stat == cached_stat and cached_view.content_hash == target_hash:
                    return cached_view
                self._invalidate_snapshot_cache(root, target_hash)

        try:
            stat_before = _file_stat_key(path)
        except FileNotFoundError:
            raise Conflict(f"registry snapshot {target_hash[:16]} is unavailable") from None
        except OSError:
            raise Conflict(f"registry snapshot {target_hash[:16]} is corrupt or unreadable") from None

        by_id = _load_verified_snapshot_rows(path, target_hash)
        view = _SnapshotView(content_hash=target_hash, by_id=by_id,
                             neutral=dict(getattr(current_reg, "neutral", None) or {}))

        if self._snapshot_cache_size > 0:
            try:
                stat_after = _file_stat_key(path)
            except OSError:
                stat_after = None
            if stat_after == stat_before:
                with self._snapshot_cache_lock:
                    self._snapshot_cache[cache_key] = (stat_after, view)
                    self._snapshot_cache.move_to_end(cache_key)
                    while len(self._snapshot_cache) > self._snapshot_cache_size:
                        self._snapshot_cache.popitem(last=False)
        return view

    def legacy_binding_status(self) -> dict:
        if self.legacy_bindings_path is not None:
            manifest = self.legacy_bindings
            return {
                "mode": "manifest",
                "error": self.legacy_registry_error,
                "sha256": manifest.sha256 if manifest is not None else None,
                "jobs": len(manifest.jobs) if manifest is not None else 0,
                "epochs": len(manifest.epochs) if manifest is not None else 0,
            }
        if self.legacy_registry_hash is not None or self.legacy_registry_error is not None:
            return {
                "mode": "single_hash",
                "error": self.legacy_registry_error,
                "hash": self.legacy_registry_hash,
            }
        return {"mode": "disabled", "error": None}

    def _get_active_legacy_manifest(self) -> _LegacyBindingManifest:
        if self.legacy_bindings_path is None:
            raise Conflict("no legacy binding manifest configured")
        if self.legacy_registry_error is not None and self.legacy_bindings is None:
            raise Conflict(self.legacy_registry_error)
        manifest = self.legacy_bindings
        if manifest is None:
            raise Conflict("legacy binding manifest is invalid")
        try:
            current_stat = _file_stat_key(self.legacy_bindings_path)
        except (FileNotFoundError, OSError):
            raise Conflict("legacy binding manifest is unavailable or unreadable") from None
        if current_stat != manifest.stat_key:
            try:
                reloaded = _load_legacy_binding_manifest(self.legacy_bindings_path)
            except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as e:
                raise Conflict(f"legacy binding manifest is invalid after change: {e}") from None
            self.legacy_bindings = reloaded
            manifest = reloaded
        return manifest

    def _resolve_job_registry(self, job: dict):
        """Resolve the verified registry view for a platform job, or raise Conflict."""
        current_reg = self.reg
        recorded = job.get("registry_hash")
        if recorded is not None:
            target_hash = _normalize_sha256(recorded)
            if target_hash is None:
                raise Conflict("job has an invalid registry_hash")
            return self._get_verified_snapshot(target_hash, current_reg)

        # Legacy job (predates per-job registry_hash):
        # 1. Explicit verified multi-epoch / per-job manifest when configured.
        if self.legacy_bindings_path is not None:
            manifest = self._get_active_legacy_manifest()
            job_id = job.get("id")
            job_rk = job.get("request_key")
            job_ts = _parse_utc_timestamp(job.get("created_at"))
            if isinstance(job_id, str) and job_id in manifest.jobs:
                binding = manifest.jobs[job_id]
                if not isinstance(job_rk, str) or job_rk != binding.request_key:
                    raise Conflict("legacy job binding identity mismatch: request_key")
                if job_ts is None or int(job_ts) != binding.created_at_s:
                    raise Conflict("legacy job binding identity mismatch: created_at")
                target_hash = binding.registry_hash
            else:
                if job_ts is None:
                    raise Conflict("legacy job has no valid UTC created_at for epoch binding")
                matched = [ep for ep in manifest.epochs if ep.created_at_from <= job_ts <= ep.created_at_to]
                if len(matched) != 1:
                    raise Conflict("legacy job has no matching verified registry binding")
                target_hash = matched[0].registry_hash
            view = self._get_verified_snapshot(target_hash, current_reg)
            referenced = _job_exercise_ids(job)
            missing = sorted(eid for eid in referenced if eid not in view.by_id)
            if missing:
                log.warning("legacy job %s references %d exercise_id(s) absent from bound snapshot %s",
                            job.get("id"), len(missing), target_hash[:16])
                raise Conflict(f"legacy job references exercise IDs absent from bound snapshot {target_hash[:16]}")
            return view

        # 2. Single-hash explicit legacy baseline (backward compatibility).
        if self.legacy_registry_hash is None:
            reason = self.legacy_registry_error or "legacy job has no registry_hash and no verified V4_LEGACY_REGISTRY_HASH is configured"
            raise Conflict(reason)
        view = self._get_verified_snapshot(self.legacy_registry_hash, current_reg)
        referenced = _job_exercise_ids(job)
        missing = sorted(eid for eid in referenced if eid not in view.by_id)
        if missing:
            log.warning("legacy job %s references %d exercise_id(s) absent from baseline snapshot %s",
                        job.get("id"), len(missing), self.legacy_registry_hash[:16])
            raise Conflict(f"legacy job references exercise IDs absent from baseline snapshot {self.legacy_registry_hash[:16]}")
        return view

    def request_key(self, scrubbed: str, target: str | None, contract: str = "v4", languages=None, registry=None) -> str:
        # Code changes invalidate reuse without deleting historical jobs or altering their IDs.
        blob = json.dumps({"case": scrubbed, "target": target, "cfg": self.s.engine, "engine": ENGINE_VERSION,
                           "code_contract": self.code_contract,
                           "registry": (registry if registry is not None else self.reg).content_hash,
                           **({"contract": contract} if contract != "v4" else {}),
                           **({"languages": list(languages)} if languages is not None else {})},
                          sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()

    def submit(self, body) -> tuple[dict, bool]:
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        case = body.get("case")
        if not isinstance(case, str) or len(case.strip()) < 20:
            raise BadRequest("case must be a string of at least 20 characters")
        case = case.strip()
        if len(case) > MAX_CASE_CHARS:
            raise BadRequest(f"case longer than {MAX_CASE_CHARS} characters")
        target = body.get("target_language")
        if target is not None and target not in core.LANGS:
            raise BadRequest(f"target_language must be one of {core.LANGS}")
        # LAZY LANGUAGES (2026-11-20): the translated languages to present (subset of ru / uz-Latn / uz-Cyrl);
        # absent = all three. English is the master and is always presented.
        languages = body.get("languages")
        if languages is not None:
            if (not isinstance(languages, list) or len(languages) > 3
                    or not all(isinstance(x, str) and x in core.LANGS and x != "en" for x in languages)):
                raise BadRequest("languages must be a list of ru / uz-Latn / uz-Cyrl")
            languages = [lang for lang in core.LANGS if lang in set(languages)]
        known = body.get("known_identifiers") or []
        if not isinstance(known, list) or not all(isinstance(x, (str, int)) for x in known) or len(known) > 50:
            raise BadRequest("known_identifiers must be a list of up to 50 strings")
        known = [str(x) for x in known if str(x).strip()]
        contract = body.get("contract") or "v4"
        if contract not in CONTRACTS:
            raise BadRequest(f"contract must be one of {CONTRACTS}")
        patient_ref = body.get("patient_ref")
        if patient_ref is not None and (not isinstance(patient_ref, (str, int)) or len(str(patient_ref)) > 100):
            raise BadRequest("patient_ref must be a short opaque id")
        scrubbed, removed = core.prepare(case, known)
        registry = self.reg
        reg_dir = getattr(registry, "data_dir", None)
        reg_hash = getattr(registry, "content_hash", None)
        if reg_dir is not None and (str(Path(reg_dir)), reg_hash) not in self._persisted_hashes:
            self._try_persist_snapshot(registry)
        key = self.request_key(scrubbed, target, contract, languages, registry=registry)
        force = bool(body.get("force"))
        deadline_s = body.get("deadline_s")
        if deadline_s is not None and (not isinstance(deadline_s, (int, float)) or not 60 <= deadline_s <= 900):
            raise BadRequest("deadline_s must be a number of seconds between 60 and 900")
        if not force:
            prev = self.store.find_done(key)
            if prev:  # owner HX C-C4: identical input -> previous plan, no new paid call
                return prev, True
        with self._lock:
            if not force and key in self._in_flight:  # identical request already running: never pay twice
                running = self.store.get(self._in_flight[key])
                if running:
                    return running, False
            if len(self._in_flight) >= self.s.workers + self.s.max_queue:
                raise Overloaded(f"{len(self._in_flight)} jobs in progress")
            job = {"id": uuid.uuid4().hex, "request_key": key, "status": "queued", "engine_version": ENGINE_VERSION,
                   "registry_hash": registry.content_hash,
                   "created_at": now_iso(), "patient_ref": patient_ref, "target_language_requested": target,
                   "case": scrubbed, "privacy_removed": removed, "steps": [], "instance": self.s.instance_id,
                   "image_id": getattr(self.s, "image_id", None), "commit": getattr(self.s, "commit", None),
                   "contract": contract, **({"deadline_s": deadline_s} if deadline_s else {}),
                   **({"languages_requested": languages} if languages is not None else {})}
            self._in_flight[key] = job["id"]
        self.store.save(job)
        self.pool.submit(self._run, job, case, target, known, time.monotonic(), registry)
        return job, False

    def _run(self, job: dict, case: str, target: str | None, known: list[str], submitted: float, registry) -> None:
        started = time.monotonic()
        job.update(status="running", started_at=now_iso(), queue_seconds=round(started - submitted, 1))
        self.store.save(job)
        deadline = started + self.s.job_deadline_s
        try:
            deadline = min(deadline, started + float(job["deadline_s"])) if job.get("deadline_s") else deadline
            self.runner(case, self.s.engine, registry, job["steps"], job, target_language=target, known_identifiers=known,
                        deadline=deadline, on_step=lambda: self.store.save(job),
                        **({"contract": job["contract"]} if job.get("contract", "v4") != "v4" else {}),
                        **({"languages": job["languages_requested"]} if job.get("languages_requested") is not None else {}))
            job["status"] = "done"
        except Exception as e:  # noqa: BLE001 - reported with a stable code, never swallowed; the platform decides
            code = getattr(e, "code", None) or "ENGINE_ERROR"
            job.update(status="error", error={"code": code, "retryable": bool(getattr(e, "retryable", False)),
                                              "type": type(e).__name__, "message": str(e)[:300]})
            for st in job["steps"]:
                if st.get("status") == "running":
                    st["status"] = "error"
            if code == "ENGINE_ERROR":
                log.exception("job %s engine error", job["id"])
        finally:
            job["accounting"] = accounting(job["steps"], time.monotonic() - started, job)
            job["finished_at"] = now_iso()
            try:
                self.store.save(job)
            finally:
                with self._lock:
                    self._in_flight.pop(job["request_key"], None)
            a = job["accounting"]
            log.info("job %s %s%s seconds=%s queue=%s calls=%s/%s cost=%s withheld=%s review=%s degraded=%s",
                     job["id"], job["status"], f" code={job['error']['code']}" if job.get("error") else "",
                     a["seconds"], job.get("queue_seconds"), a["physical_calls"], a["presentation_calls"],
                     a["cost_usd"], len(job.get("withheld_items") or []), len(job.get("review_items") or []),
                     len(job.get("degraded") or []))

    def get(self, job_id: str) -> dict | None:
        return self.store.get(job_id)

    def _platform_job(self, job_id: str) -> dict:
        job = self.store.get(job_id)
        if not job:
            raise NotFound(job_id)
        if job.get("contract") != "platform":
            raise BadRequest("this job was not run under the platform contract")
        if job["status"] != "done":
            raise Conflict(f"job is {job['status']}")
        return job

    def platform_offer(self, job_id: str) -> dict:
        """The exercise pool, evidence and gap texts of a finished platform job (no model call)."""
        from . import platform as PL
        job = self._platform_job(job_id)
        from .telemetry import telemetry
        # `telemetry`: the job's own steps (kind, model, seconds, tokens, cost) and the build that ran it, so the
        # platform's ledger states each stage's real model, time and spend instead of the answering round trip.
        return {"id": job_id, **PL.offer(job), "accounting": job.get("accounting"),
                "engine_version": job.get("engine_version"), "degraded": job.get("degraded") or [],
                "telemetry": telemetry(job)}

    def platform_answer(self, job_id: str, body) -> dict:
        """The platform's single request / VERIFY request answered from the finished job (no model call)."""
        from . import platform as PL
        if not isinstance(body, dict) or not isinstance(body.get("stage"), str):
            raise BadRequest("body must name the stage")
        if not isinstance(body.get("policy_version"), str) or not body["policy_version"].strip():
            raise BadRequest("policy_version is required")
        # Resolve and hash-verify the job's registry snapshot OUTSIDE self._lock so disk I/O
        # for historical jobs never stalls concurrent submit() or load() calls.
        initial_job = self._platform_job(job_id)
        initial_hash = initial_job.get("registry_hash")
        registry = self._resolve_job_registry(initial_job)
        recheck_job = None
        with self._lock:  # one answer at a time per process: the session written by the single request is read by VERIFY
            job = self._platform_job(job_id)
            if job.get("registry_hash") != initial_hash:
                recheck_job = job
            else:
                try:
                    out = PL.answer(job, registry, stage=body["stage"], user_message=body.get("user_message"),
                                    policy_version=body["policy_version"], tool_schema=body.get("tool_schema"))
                except PL.PlatformRequestError as e:
                    raise BadRequest(str(e)) from None
                self.store.save(job)
        if recheck_job is not None:
            registry = self._resolve_job_registry(recheck_job)
            with self._lock:
                job = self._platform_job(job_id)
                if job.get("registry_hash") != recheck_job.get("registry_hash"):
                    raise Conflict("job registry_hash changed concurrently")
                try:
                    out = PL.answer(job, registry, stage=body["stage"], user_message=body.get("user_message"),
                                    policy_version=body["policy_version"], tool_schema=body.get("tool_schema"))
                except PL.PlatformRequestError as e:
                    raise BadRequest(str(e)) from None
                self.store.save(job)
        log.info("platform answer job=%s stage=%s", job_id, body["stage"])
        return out

    def get_status(self, job_id: str) -> dict | None:
        return self.store.get_status(job_id)

    def load(self) -> dict:
        with self._lock:
            n = len(self._in_flight)
        return {"in_progress": n, "workers": self.s.workers, "max_queue": self.s.max_queue}


def accounting(steps: list, seconds: float, job: dict) -> dict:
    """Logical generation stages, physical provider calls and presentation (localisation) calls reported apart (audit P2)."""
    llm = [s for s in steps if s.get("model") not in (None, "-")]
    tot = lambda rows, k: sum(s.get(k) or 0 for s in rows)  # noqa: E731
    pres = [s for s in llm if "LOCALIZE" in s.get("name", "") or "FIDELITY" in s.get("name", "")]
    gen = [s for s in llm if s not in pres]
    return {"logical_calls": job.get("logical_calls", 0),
            "physical_calls": job.get("physical_calls") if job.get("physical_calls") is not None else len(gen),
            "presentation_calls": job.get("presentation_calls", len(pres)),
            "input_tokens": tot(llm, "input_tokens"), "cached_tokens": tot(llm, "cached_tokens"),
            "output_tokens": tot(llm, "output_tokens"), "reasoning_tokens": tot(llm, "reasoning_tokens"),
            "cost_usd": round(tot(llm, "cost_usd"), 5),
            "generation_cost_usd": round(tot(gen, "cost_usd"), 5), "presentation_cost_usd": round(tot(pres, "cost_usd"), 5),
            "seconds": round(seconds, 1)}
