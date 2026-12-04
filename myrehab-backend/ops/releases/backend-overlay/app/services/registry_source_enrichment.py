"""Hash-pinned, primary-source metadata enrichments for existing registry identities.

This module makes no database writes and records no clinical approval. Stored values
matching this packet remain unreviewed source subsets:
  * plan generation marks them `recorded_source_unreviewed` rather than reviewed;
  * doctor review retains an explicit completeness/unreviewed warning per exercise;
  * clinician review (`registry_review_actions`, `registry_metadata_review`) may
    replace them cleanly, and a withdrawal restores the prior enrichment value.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

CONTRACT = "registry-source-enrichment/1"
ENRICHMENT_JSON = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "registry-import"
    / "registry_source_enrichment_v1.json"
)
# Updated only with a jointly verified primary-source manifest; an unpinned file fails closed.
ENRICHMENT_SHA256 = "5325452dff49cb9e8edec3efd1e42c16b89c750778e6f0b737fe94aa61b61e64"
ALLOWED_FIELDS = frozenset({"applicable_conditions", "contraindications", "precautions"})
SOURCE_ANCHORS = ("canonical_name", "instructions")


class EnrichmentError(ValueError):
    """The pinned source-enrichment packet no longer satisfies its recorded contract."""


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _canonical_string_list(stored: Any) -> str | None:
    """Canonical JSON string for a non-empty list/tuple of non-empty strings, or None on mismatch/malformed input."""
    if isinstance(stored, str):
        try:
            stored = json.loads(stored)
        except (TypeError, ValueError):
            return None
    if not isinstance(stored, (list, tuple)) or not stored:
        return None
    items: list[str] = []
    for item in stored:
        if not isinstance(item, str) or not item.strip():
            return None
        items.append(item)
    try:
        return _canonical(items)
    except (TypeError, ValueError):
        return None


def _validate_packet(packet: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    if not isinstance(packet, Mapping) or packet.get("contract") != CONTRACT:
        raise EnrichmentError("REGISTRY_ENRICHMENT_CONTRACT")
    if packet.get("packet_version") != 1:
        raise EnrichmentError("REGISTRY_ENRICHMENT_PACKET_VERSION")
    if packet.get("clinical_approval") is not False:
        raise EnrichmentError("REGISTRY_ENRICHMENT_CLINICAL_APPROVAL_MUST_BE_FALSE")
    entries = packet.get("enrichments")
    if not isinstance(entries, list) or not entries:
        raise EnrichmentError("REGISTRY_ENRICHMENT_ROWS")
    indexed: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise EnrichmentError("REGISTRY_ENRICHMENT_ROW")
        eid = entry.get("exercise_id")
        if not isinstance(eid, str) or not eid or eid in indexed:
            raise EnrichmentError("REGISTRY_ENRICHMENT_IDENTITY")
        before, after, source = entry.get("before"), entry.get("after"), entry.get("source")
        if not isinstance(before, Mapping) or not isinstance(after, Mapping) or not after or set(before) != set(after):
            raise EnrichmentError(f"REGISTRY_ENRICHMENT_FIELDS: {eid}")
        if set(after) - ALLOWED_FIELDS:
            raise EnrichmentError(f"REGISTRY_ENRICHMENT_FORBIDDEN_FIELD: {eid}")
        if not isinstance(source, Mapping) or source.get("exercise_id") != eid:
            raise EnrichmentError(f"REGISTRY_ENRICHMENT_SOURCE: {eid}")
        if not isinstance(source.get("canonical_name"), str) or not source["canonical_name"].strip():
            raise EnrichmentError(f"REGISTRY_ENRICHMENT_SOURCE: {eid}:canonical_name")
        if not isinstance(source.get("instructions"), Mapping) or not source["instructions"]:
            raise EnrichmentError(f"REGISTRY_ENRICHMENT_SOURCE: {eid}:instructions")
        for field, old in before.items():
            if old is not None:
                raise EnrichmentError(f"REGISTRY_ENRICHMENT_BEFORE_MUST_BE_NULL: {eid}:{field}")
        for field, value in after.items():
            if _canonical_string_list(value) is None:
                raise EnrichmentError(f"REGISTRY_ENRICHMENT_VALUE: {eid}:{field}")
        indexed[eid] = entry
    return indexed


def load_enrichment_packet(path: Path | None = None, expected_sha256: str | None = None) -> dict[str, Any]:
    raw = (ENRICHMENT_JSON if path is None else path).read_bytes()
    expected = ENRICHMENT_SHA256 if expected_sha256 is None else expected_sha256
    if hashlib.sha256(raw).hexdigest() != expected:
        raise EnrichmentError("registry_source_enrichment_v1.json hash mismatch")
    packet = json.loads(raw)
    _validate_packet(packet)
    return packet


@lru_cache(maxsize=1)
def enrichments_by_id() -> dict[str, Mapping[str, Any]]:
    """exercise_id -> validated enrichment entry from the pinned runtime packet."""
    return _validate_packet(load_enrichment_packet())


@lru_cache(maxsize=1)
def _canonical_enrichment_values() -> dict[tuple[str, str], str]:
    """(exercise_id, field) -> canonical JSON of the pinned unreviewed enrichment after-value."""
    out: dict[tuple[str, str], str] = {}
    for eid, entry in enrichments_by_id().items():
        for field, value in entry["after"].items():
            encoded = _canonical_string_list(value)
            if encoded is not None:
                out[(eid, field)] = encoded
    return out


def is_source_enrichment_value(exercise_id: Any, field: str, stored: Any) -> bool:
    """Whether `stored` still equals the pinned unreviewed source-enrichment value for `(exercise_id, field)`.

    Row- and field-specific predicate shared by recording state, doctor warnings, and
    clinician review writability. Malformed or non-matching inputs return False deterministically.
    """
    if not isinstance(exercise_id, str) or field not in ALLOWED_FIELDS:
        return False
    expected = _canonical_enrichment_values().get((exercise_id, field))
    if expected is None:
        return False
    encoded = _canonical_string_list(stored)
    return encoded is not None and encoded == expected
