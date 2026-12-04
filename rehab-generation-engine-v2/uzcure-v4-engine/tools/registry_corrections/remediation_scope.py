"""Explicit content-bound remediation scope loader & migration boundary (V13).

Separates:
  1. Eligible pre-PR87 rows pinned by exact (exercise_id -> canonical_before_sha256)
     which undergo V13 clinical remediation.
  2. Explicit passthrough rows (e.g. PR87 ``uzcure_v1262_clinical_expansion`` /
     ``v1262_astra_fable_verified``) which are preserved byte-for-byte pending
     independent clinical audit of PR87.
  3. Any unknown row origin or unexpected before-hash drift -> fails closed
     with ``ScopeInputError`` before any artifact publication.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Literal, Mapping

EXPECTED_V1260_SCOPE_SHA256 = (
    "8587da1220bf6a48c36cdea18dc9ae8602b2912e5461701da36cbe7e1b179de9"
)


class ScopeInputError(RuntimeError):
    """Raised fail-closed when pinned remediation scope fails verification or row origin is unauthorized."""


@dataclass(frozen=True)
class PinnedScopeSource:
    path: Path
    sha256: str


@dataclass(frozen=True)
class VerifiedRemediationScope:
    scope_path: Path
    scope_sha256: str
    scope_version: str
    source_capture_sha256: str
    eligible_before_sha256_by_id: Mapping[str, str]
    passthrough_source_registries: frozenset[str]
    passthrough_updated_by: frozenset[str]


def load_verified_remediation_scope(
    scope_source: PinnedScopeSource,
) -> VerifiedRemediationScope:
    if not isinstance(scope_source, PinnedScopeSource):
        raise ScopeInputError("scope_source must be a PinnedScopeSource instance.")
    p = Path(scope_source.path)
    if not p.is_file():
        raise ScopeInputError(f"Missing remediation scope file: {p}")
    raw = p.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    expected_sha = scope_source.sha256.strip().lower()
    if actual_sha != expected_sha:
        raise ScopeInputError(
            f"Remediation scope SHA-256 mismatch for {p}: expected {expected_sha}, got {actual_sha}"
        )
    doc = json.loads(raw.decode("utf-8"))
    before_map = doc.get("eligible_before_sha256_by_id")
    if not isinstance(before_map, dict) or not before_map:
        raise ScopeInputError(f"Scope file {p} has empty or invalid eligible_before_sha256_by_id.")
    passthrough_sr = frozenset(str(x) for x in (doc.get("passthrough_source_registries") or ()))
    passthrough_ub = frozenset(str(x) for x in (doc.get("passthrough_updated_by") or ()))
    return VerifiedRemediationScope(
        scope_path=p,
        scope_sha256=actual_sha,
        scope_version=str(doc.get("scope_version") or "unknown"),
        source_capture_sha256=str(doc.get("source_capture_sha256") or ""),
        eligible_before_sha256_by_id=MappingProxyType(
            {str(k): str(v).strip().lower() for k, v in before_map.items()}
        ),
        passthrough_source_registries=passthrough_sr,
        passthrough_updated_by=passthrough_ub,
    )


def classify_row_scope(
    row: dict[str, Any],
    scope: VerifiedRemediationScope,
    canonical_sha256_fn: Callable[[dict[str, Any]], str],
    *,
    defer_before_hash_check_ids: frozenset[str] = frozenset(),
) -> Literal["remediate", "passthrough"]:
    """Classify row into 'remediate' (pinned v1260 scope) or 'passthrough' (PR87 v1262).

    Fails closed with ``ScopeInputError`` on unknown origin, identity collision,
    or unexpected before-row content drift.
    """
    eid = str(row.get("exercise_id") or "")
    sr = str(row.get("source_registry") or "")
    ub = str(row.get("updated_by") or "")
    if eid in scope.eligible_before_sha256_by_id:
        if sr in scope.passthrough_source_registries:
            raise ScopeInputError(
                f"Identity collision on {eid}: present in eligible scope AND passthrough source_registry={sr!r}."
            )
        if eid not in defer_before_hash_check_ids:
            actual_sha = canonical_sha256_fn(row)
            expected_sha = scope.eligible_before_sha256_by_id[eid]
            if actual_sha != expected_sha:
                raise ScopeInputError(
                    f"Pinned before-row hash drift on {eid}: expected {expected_sha}, got {actual_sha}"
                )
        return "remediate"

    if sr in scope.passthrough_source_registries and (
        not scope.passthrough_updated_by or ub in scope.passthrough_updated_by
    ):
        return "passthrough"

    raise ScopeInputError(
        f"Unauthorized row origin outside pinned scope and passthrough registries: "
        f"exercise_id={eid!r} source_registry={sr!r} updated_by={ub!r}"
    )
