"""SUPERSEDED (pre-v1259 historical service): Source-preserving dosage_ranges alignment to hash-pinned clinical metadata.

SUPERSEDED NOTICE (2026-11-29):
  The pinned `alignment_v3` manifests (A+B = 1,459 rows) are SUPERSEDED by live
  `v1259_clinical_exercise_knowledge_v2`. Do not force-rebase or apply them to
  post-v1259 production; pinned manifest bytes remain untouched as historical evidence.

Operational alignment ONLY — never physician review or clinical approval.
Every manifest, row, report, and audit receipt explicitly records
``clinical_approval: false`` and ``label: "source_preserving_alignment_not_clinical_approval"``.

Security & integrity invariants:
- No arbitrary manifest trust: only hash-pinned manifests under
  ``app/data/registry-import/`` are loadable, and ``execute()`` cryptographically
  re-verifies the passed manifest object against the hash-pinned manifest file on
  disk AND against all 5 hash-pinned repository CSV/JSON sources under
  ``data/registry-import/`` (982 pending-review IDs, 4 overlay-repaired IDs,
  authoritative CSV ranges, and allowed bulk shapes).
- Complete row context guard: all 30 source context fields plus ``version``,
  ``updated_at``, ``updated_by``, ``change_reason``, ``created_at``, and
  ``amount_requirement`` are verified before any write.
- Single PostgreSQL transaction with serialized write locking and bounded total
  operation deadline:
  * ``check`` mode enforces ``SET TRANSACTION READ ONLY`` (zero locks/writes).
  * ``apply`` and ``rollback`` modes acquire the canonical registry write lease
    (``pg_advisory_xact_lock(1380271954, 31)``), generation admission lock
    (``pg_advisory_xact_lock(20261001, 114600)``), ``SHARE ROW EXCLUSIVE`` on
    ``exercise_library``, ``SHARE`` on ``plan_generation_jobs`` (when job gating
    is enabled), and row-level ``FOR UPDATE`` locks in deterministic
    ``exercise_id`` order BEFORE checking ``audit_logs`` and planning writes.
  * When ``plan_generation_jobs`` has Row-Level Security enabled/forced for a
    non-superuser role (such as production ``myrehab_app`` or the migration
    owner), preflight uses the authoritative transaction-local global-visibility
    mechanism (``app.clinic_id = ''``, ``app.bypass_rls = 'on'``, restored
    immediately after counting, matching ``generation_admission_counts``) AND
    verifies from ``pg_policies`` that applicable permissive/restrictive policies
    admit global visibility, failing closed on any unrecognized/denying policy.
- Chunked set-based ``UPDATE ... RETURNING *`` with SQL CAS, v1250 trigger
  version increment verification (``version == before_version + 1``), expected
  source digest verification, strict invariance over all non-mutated columns,
  and a bounded wall-clock ``operation_deadline_ms`` enforced via both monotonic
  deadline checks and dynamically clamped PostgreSQL ``statement_timeout``.
- Transactional read-only media validity preservation guard (zero media writes):
  because media association authority is content-bound
  (``catalogue_candidate_admission.validate_source``,
  ``library_media._approved_association``, and
  ``library_media.library_media_verification`` bind to ``registry_media_review``
  rather than ``exercise_library.version``), alignment performs ZERO writes and
  acquires ZERO locks on ``exercise_media_associations``. Instead, when
  ``exercise_media_associations`` and ``media_assets`` are present, alignment
  captures the exact baseline set of currently valid reviewed associations
  (unchanged IDs, versions, asset hashes, segments, reviews, and pending/rejected
  states) before writing and verifies inside the same transaction after writing
  that 100% of them remain intact and currently valid against ``after_row`` with
  zero promotions or mutations, failing closed if any invariant breaks.
- Rollback semantics (intentionally fail-closed, documented rather than relaxed):
  * Rollback restores exact ``dosage_ranges`` ``before`` values (sorted JSON
    keys) while advancing ``version`` to ``pinned + 2`` via the v1250 trigger
    and recording ``updated_by = ACTOR``, ``change_reason = REASON``.
  * Any post-alignment foreign edit (non-counter row change) or audited
    admin/review event on any row in the scope refuses whole-scope rollback and
    post-apply idempotence check with zero writes (never overwrites later work).
  * Rollback is one-way for a given pinned manifest (re-applying the same
    manifest after rollback is refused); ``times_used`` counter bumps do not
    advance ``version`` and do not interfere with checks or rollback.
"""
from __future__ import annotations

import csv
import datetime as dt
import decimal
import hashlib
import io
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import sqlalchemy as sa

from app.core.registry_media_authority import registry_media_review

CONTRACT = "registry-dosage-range-alignment/3"
SOURCE_CONTRACT = "registry-dosage-range-alignment/3/context"
ALIGNMENT_LABEL = "source_preserving_alignment_not_clinical_approval"
ACTOR = "registry_range_alignment_v3"
REASON = "Source-preserving dosage_ranges alignment to hash-pinned clinical metadata CSV; no clinical approval"
AUDIT_EVENT = "registry.consistency_repair"
ACTION_APPLY = "apply_alignment_v3"
ACTION_ROLLBACK = "rollback_alignment_v3"

# Blocking audit events: any recorded admin edit, retirement, or clinical review decision
# on any target exercise_id refuses the entire batch with zero writes.
BLOCKING_AUDIT_EVENTS: tuple[str, ...] = (
    "registry.metadata.accept",
    "registry.metadata.withdraw",
    "registry.individual_review.decision",
    "registry.exercise.update",
    "registry.exercise.retired",
)

# Canonical PostgreSQL transaction advisory locks shared with ORM/import/admission paths.
REGISTRY_WRITE_LEASE: tuple[int, int] = (1380271954, 31)
GENERATION_ADMISSION_LOCK: tuple[int, int] = (20261001, 114600)

MUTABLE_COLUMNS: frozenset[str] = frozenset(
    {"dosage_ranges", "version", "updated_by", "change_reason", "updated_at"}
)
EXTRA_READ: tuple[str, ...] = (
    "version",
    "updated_at",
    "updated_by",
    "change_reason",
    "created_at",
    "amount_requirement",
)

MANIFEST_DIR = Path(__file__).resolve().parents[1] / "data" / "registry-import"
REPO_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "registry-import"

# Pinned alignment manifests (scope -> (filename, exact SHA-256)).
PINNED_MANIFESTS: dict[str, tuple[str, str]] = {
    "A": (
        "alignment_v3_A_matched_mounted_1341.json",
        "d60a624102eca970a905b163b61bf9d15fbec5a35c2edcab2b27180a6519eb74",
    ),
    "B": (
        "alignment_v3_B_missing_engine_118.json",
        "a61b8d157efe7422c4af22e4935b7ac8ab4ce97cbdc8a50e5b67bae7f1e4449b",
    ),
}
_PIN_TO_SCOPE: dict[str, str] = {pin: scope for scope, (_, pin) in PINNED_MANIFESTS.items()}

# Pinned repository source files verified on every manifest load.
PINNED_REPO_SOURCES: dict[str, str] = {
    "exercise_registry_clinical_metadata.csv": "26aa2fa37f12b95178ad494d570cbd6e08c93361f399dbd203363a22cd318541",
    "exercise_registry_clinical_metadata_pending.csv": "ff88114aa420de31906b038a7c8913f9a2dc3b64b398d61a13abfccbd02115ff",
    "registry_consistency_repairs.json": "90c468de592a02c7e7e0c249e32f819b8a197f6d4f4a179545529e9ea8579b1e",
    "registry_consistency_repairs_v2.json": "867e64b91554d28ddfcd48042f35365565ce2f5540abf84d8b34cbacdbcaa80e",
    "exercise_registry_v5_2461.csv": "f4d4d8e07cc40f09202f15e351299131832cf3f38457ba5859eea749ad507753",
}

_TEST_SCHEMA_RE = re.compile(r"registry_alignment_test_[a-z0-9_]+")
DEFAULT_LOCK_TIMEOUT_MS = 10000
DEFAULT_STATEMENT_TIMEOUT_MS = 60000
DEFAULT_OPERATION_DEADLINE_MS = 30000
MAX_PG_TIMEOUT_MS = 2_147_483_647
WRITE_CHUNK_SIZE = 200

# Authoritative PostgreSQL deparsed RLS policy clauses that admit every row when
# app.clinic_id = '' AND app.bypass_rls = 'on' (matching app/db/rls.py and
# app/db/rls_context_guard.py). Any unrecognized restrictive policy fails closed.
_PERMISSIVE_UNSET_CLINIC_PREFIX = (
    "((NULLIF(current_setting('app.clinic_id'::text, true), ''::text) IS NULL) OR ("
)
_STRICT_BYPASS_PREFIX = "((current_setting('app.bypass_rls'::text, true) = 'on'::text) OR ("


class AlignmentRefused(RuntimeError):
    """Raised when any precondition, source pin, context guard, deadline, or write verification fails."""


class _MappingAttrView:
    """Lightweight attribute adapter for passing a DB row mapping to registry_media_review()."""

    __slots__ = ("_data",)

    def __init__(self, data: Mapping[str, Any]):
        self._data = data

    def __getattr__(self, name: str) -> Any:
        return self._data.get(name)


def _json_default(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical(value: Any) -> str:
    """Deterministic UTF-8 canonical JSON representation (rejects NaN/Infinity)."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _canonical_with_types(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=_json_default,
    )


def _sorted_json_value(value: Any) -> Any:
    """Recursively sort dict keys so PostgreSQL JSON columns store deterministic key order."""
    if isinstance(value, dict):
        return {k: _sorted_json_value(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [_sorted_json_value(item) for item in value]
    return value


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _validate_positive_timeout_ms(name: str, value: Any) -> int:
    if type(value) is not int or value < 1 or value > MAX_PG_TIMEOUT_MS:
        raise AlignmentRefused(f"INVALID_{name.upper()}:{value!r}")
    return value


def source_digest(stored: Mapping[str, Any], fields: Sequence[str]) -> str:
    """SHA-256 digest of the 30-field source context contract."""
    value = {key: stored[key] for key in fields}
    return _sha256_bytes(canonical({"contract": SOURCE_CONTRACT, "source": value}).encode("utf-8"))


def instant(value: Any) -> dt.datetime | None:
    """Parse or normalize a timezone-aware instant to UTC; refuse naive timestamps."""
    if value is None:
        return None
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value)
    if not isinstance(value, dt.datetime) or value.tzinfo is None:
        raise AlignmentRefused("NAIVE_TIMESTAMP")
    return value.astimezone(dt.timezone.utc)


def _column_equal(before: Any, after: Any) -> bool:
    """Exact equality comparison for arbitrary PostgreSQL column values (including datetimes/Decimals)."""
    if isinstance(before, dt.datetime) and isinstance(after, dt.datetime):
        if (before.tzinfo is None) != (after.tzinfo is None):
            return False
        if before.tzinfo is not None:
            return before.astimezone(dt.timezone.utc) == after.astimezone(dt.timezone.utc)
        return before == after
    if isinstance(before, decimal.Decimal) and isinstance(after, decimal.Decimal):
        return before == after
    return _canonical_with_types(before) == _canonical_with_types(after)


def _valid_segment(start: Any, end: Any) -> bool:
    """Matches catalogue_candidate_admission.segment_for validity rules."""
    if start is None and end is None:
        return True
    if start is None or end is None:
        return False
    try:
        s_dec = decimal.Decimal(str(start))
        e_dec = decimal.Decimal(str(end))
    except (ValueError, TypeError, decimal.InvalidOperation):
        return False
    return s_dec.is_finite() and e_dec.is_finite() and s_dec >= 0 and e_dec > s_dec


def verify_pinned_repo_sources(repo_data_dir: Path | None = None) -> dict[str, Any]:
    """Verify all 5 pinned repository source files and extract authoritative ranges/shapes/forbidden IDs.

    Never trusts manifest claims alone: derives authoritative CSV ranges, allowed bulk shapes,
    pending-review IDs (982), and range-repaired overlay IDs (4) directly from the hash-pinned files.
    """
    base = REPO_DATA_DIR if repo_data_dir is None else Path(repo_data_dir)
    raw_files: dict[str, bytes] = {}
    for filename, expected_sha in PINNED_REPO_SOURCES.items():
        path = base / filename
        if not path.is_file():
            raise AlignmentRefused(f"MISSING_PINNED_SOURCE:{filename}")
        raw = path.read_bytes()
        actual_sha = _sha256_bytes(raw)
        if actual_sha != expected_sha:
            raise AlignmentRefused(f"SOURCE_HASH_MISMATCH:{filename}:{actual_sha}")
        raw_files[filename] = raw

    csv_ranges: dict[str, dict[str, Any]] = {}
    for row in csv.DictReader(
        io.StringIO(raw_files["exercise_registry_clinical_metadata.csv"].decode("utf-8"), newline="")
    ):
        cell = (row.get("DosageRanges") or "").strip()
        if cell:
            csv_ranges[row["ExerciseID"]] = json.loads(cell)

    pending_ids: set[str] = set()
    bulk_shapes: set[str] = set()
    for row in csv.DictReader(
        io.StringIO(raw_files["exercise_registry_clinical_metadata_pending.csv"].decode("utf-8"), newline="")
    ):
        eid = row["ExerciseID"]
        pending_ids.add(eid)
        replaces = (row.get("ReplacesDosageRanges") or "").strip()
        if replaces:
            bulk_shapes.add(canonical(json.loads(replaces)))

    range_overlay_ids: set[str] = set()
    for overlay_name in ("registry_consistency_repairs.json", "registry_consistency_repairs_v2.json"):
        packet = json.loads(raw_files[overlay_name])
        for repair in packet.get("repairs", []):
            if "dosage_ranges" in repair.get("after", {}):
                range_overlay_ids.add(repair["exercise_id"])

    return {
        "pins": dict(PINNED_REPO_SOURCES),
        "csv_ranges": csv_ranges,
        "pending_ids": frozenset(pending_ids),
        "range_overlay_ids": frozenset(range_overlay_ids),
        "forbidden_ids": frozenset(pending_ids | range_overlay_ids),
        "allowed_bulk_shapes": frozenset(bulk_shapes),
    }


def validate_manifest(
    manifest: Mapping[str, Any],
    *,
    expected_sha256: str | None = None,
    raw: bytes | None = None,
    forbidden_ids: Sequence[str] | frozenset[str] | set[str] = (),
    authoritative_csv_ranges: Mapping[str, Mapping[str, Any]] | None = None,
    authoritative_bulk_shapes: frozenset[str] | set[str] | None = None,
    expected_pins: Mapping[str, str] | None = None,
) -> set[str]:
    """Validate manifest contract, hashes, non-approval invariants, and direct source correspondence."""
    if expected_sha256 is not None:
        if raw is None or _sha256_bytes(raw) != expected_sha256:
            raise AlignmentRefused("MANIFEST_HASH")

    if (
        not isinstance(manifest, Mapping)
        or manifest.get("contract") != CONTRACT
        or manifest.get("source_contract") != SOURCE_CONTRACT
        or manifest.get("clinical_approval") is not False
        or manifest.get("field") != "dosage_ranges"
        or manifest.get("actor") != ACTOR
        or manifest.get("audit_event") != AUDIT_EVENT
        or manifest.get("audit_action_apply") != ACTION_APPLY
        or manifest.get("audit_action_rollback") != ACTION_ROLLBACK
    ):
        raise AlignmentRefused("MANIFEST_CONTRACT")

    if expected_pins is not None:
        manifest_pins = manifest.get("pins")
        if not isinstance(manifest_pins, Mapping):
            raise AlignmentRefused("MANIFEST_PINS_MISSING")
        for filename, want_sha in expected_pins.items():
            if manifest_pins.get(filename) != want_sha:
                raise AlignmentRefused(f"MANIFEST_PIN_MISMATCH:{filename}")

    shapes = set(manifest.get("allowed_before_shapes") or ())
    if not shapes:
        raise AlignmentRefused("MANIFEST_SHAPES_EMPTY")
    if authoritative_bulk_shapes is not None and shapes != set(authoritative_bulk_shapes):
        raise AlignmentRefused("MANIFEST_SHAPES_MISMATCH")

    source_fields = manifest.get("source_fields")
    if (
        not isinstance(source_fields, list)
        or len(source_fields) != len(set(source_fields))
        or "dosage_ranges" not in source_fields
    ):
        raise AlignmentRefused("MANIFEST_SOURCE_FIELDS")

    rows = manifest.get("rows")
    if not isinstance(rows, list) or not rows:
        raise AlignmentRefused("MANIFEST_ROWS_EMPTY")
    if manifest.get("row_count") != len(rows):
        raise AlignmentRefused("MANIFEST_ROW_COUNT")

    ids_sha = _sha256_bytes("\n".join(r["exercise_id"] for r in rows).encode("utf-8"))
    if manifest.get("ids_sha256") != ids_sha:
        raise AlignmentRefused("MANIFEST_IDS_SHA256")

    forbidden = set(forbidden_ids)
    seen: set[str] = set()
    for row in rows:
        eid = row.get("exercise_id")
        if not isinstance(eid, str) or not eid:
            raise AlignmentRefused("INVALID_EXERCISE_ID")
        if eid in seen:
            raise AlignmentRefused(f"DUPLICATE:{eid}")
        if eid in forbidden:
            raise AlignmentRefused(f"FORBIDDEN_ID:{eid}")
        seen.add(eid)

        if row.get("clinical_approval") is not False:
            raise AlignmentRefused(f"APPROVAL_CLAIM:{eid}")
        if row.get("valid_source_alignment") is not True:
            raise AlignmentRefused(f"INVALID_SOURCE_ALIGNMENT:{eid}")

        before = row.get("before")
        after = row.get("after")
        if (
            canonical(before) not in shapes
            or canonical(after) in shapes
            or not isinstance(after, dict)
            or not after
        ):
            raise AlignmentRefused(f"SHAPE:{eid}")

        if _sha256_bytes(canonical(before).encode("utf-8")) != row.get("before_sha256"):
            raise AlignmentRefused(f"BEFORE_SHA256:{eid}")
        if _sha256_bytes(canonical(after).encode("utf-8")) != row.get("after_sha256"):
            raise AlignmentRefused(f"AFTER_SHA256:{eid}")

        if authoritative_csv_ranges is not None:
            csv_value = authoritative_csv_ranges.get(eid)
            if csv_value is None or canonical(csv_value) != canonical(after):
                raise AlignmentRefused(f"PINNED_CSV_MISMATCH:{eid}")

        ctx = row.get("source_context")
        if (
            not isinstance(ctx, Mapping)
            or set(ctx) != set(source_fields)
            or ctx.get("exercise_id") != eid
            or ctx.get("id") != row.get("row_id")
        ):
            raise AlignmentRefused(f"CONTEXT:{eid}")
        if (
            canonical(ctx["dosage_ranges"]) != canonical(before)
            or ctx.get("is_active") is not True
            or ctx.get("approval_status") != "approved"
            or ctx.get("amount_requirement") is not None
            or row.get("amount_requirement") is not None
        ):
            raise AlignmentRefused(f"CONTEXT_STATE:{eid}")

        if source_digest(ctx, source_fields) != row.get("source_sha256_before"):
            raise AlignmentRefused(f"CONTEXT_DIGEST:{eid}")
        if source_digest({**ctx, "dosage_ranges": after}, source_fields) != row.get("source_sha256_after"):
            raise AlignmentRefused(f"CONTEXT_DIGEST_AFTER:{eid}")

        version = row.get("version")
        if type(version) is not int or version < 1:
            raise AlignmentRefused(f"VERSION:{eid}")
        if instant(row.get("updated_at")) is None:
            raise AlignmentRefused(f"UPDATED_AT:{eid}")
        if instant(row.get("created_at")) is None:
            raise AlignmentRefused(f"CREATED_AT:{eid}")

    return seen


def load_pinned_manifest(
    scope: str,
    *,
    manifest_dir: Path | None = None,
    repo_data_dir: Path | None = None,
    _sources: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Load and cryptographically verify one of the pinned alignment manifests ('A' or 'B')."""
    if scope not in PINNED_MANIFESTS:
        raise AlignmentRefused(f"UNKNOWN_SCOPE:{scope}")
    filename, expected_sha = PINNED_MANIFESTS[scope]
    base = MANIFEST_DIR if manifest_dir is None else Path(manifest_dir)
    path = base / filename
    if not path.is_file():
        raise AlignmentRefused(f"MISSING_PINNED_MANIFEST:{filename}")
    raw = path.read_bytes()
    actual_sha = _sha256_bytes(raw)
    if actual_sha != expected_sha:
        raise AlignmentRefused(f"MANIFEST_HASH_MISMATCH:{filename}:{actual_sha}")

    sources = _sources if _sources is not None else verify_pinned_repo_sources(repo_data_dir=repo_data_dir)
    manifest = json.loads(raw)
    validate_manifest(
        manifest,
        expected_sha256=expected_sha,
        raw=raw,
        forbidden_ids=sources["forbidden_ids"],
        authoritative_csv_ranges=sources["csv_ranges"],
        authoritative_bulk_shapes=sources["allowed_bulk_shapes"],
        expected_pins=sources["pins"],
    )
    return manifest, expected_sha


def _verify_pinned_manifest_object(
    manifest: Mapping[str, Any],
    manifest_sha256: str,
    *,
    manifest_dir: Path | None = None,
    repo_data_dir: Path | None = None,
) -> None:
    """Strictly verify that an in-memory manifest object matches the hash-pinned file on disk."""
    scope = _PIN_TO_SCOPE.get(manifest_sha256)
    if scope is None:
        raise AlignmentRefused(f"UNPINNED_MANIFEST_SHA256:{manifest_sha256}")
    pinned_manifest, _ = load_pinned_manifest(
        scope, manifest_dir=manifest_dir, repo_data_dir=repo_data_dir
    )
    try:
        passed_digest = _sha256_bytes(canonical(manifest).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise AlignmentRefused(f"MANIFEST_OBJECT_UNSERIALIZABLE:{manifest_sha256}") from exc
    pinned_digest = _sha256_bytes(canonical(pinned_manifest).encode("utf-8"))
    if passed_digest != pinned_digest:
        raise AlignmentRefused(f"MANIFEST_OBJECT_MISMATCH:{manifest_sha256}")


def classify(
    row: Mapping[str, Any],
    live: Mapping[str, Any] | None,
    fields: Sequence[str],
    *,
    apply_receipt: Mapping[str, Any] | None = None,
) -> str:
    """Classify one live DB row: 'before' | 'after' | explicit drift reason string."""
    if live is None:
        return "missing"
    if live.get("amount_requirement") is not None:
        return "amount_requirement"

    digest = source_digest(live, fields)
    if digest == row["source_sha256_before"]:
        if live["version"] != row["version"]:
            return "version"
        if instant(live["updated_at"]) != instant(row["updated_at"]):
            return "updated_at"
        if live.get("updated_by") != row.get("updated_by"):
            return "updated_by"
        if "change_reason" in live and live.get("change_reason") != row.get("existing_change_reason"):
            return "change_reason"
        if "created_at" in live and instant(live.get("created_at")) != instant(row.get("created_at")):
            return "created_at"
        return "before"

    if digest == row["source_sha256_after"]:
        if (
            live["version"] != row["version"] + 1
            or live.get("updated_by") != ACTOR
            or ("change_reason" in live and live.get("change_reason") != REASON)
        ):
            return "after_state_foreign_revision"
        if apply_receipt is not None:
            if (
                apply_receipt.get("clinical_approval") is not False
                or apply_receipt.get("row_id") != row["row_id"]
                or apply_receipt.get("after_version") != live["version"]
                or canonical(apply_receipt.get("before")) != canonical(row["before"])
                or canonical(apply_receipt.get("after")) != canonical(row["after"])
            ):
                return "after_state_receipt_mismatch"
        return "after"

    changed = sorted(f for f in fields if canonical(live.get(f)) != canonical(row["source_context"].get(f)))
    return "context:" + ",".join(changed)


def plan(
    read_row: Callable[[str], Mapping[str, Any] | None],
    manifest: Mapping[str, Any],
    *,
    forward: bool = True,
    receipts: Mapping[str, Mapping[str, Any]] | None = None,
    rolled_back_receipts: Mapping[str, Mapping[str, Any]] | None = None,
    require_apply_receipt_for_after: bool = False,
) -> tuple[list[tuple[str, int, int, Any, Any]], list[str], list[str]]:
    """Pure batch planner. Returns ``(writes, noops, drift)``.

    Each write tuple is ``(exercise_id, row_id, expected_version, old_value, new_value)``.
    Any non-empty ``drift`` list causes the executor to refuse the entire batch with zero writes.
    """
    fields = manifest["source_fields"]
    active = receipts or {}
    rolled_back = rolled_back_receipts or {}
    writes: list[tuple[str, int, int, Any, Any]] = []
    noops: list[str] = []
    drift: list[str] = []

    for row in manifest["rows"]:
        eid = row["exercise_id"]
        live = read_row(eid)
        receipt = active.get(eid)
        rb = rolled_back.get(eid)
        state = classify(row, live, fields, apply_receipt=receipt)

        if forward:
            if state == "before":
                if receipt is not None:
                    drift.append(f"{eid}:unexpected_active_receipt")
                elif rb is not None:
                    drift.append(f"{eid}:already_rolled_back")
                else:
                    writes.append((eid, row["row_id"], row["version"], row["before"], row["after"]))
            elif state == "after":
                if require_apply_receipt_for_after and receipt is None:
                    drift.append(f"{eid}:after_without_audit_receipt")
                else:
                    noops.append(eid)
            else:
                drift.append(f"{eid}:{state}")
        else:
            if receipt is None:
                if rb is not None:
                    # Already rolled back by this exact manifest; verify before digest still holds
                    # and version is at least the recorded rollback version.
                    if (
                        live is not None
                        and live.get("amount_requirement") is None
                        and source_digest(live, fields) == row["source_sha256_before"]
                        and isinstance(live.get("version"), int)
                        and live["version"] >= rb["after_version"]
                    ):
                        noops.append(eid)
                    else:
                        drift.append(f"{eid}:post_rollback_drift:{state}")
                elif state == "before":
                    noops.append(eid)
                else:
                    drift.append(f"{eid}:no_receipt:{state}")
                continue

            if (
                state != "after"
                or receipt.get("clinical_approval") is not False
                or receipt.get("row_id", row["row_id"]) != row["row_id"]
                or canonical(receipt.get("before")) != canonical(row["before"])
                or canonical(receipt.get("after")) != canonical(row["after"])
                or receipt.get("after_version") != row["version"] + 1
            ):
                drift.append(f"{eid}:rollback:{state}")
                continue
            writes.append((eid, row["row_id"], row["version"] + 1, row["after"], row["before"]))

    return writes, noops, drift


def _validate_schema_name(schema: str) -> str:
    if schema != "public" and not _TEST_SCHEMA_RE.fullmatch(schema):
        raise AlignmentRefused(f"UNAPPROVED_SCHEMA:{schema}")
    return schema


def _quote_ident(connection: Any, ident: str) -> str:
    return connection.dialect.identifier_preparer.quote(ident)


def _table_exists(connection: Any, schema: str, table_name: str) -> bool:
    q_schema = _quote_ident(connection, schema)
    q_table = _quote_ident(connection, table_name)
    return (
        connection.execute(
            sa.text("SELECT to_regclass(:ident) IS NOT NULL"),
            {"ident": f"{q_schema}.{q_table}"},
        ).scalar_one()
        is True
    )


def _policy_admits_global_visibility(qual: str | None) -> bool:
    """Return True only when a PostgreSQL policy expression provably admits all rows
    under ``app.clinic_id = ''`` AND ``app.bypass_rls = 'on'``."""
    if qual is None:
        return False
    normalized = " ".join(qual.split())
    if normalized.lower() == "true":
        return True
    return normalized.startswith(_PERMISSIVE_UNSET_CLINIC_PREFIX) or normalized.startswith(
        _STRICT_BYPASS_PREFIX
    )


def _is_query_canceled(exc: BaseException) -> bool:
    for candidate in (exc, getattr(exc, "orig", None), getattr(exc, "__cause__", None)):
        if candidate is None:
            continue
        code = getattr(candidate, "pgcode", None) or getattr(candidate, "sqlstate", None)
        if code == "57014":
            return True
    return False


def _enforce_deadline(
    connection: Any,
    *,
    deadline_mono: float,
    operation_deadline_ms: int,
    statement_timeout_ms: int,
) -> None:
    """Abort transaction if total operation deadline is exhausted; clamp PG statement_timeout."""
    remaining_ms = int((deadline_mono - time.monotonic()) * 1000)
    if remaining_ms <= 0:
        raise AlignmentRefused(f"OPERATION_DEADLINE_EXCEEDED:{operation_deadline_ms}ms")
    effective_stmt_ms = min(statement_timeout_ms, max(1, remaining_ms))
    connection.execute(sa.text(f"SET LOCAL statement_timeout = '{effective_stmt_ms}'"))


def _verify_and_count_in_flight_jobs(connection: Any, *, schema: str) -> int:
    """Count queued/running generation jobs across ALL clinics, failing closed on any RLS blind spot.

    Uses the authoritative existing admission mechanism (``app.clinic_id = ''`` +
    ``app.bypass_rls = 'on'`` transaction-local, restored immediately after counting,
    identical to ``app/db/generation_admission.py``) and verifies from ``pg_policies``
    that applicable policies actually admit global visibility under those settings.
    """
    q_schema = _quote_ident(connection, schema)
    rls_state = connection.execute(
        sa.text(
            """
            SELECT c.relrowsecurity,
                   c.relforcerowsecurity,
                   (SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user) AS privileged,
                   (pg_get_userbyid(c.relowner) = current_user) AS is_owner
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema AND c.relname = 'plan_generation_jobs'
            """
        ),
        {"schema": schema},
    ).mappings().one_or_none()
    if rls_state is None:
        raise AlignmentRefused("PLAN_GENERATION_JOBS_TABLE_MISSING")

    subject_to_rls = bool(rls_state["relrowsecurity"]) and not (
        bool(rls_state["privileged"])
        or (bool(rls_state["is_owner"]) and not bool(rls_state["relforcerowsecurity"]))
    )

    if not subject_to_rls:
        return int(
            connection.execute(
                sa.text(
                    f"SELECT count(*) FROM {q_schema}.plan_generation_jobs "
                    "WHERE status IN ('queued', 'running')"
                )
            ).scalar_one()
        )

    # Verify applicable pg_policies admit global visibility under (app.clinic_id='', app.bypass_rls='on').
    policies = connection.execute(
        sa.text(
            """
            SELECT policyname, permissive, qual
            FROM pg_policies
            WHERE schemaname = :schema
              AND tablename = 'plan_generation_jobs'
              AND cmd IN ('ALL', 'SELECT')
              AND (
                  'public' = ANY(roles)
                  OR EXISTS (
                      SELECT 1
                      FROM unnest(roles) AS r
                      WHERE pg_has_role(current_user, r, 'MEMBER')
                  )
              )
            """
        ),
        {"schema": schema},
    ).mappings().all()

    permissive_pols = [p for p in policies if str(p["permissive"]).upper() == "PERMISSIVE"]
    restrictive_pols = [p for p in policies if str(p["permissive"]).upper() == "RESTRICTIVE"]

    # PostgreSQL requires at least one matching PERMISSIVE policy AND every RESTRICTIVE policy to pass.
    if not any(_policy_admits_global_visibility(p["qual"]) for p in permissive_pols):
        raise AlignmentRefused("GENERATION_JOBS_RLS_VISIBILITY_UNVERIFIED")
    if any(not _policy_admits_global_visibility(p["qual"]) for p in restrictive_pols):
        raise AlignmentRefused("GENERATION_JOBS_RLS_VISIBILITY_UNVERIFIED")

    # Apply transaction-local global visibility context (same mechanism as generation_admission_counts),
    # verify BOTH settings took effect (prevents S3 clinic_id + bypass_rls mismatch), count, and restore.
    caller_clinic, caller_bypass = connection.execute(
        sa.text(
            "SELECT COALESCE(current_setting('app.clinic_id', true), ''), "
            "       COALESCE(current_setting('app.bypass_rls', true), '')"
        )
    ).one()
    try:
        effective_clinic, effective_bypass = connection.execute(
            sa.text(
                "SELECT pg_catalog.set_config('app.clinic_id', '', true), "
                "       pg_catalog.set_config('app.bypass_rls', 'on', true)"
            )
        ).one()
        if effective_clinic != "" or effective_bypass != "on":
            raise AlignmentRefused("GENERATION_JOBS_RLS_VISIBILITY_UNVERIFIED")
        in_flight = int(
            connection.execute(
                sa.text(
                    f"SELECT count(*) FROM {q_schema}.plan_generation_jobs "
                    "WHERE status IN ('queued', 'running')"
                )
            ).scalar_one()
        )
    finally:
        connection.execute(
            sa.text(
                "SELECT pg_catalog.set_config('app.clinic_id', :clinic, true), "
                "       pg_catalog.set_config('app.bypass_rls', :bypass, true)"
            ),
            {"clinic": caller_clinic, "bypass": caller_bypass},
        )
    return in_flight


def _reflect_tables(
    connection: Any,
    schema: str,
) -> tuple[sa.Table, sa.Table, bool]:
    """Reflect target tables ONCE before acquiring write locks so catalog queries never extend lock hold."""
    metadata = sa.MetaData()
    ex_table = sa.Table("exercise_library", metadata, schema=schema, autoload_with=connection)
    audit_table = sa.Table("audit_logs", metadata, schema=schema, autoload_with=connection)
    has_media = _table_exists(connection, schema, "exercise_media_associations") and _table_exists(
        connection, schema, "media_assets"
    )
    return ex_table, audit_table, has_media


def _preflight_and_lock(
    connection: Any,
    *,
    schema: str,
    mode: str,
    check_jobs: bool,
    lock_timeout_ms: int,
    statement_timeout_ms: int,
    operation_deadline_ms: int,
    deadline_mono: float,
    already_read_only: bool = False,
) -> tuple[sa.Table, sa.Table, bool]:
    """Run transaction preflight, table reflection, locking, trigger verification, and job gating.

    Returns ``(ex_table, audit_table, has_media)`` where ``has_media`` is True when both
    ``exercise_media_associations`` and ``media_assets`` exist in ``schema``.
    """
    q_schema = _quote_ident(connection, schema)

    if mode == "check":
        if not already_read_only:
            # MUST be the first statement executed in a read-only check transaction.
            connection.execute(sa.text("SET TRANSACTION READ ONLY"))
        ro = connection.execute(sa.text("SHOW transaction_read_only")).scalar_one()
        if str(ro).lower() != "on":
            raise AlignmentRefused("CHECK_TRANSACTION_NOT_READ_ONLY")
        _enforce_deadline(
            connection,
            deadline_mono=deadline_mono,
            operation_deadline_ms=operation_deadline_ms,
            statement_timeout_ms=statement_timeout_ms,
        )
        ex_table, audit_table, has_media = _reflect_tables(connection, schema)
    else:
        isolation = connection.execute(sa.text("SHOW transaction_isolation")).scalar_one()
        if str(isolation).lower() != "read committed":
            raise AlignmentRefused(f"ISOLATION_LEVEL_NOT_READ_COMMITTED:{isolation}")
        connection.execute(sa.text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}'"))
        _enforce_deadline(
            connection,
            deadline_mono=deadline_mono,
            operation_deadline_ms=operation_deadline_ms,
            statement_timeout_ms=statement_timeout_ms,
        )
        # Reflect tables BEFORE taking table locks so SQLAlchemy catalog queries do not extend lock hold.
        ex_table, audit_table, has_media = _reflect_tables(connection, schema)
        # 1. Canonical registry write lease (matches ExerciseLibrary ORM flush guard & CSV importer).
        connection.execute(
            sa.text("SELECT pg_advisory_xact_lock(:ns, :key)"),
            {"ns": REGISTRY_WRITE_LEASE[0], "key": REGISTRY_WRITE_LEASE[1]},
        )
        # 2. Generation admission lock (matches app.db.generation_admission).
        if check_jobs:
            connection.execute(
                sa.text("SELECT pg_advisory_xact_lock(:ns, :key)"),
                {"ns": GENERATION_ADMISSION_LOCK[0], "key": GENERATION_ADMISSION_LOCK[1]},
            )
        # 3. Block all concurrent DML/FOR UPDATE on exercise_library while keeping SELECT reads open.
        connection.execute(sa.text(f"LOCK TABLE {q_schema}.exercise_library IN SHARE ROW EXCLUSIVE MODE"))
        # 4. Block concurrent inserts/updates to plan_generation_jobs while verifying 0 in-flight jobs.
        if check_jobs:
            connection.execute(sa.text(f"LOCK TABLE {q_schema}.plan_generation_jobs IN SHARE MODE"))

    # Verify the v1250 revision trigger is installed and enabled on this schema's exercise_library.
    trigger_ok = connection.execute(
        sa.text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                JOIN pg_namespace cn ON cn.oid = c.relnamespace
                JOIN pg_proc p ON p.oid = t.tgfoid
                JOIN pg_namespace pn ON pn.oid = p.pronamespace
                WHERE cn.nspname = :schema
                  AND c.relname = 'exercise_library'
                  AND t.tgname = 'zz_registry_review_revision'
                  AND t.tgtype = 19
                  AND t.tgenabled IN ('O', 'A')
                  AND NOT t.tgisinternal
                  AND p.proname = 'registry_review_revision'
                  AND pn.nspname = :schema
            )
            """
        ),
        {"schema": schema},
    ).scalar_one()
    if not trigger_ok:
        raise AlignmentRefused("REVISION_TRIGGER_UNAVAILABLE")

    if check_jobs:
        in_flight = _verify_and_count_in_flight_jobs(connection, schema=schema)
        if in_flight:
            raise AlignmentRefused(f"GENERATION_JOBS_IN_FLIGHT:{in_flight}")

    return ex_table, audit_table, has_media


def _check_audit_and_load_receipts(
    connection: Any,
    audit_table: sa.Table,
    ids: Sequence[str],
    manifest_sha256: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Verify zero blocking edits/reviews in audit_logs and load apply/rollback receipts."""
    blocking = connection.execute(
        sa.select(audit_table.c.resource_id, audit_table.c.event_type, audit_table.c.id)
        .where(
            audit_table.c.resource_id.in_(ids),
            audit_table.c.event_type.in_(BLOCKING_AUDIT_EVENTS),
        )
        .order_by(audit_table.c.id)
    ).all()
    if blocking:
        sample = [(r[0], r[1], r[2]) for r in blocking[:10]]
        raise AlignmentRefused(f"AUDITED_EDIT_OR_REVIEW ({len(blocking)}): {sample}")

    rows = connection.execute(
        sa.select(audit_table.c.id, audit_table.c.resource_id, audit_table.c.action, audit_table.c.detail)
        .where(
            audit_table.c.event_type == AUDIT_EVENT,
            audit_table.c.resource_type == "exercise_library",
            audit_table.c.resource_id.in_(ids),
            audit_table.c.action.in_((ACTION_APPLY, ACTION_ROLLBACK)),
        )
        .order_by(audit_table.c.id)
    ).all()

    active_this: dict[str, dict[str, Any]] = {}
    rolled_back_this: dict[str, dict[str, Any]] = {}
    foreign_active: dict[str, str] = {}

    for audit_id, resource_id, action, detail_raw in rows:
        try:
            detail = json.loads(detail_raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise AlignmentRefused(f"MALFORMED_ALIGNMENT_RECEIPT:{audit_id}") from exc
        if detail.get("contract") != CONTRACT or detail.get("clinical_approval") is not False:
            raise AlignmentRefused(f"INVALID_ALIGNMENT_RECEIPT:{audit_id}")
        eid = detail.get("exercise_id")
        if eid != resource_id:
            raise AlignmentRefused(f"RECEIPT_RESOURCE_MISMATCH:{audit_id}")
        rec_sha = detail.get("manifest_sha256")
        if rec_sha == manifest_sha256:
            if action == ACTION_APPLY:
                active_this[eid] = {**detail, "audit_id": audit_id}
                rolled_back_this.pop(eid, None)
            elif action == ACTION_ROLLBACK:
                active_this.pop(eid, None)
                rolled_back_this[eid] = {**detail, "audit_id": audit_id}
        else:
            if action == ACTION_APPLY:
                foreign_active[eid] = str(rec_sha)
            elif action == ACTION_ROLLBACK:
                foreign_active.pop(eid, None)

    if foreign_active:
        sample = sorted(foreign_active.items())[:10]
        raise AlignmentRefused(f"FOREIGN_ALIGNMENT_RECEIPT ({len(foreign_active)}): {sample}")

    return active_this, rolled_back_this


def _media_association_signature(item: Mapping[str, Any]) -> tuple[Any, ...]:
    """Canonical immutable identity tuple of one exercise_media_associations row."""
    seg_s = (
        None
        if item.get("segment_start_seconds") is None
        else str(decimal.Decimal(str(item["segment_start_seconds"])))
    )
    seg_e = (
        None
        if item.get("segment_end_seconds") is None
        else str(decimal.Decimal(str(item["segment_end_seconds"])))
    )
    rev_c = canonical(item["review"]) if isinstance(item.get("review"), Mapping) else None
    rev_at = instant(item["reviewed_at"]).isoformat() if item.get("reviewed_at") is not None else None
    return (
        int(item["id"]),
        str(item["exercise_id"]),
        int(item["exercise_version"]),
        str(item["asset_id"]),
        seg_s,
        seg_e,
        str(item.get("review_state")),
        rev_c,
        rev_at,
        str(item.get("asset_content_sha256")),
    )


def _load_media_associations(
    connection: Any,
    schema: str,
    ids: Sequence[str],
) -> tuple[dict[str, list[dict[str, Any]]], list[tuple[Any, ...]]]:
    """Read-only snapshot of target rows' exercise_media_associations joined with media_assets."""
    q_schema = _quote_ident(connection, schema)
    rows = connection.execute(
        sa.text(
            f"""
            SELECT ema.id,
                   ema.exercise_id,
                   ema.exercise_version,
                   ema.asset_id,
                   ema.segment_start_seconds,
                   ema.segment_end_seconds,
                   ema.review_state,
                   ema.review,
                   ema.reviewed_at,
                   ma.content_sha256 AS asset_content_sha256
            FROM {q_schema}.exercise_media_associations AS ema
            JOIN {q_schema}.media_assets AS ma ON ma.id = ema.asset_id
            WHERE ema.exercise_id = ANY(:ids)
            ORDER BY ema.id
            """
        ),
        {"ids": list(ids)},
    ).mappings().all()

    by_eid: dict[str, list[dict[str, Any]]] = {}
    all_signatures: list[tuple[Any, ...]] = []
    for r in rows:
        item = dict(r)
        eid = str(item["exercise_id"])
        by_eid.setdefault(eid, []).append(item)
        all_signatures.append(_media_association_signature(item))
    return by_eid, all_signatures


def _valid_media_association_signatures(
    row_mapping: Mapping[str, Any],
    assoc_rows: Sequence[Mapping[str, Any]],
) -> list[tuple[Any, ...]]:
    """Return canonical signatures of associations currently valid under content-bound authority.

    Matches catalogue_candidate_admission.validate_source exactly: offerable row,
    current registry_media_review(row), approved association carrying that exact
    review dict, matching asset bytes, and valid segment. Never compares row.version.
    """
    if not (bool(row_mapping.get("is_active")) and row_mapping.get("approval_status") == "approved"):
        return []
    current_review = registry_media_review(_MappingAttrView(row_mapping))
    if current_review is None:
        return []
    current_review_canonical = canonical(current_review)
    current_sha = current_review.get("content_sha256")
    out: list[tuple[Any, ...]] = []
    for item in assoc_rows:
        if item.get("review_state") != "approved":
            continue
        item_review = item.get("review")
        if not isinstance(item_review, Mapping):
            continue
        if canonical(item_review) != current_review_canonical:
            continue
        if item.get("asset_content_sha256") != current_sha:
            continue
        if not _valid_segment(item.get("segment_start_seconds"), item.get("segment_end_seconds")):
            continue
        out.append(_media_association_signature(item))
    return out


def _execute_locked(
    connection: Any,
    manifest: Mapping[str, Any],
    manifest_sha256: str,
    *,
    mode: str,
    schema: str,
    ex_table: sa.Table,
    audit_table: sa.Table,
    has_media_tables: bool,
    statement_timeout_ms: int,
    operation_deadline_ms: int,
    deadline_mono: float,
) -> dict[str, Any]:
    """Internal executor invoked AFTER manifest verification, table reflection, and preflight/locking."""
    q_schema = _quote_ident(connection, schema)

    fields = manifest["source_fields"]
    ids = [r["exercise_id"] for r in manifest["rows"]]
    forward = mode != "rollback"

    _enforce_deadline(
        connection,
        deadline_mono=deadline_mono,
        operation_deadline_ms=operation_deadline_ms,
        statement_timeout_ms=statement_timeout_ms,
    )

    # Lock & read ALL columns of every target row in deterministic exercise_id order.
    select_stmt = (
        sa.select(ex_table)
        .where(ex_table.c.exercise_id.in_(ids))
        .order_by(ex_table.c.exercise_id)
    )
    if mode != "check":
        select_stmt = select_stmt.with_for_update()
    live_rows = {row["exercise_id"]: dict(row) for row in connection.execute(select_stmt).mappings()}

    # Check audit_logs AFTER acquiring table/row locks so no concurrent edit/review can race.
    active_receipts, rolled_back_receipts = _check_audit_and_load_receipts(
        connection, audit_table, ids, manifest_sha256
    )

    writes, noops, drift = plan(
        lambda eid: live_rows.get(eid),
        manifest,
        forward=forward,
        receipts=active_receipts,
        rolled_back_receipts=rolled_back_receipts,
        require_apply_receipt_for_after=True,
    )

    before_media_by_eid: dict[str, list[dict[str, Any]]] = {}
    before_media_all_sigs: list[tuple[Any, ...]] = []
    before_valid_by_eid: dict[str, list[tuple[Any, ...]]] = {}
    if has_media_tables:
        before_media_by_eid, before_media_all_sigs = _load_media_associations(connection, schema, ids)
        for eid in ids:
            live = live_rows.get(eid)
            if live is not None:
                sigs = _valid_media_association_signatures(live, before_media_by_eid.get(eid, ()))
                if sigs:
                    before_valid_by_eid[eid] = sigs

    c14_flagged = [
        r["exercise_id"]
        for r in manifest["rows"]
        if r.get("checks", {}).get("c14_engine_duration_read_from_partial_free_text") is True
    ]

    valid_media_before = sum(len(sigs) for sigs in before_valid_by_eid.values())

    report: dict[str, Any] = {
        "contract": CONTRACT,
        "label": ALIGNMENT_LABEL,
        "clinical_approval": False,
        "scope": manifest["scope"],
        "mode": mode,
        "schema": schema,
        "manifest_sha256": manifest_sha256,
        "pinned_csv_sha256": PINNED_REPO_SOURCES["exercise_registry_clinical_metadata.csv"],
        "rows": len(ids),
        "would_write": len(writes),
        "noop": len(noops),
        "drift": drift,
        "written": 0,
        "c14_flagged_count": len(c14_flagged),
        "media_associations_table_present": has_media_tables,
        "media_associations_valid_before": valid_media_before,
        "media_associations_preserved": valid_media_before if (mode == "check" and not drift) else 0,
        "media_associations_written": 0,
    }
    if drift:
        raise AlignmentRefused(f"DRIFT, nothing written ({len(drift)}): {', '.join(drift[:20])}")
    if mode == "check":
        return report

    by_id = {r["exercise_id"]: r for r in manifest["rows"]}
    all_columns = list(ex_table.c.keys())
    protected_columns = [c for c in all_columns if c not in MUTABLE_COLUMNS]
    now = dt.datetime.now(dt.timezone.utc)
    audit_action = ACTION_APPLY if forward else ACTION_ROLLBACK

    chunk_update_sql = sa.text(
        f"""
        UPDATE {q_schema}.exercise_library AS el
        SET dosage_ranges = CAST(v.new_dosage_ranges_text AS json),
            updated_by = :actor,
            change_reason = :reason,
            updated_at = :now
        FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS v(
            exercise_id text,
            row_id integer,
            expected_version integer,
            new_dosage_ranges_text text
        )
        WHERE el.exercise_id = v.exercise_id
          AND el.id = v.row_id
          AND el.version = v.expected_version
        RETURNING el.*
        """
    )

    updated_rows_by_eid: dict[str, dict[str, Any]] = {}

    for start in range(0, len(writes), WRITE_CHUNK_SIZE):
        _enforce_deadline(
            connection,
            deadline_mono=deadline_mono,
            operation_deadline_ms=operation_deadline_ms,
            statement_timeout_ms=statement_timeout_ms,
        )
        chunk = writes[start : start + WRITE_CHUNK_SIZE]
        sorted_by_eid: dict[str, Any] = {}
        payload_items = []
        for eid, row_id, expected_version, _old, new in chunk:
            sorted_new = _sorted_json_value(new)
            sorted_by_eid[eid] = sorted_new
            payload_items.append(
                {
                    "exercise_id": eid,
                    "row_id": row_id,
                    "expected_version": expected_version,
                    "new_dosage_ranges_text": canonical(sorted_new),
                }
            )

        returned_rows = {
            r["exercise_id"]: dict(r)
            for r in connection.execute(
                chunk_update_sql,
                {
                    "actor": ACTOR,
                    "reason": REASON,
                    "now": now,
                    "payload": canonical(payload_items),
                },
            ).mappings()
        }

        if len(returned_rows) != len(chunk):
            missing = next((eid for eid, *_ in chunk if eid not in returned_rows), chunk[0][0])
            raise AlignmentRefused(f"CAS_FAILED:{missing}")

        for eid, row_id, expected_version, _old, _new in chunk:
            before_full = live_rows[eid]
            after_full = returned_rows[eid]
            if after_full["version"] != expected_version + 1:
                raise AlignmentRefused(f"VERSION_TRIGGER_FAILED:{eid}")

            want_digest = by_id[eid]["source_sha256_after" if forward else "source_sha256_before"]
            if source_digest(after_full, fields) != want_digest or after_full["amount_requirement"] is not None:
                raise AlignmentRefused(f"WRITE_MISMATCH_OR_PROTECTED_FIELD_CHANGED:{eid}")

            for col in protected_columns:
                if not _column_equal(before_full[col], after_full[col]):
                    raise AlignmentRefused(f"PROTECTED_COLUMN_CHANGED:{eid}:{col}")

            updated_rows_by_eid[eid] = after_full

        audit_batch: list[dict[str, Any]] = []
        for eid, row_id, expected_version, old, _new in chunk:
            before_full = live_rows[eid]
            after_full = returned_rows[eid]
            sorted_new = sorted_by_eid[eid]
            detail: dict[str, Any] = {
                "contract": CONTRACT,
                "label": ALIGNMENT_LABEL,
                "clinical_approval": False,
                "scope": manifest["scope"],
                "manifest_sha256": manifest_sha256,
                "pinned_csv_sha256": PINNED_REPO_SOURCES["exercise_registry_clinical_metadata.csv"],
                "exercise_id": eid,
                "row_id": row_id,
                "field": "dosage_ranges",
                "before": old,
                "after": sorted_new,
                "before_version": expected_version,
                "after_version": after_full["version"],
                "before_updated_at": instant(before_full["updated_at"]).isoformat(),
                "before_updated_by": before_full["updated_by"],
                "before_change_reason": before_full["change_reason"],
            }
            if eid in before_valid_by_eid:
                detail["media_associations_preserved"] = [int(sig[0]) for sig in before_valid_by_eid[eid]]
            audit_batch.append(
                {
                    "timestamp": now.replace(tzinfo=None),
                    "event_type": AUDIT_EVENT,
                    "actor_role": "system",
                    "resource_type": "exercise_library",
                    "resource_id": eid,
                    "action": audit_action,
                    "detail": canonical(detail),
                    "success": "true",
                }
            )

        connection.execute(audit_table.insert().values(audit_batch))
        report["written"] += len(chunk)

    # Transactional read-only media validity preservation guard: confirm zero mutations
    # in exercise_media_associations and 100% exact unchanged preservation of every
    # currently valid association against post-UPDATE exercise_library rows.
    if has_media_tables:
        after_media_by_eid, after_media_all_sigs = _load_media_associations(connection, schema, ids)
        if after_media_all_sigs != before_media_all_sigs:
            raise AlignmentRefused("MEDIA_ASSOCIATION_TABLE_MUTATED_DURING_ALIGNMENT")
        after_valid_total = 0
        for eid in ids:
            row_after = updated_rows_by_eid.get(eid, live_rows[eid])
            after_sigs = _valid_media_association_signatures(row_after, after_media_by_eid.get(eid, ()))
            expected_sigs = before_valid_by_eid.get(eid, [])
            if after_sigs != expected_sigs:
                raise AlignmentRefused(f"MEDIA_AUTHORITY_PRESERVATION_FAILED:{eid}")
            after_valid_total += len(after_sigs)
        report["media_associations_preserved"] = after_valid_total

    _enforce_deadline(
        connection,
        deadline_mono=deadline_mono,
        operation_deadline_ms=operation_deadline_ms,
        statement_timeout_ms=statement_timeout_ms,
    )
    return report


def execute(
    connection: Any,
    manifest: Mapping[str, Any],
    manifest_sha256: str,
    *,
    mode: str = "check",
    check_jobs: bool = True,
    schema: str = "public",
    manifest_dir: Path | None = None,
    repo_data_dir: Path | None = None,
    lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
    statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    operation_deadline_ms: int = DEFAULT_OPERATION_DEADLINE_MS,
    already_read_only: bool = False,
) -> dict[str, Any]:
    """Execute 'check', 'apply', or 'rollback' inside the caller's PostgreSQL transaction.

    Caller owns commit/rollback. Raises AlignmentRefused on any guard violation with zero writes.
    Always strictly verifies the manifest object against the hash-pinned manifest file on disk
    and all 5 hash-pinned repository sources BEFORE acquiring locks.
    """
    if mode not in ("check", "apply", "rollback"):
        raise AlignmentRefused(f"INVALID_MODE:{mode}")
    _validate_schema_name(schema)
    if connection.dialect.name != "postgresql":
        raise AlignmentRefused(f"POSTGRESQL_REQUIRED:{connection.dialect.name}")
    lock_timeout_ms = _validate_positive_timeout_ms("lock_timeout_ms", lock_timeout_ms)
    statement_timeout_ms = _validate_positive_timeout_ms("statement_timeout_ms", statement_timeout_ms)
    operation_deadline_ms = _validate_positive_timeout_ms("operation_deadline_ms", operation_deadline_ms)

    # Strictly re-verify pinned manifest object AND repo sources BEFORE acquiring any locks.
    _verify_pinned_manifest_object(
        manifest,
        manifest_sha256,
        manifest_dir=manifest_dir,
        repo_data_dir=repo_data_dir,
    )

    deadline_mono = time.monotonic() + (operation_deadline_ms / 1000.0)
    try:
        ex_table, audit_table, has_media = _preflight_and_lock(
            connection,
            schema=schema,
            mode=mode,
            check_jobs=check_jobs,
            lock_timeout_ms=lock_timeout_ms,
            statement_timeout_ms=statement_timeout_ms,
            operation_deadline_ms=operation_deadline_ms,
            deadline_mono=deadline_mono,
            already_read_only=already_read_only,
        )

        return _execute_locked(
            connection,
            manifest,
            manifest_sha256,
            mode=mode,
            schema=schema,
            ex_table=ex_table,
            audit_table=audit_table,
            has_media_tables=has_media,
            statement_timeout_ms=statement_timeout_ms,
            operation_deadline_ms=operation_deadline_ms,
            deadline_mono=deadline_mono,
        )
    except Exception as exc:  # noqa: BLE001
        if _is_query_canceled(exc) and time.monotonic() >= deadline_mono - 0.01:
            raise AlignmentRefused(f"OPERATION_DEADLINE_EXCEEDED:{operation_deadline_ms}ms") from exc
        raise


def execute_scopes(
    connection: Any,
    scopes: Sequence[str],
    *,
    mode: str = "check",
    check_jobs: bool = True,
    schema: str = "public",
    manifest_dir: Path | None = None,
    repo_data_dir: Path | None = None,
    lock_timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS,
    statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    operation_deadline_ms: int = DEFAULT_OPERATION_DEADLINE_MS,
    already_read_only: bool = False,
) -> dict[str, Any]:
    """Execute one or more pinned scopes atomically inside a single PostgreSQL transaction."""
    if mode not in ("check", "apply", "rollback"):
        raise AlignmentRefused(f"INVALID_MODE:{mode}")
    if not scopes or len(set(scopes)) != len(scopes):
        raise AlignmentRefused("INVALID_SCOPE_LIST")
    _validate_schema_name(schema)
    if connection.dialect.name != "postgresql":
        raise AlignmentRefused(f"POSTGRESQL_REQUIRED:{connection.dialect.name}")
    lock_timeout_ms = _validate_positive_timeout_ms("lock_timeout_ms", lock_timeout_ms)
    statement_timeout_ms = _validate_positive_timeout_ms("statement_timeout_ms", statement_timeout_ms)
    operation_deadline_ms = _validate_positive_timeout_ms("operation_deadline_ms", operation_deadline_ms)

    # Verify all pinned repo sources and manifests ONCE BEFORE taking any locks.
    sources = verify_pinned_repo_sources(repo_data_dir=repo_data_dir)
    ordered = list(scopes) if mode != "rollback" else list(reversed(scopes))
    loaded = [
        (
            scope,
            *load_pinned_manifest(
                scope,
                manifest_dir=manifest_dir,
                repo_data_dir=repo_data_dir,
                _sources=sources,
            ),
        )
        for scope in ordered
    ]

    deadline_mono = time.monotonic() + (operation_deadline_ms / 1000.0)
    try:
        ex_table, audit_table, has_media = _preflight_and_lock(
            connection,
            schema=schema,
            mode=mode,
            check_jobs=check_jobs,
            lock_timeout_ms=lock_timeout_ms,
            statement_timeout_ms=statement_timeout_ms,
            operation_deadline_ms=operation_deadline_ms,
            deadline_mono=deadline_mono,
            already_read_only=already_read_only,
        )

        per_scope: list[dict[str, Any]] = []
        for _scope, manifest, manifest_sha in loaded:
            rep = _execute_locked(
                connection,
                manifest,
                manifest_sha,
                mode=mode,
                schema=schema,
                ex_table=ex_table,
                audit_table=audit_table,
                has_media_tables=has_media,
                statement_timeout_ms=statement_timeout_ms,
                operation_deadline_ms=operation_deadline_ms,
                deadline_mono=deadline_mono,
            )
            per_scope.append(rep)
    except Exception as exc:  # noqa: BLE001
        if _is_query_canceled(exc) and time.monotonic() >= deadline_mono - 0.01:
            raise AlignmentRefused(f"OPERATION_DEADLINE_EXCEEDED:{operation_deadline_ms}ms") from exc
        raise

    return {
        "contract": CONTRACT,
        "label": ALIGNMENT_LABEL,
        "clinical_approval": False,
        "mode": mode,
        "schema": schema,
        "scopes": [s for s, _, _ in loaded],
        "total_rows": sum(r["rows"] for r in per_scope),
        "total_would_write": sum(r["would_write"] for r in per_scope),
        "total_noop": sum(r["noop"] for r in per_scope),
        "total_written": sum(r["written"] for r in per_scope),
        "total_media_associations_valid_before": sum(
            r["media_associations_valid_before"] for r in per_scope
        ),
        "total_media_associations_preserved": sum(
            r["media_associations_preserved"] for r in per_scope
        ),
        "total_media_associations_written": sum(
            r["media_associations_written"] for r in per_scope
        ),
        "results": per_scope,
    }
