"""Explicit, hash-pinned CSV lineage inputs. No ambient paths, cache, or writes.

Load before creating output directories or reconciling any row. A missing input
is a build error, never an empty lineage table. The same verified bytes are
hashed and parsed, so a later source-file change cannot alter this snapshot.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping

METADATA_COLUMNS = frozenset((
    "ExerciseID", "Aliases", "AllowedPhases", "ApplicableConditions",
    "Contraindications", "Precautions", "DefaultSets", "DefaultReps",
    "DefaultHold", "DefaultFrequency", "ProgressionCriteria", "EquipmentNeeded",
    "SupervisionLevel", "DosageRanges", "MetadataSource",
))
V5_COLUMNS = frozenset((
    "ExerciseID", "CanonicalName", "NameEN", "NameRU", "NameUZ", "NameUZCyrl",
    "IdentityStatus", "Specialty", "BodySystem", "BodyRegion", "Category",
    "Subcategory", "EvidenceLevel", "EvidenceSource", "SafetyLevel", "SourceFile",
))


class LineageInputError(ValueError):
    """Required lineage source is missing, unverified, or structurally invalid."""


@dataclass(frozen=True)
class PinnedSource:
    path: Path
    sha256: str


@dataclass(frozen=True)
class SourceReceipt:
    role: str
    sha256: str
    bytes: int
    rows: int


@dataclass(frozen=True)
class LineageTables:
    historical_by_id: Mapping[str, Mapping[str, str]]
    v5_ids: frozenset[str]
    v5_only_ids: frozenset[str]
    receipts: tuple[SourceReceipt, SourceReceipt]


def _read(source: PinnedSource, role: str, columns: frozenset[str]):
    if not isinstance(source, PinnedSource) or not isinstance(source.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", source.sha256):
        raise LineageInputError(f"{role}: expected lowercase SHA-256 is required")
    try:
        path = Path(source.path)
        if path.is_symlink() or not path.is_file():
            raise LineageInputError(f"{role}: regular source file is required")
        raw = path.read_bytes()
    except (OSError, TypeError, ValueError) as exc:
        if isinstance(exc, LineageInputError):
            raise
        raise LineageInputError(f"{role}: cannot read source file") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != source.sha256:
        raise LineageInputError(f"{role}: source SHA-256 mismatch")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        headers = reader.fieldnames
        if not headers or len(headers) != len(set(headers)) or set(headers) != columns:
            raise LineageInputError(f"{role}: unexpected CSV schema")
        result = {}
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise LineageInputError(f"{role}: malformed CSV record at line {reader.line_num}")
            eid = row["ExerciseID"]
            if not eid or eid != eid.strip():
                raise LineageInputError(f"{role}: missing or whitespace-padded exercise identity")
            if eid in result:
                raise LineageInputError(f"{role}: duplicate exercise identity")
            result[eid] = MappingProxyType(dict(row))
    except (UnicodeError, csv.Error) as exc:
        raise LineageInputError(f"{role}: invalid CSV encoding or syntax") from exc
    if not result:
        raise LineageInputError(f"{role}: empty lineage population")
    return MappingProxyType(result), SourceReceipt(role, digest, len(raw), len(result))


def load_lineage_tables(*, clinical_metadata: PinnedSource, registry_v5: PinnedSource) -> LineageTables:
    """Validate both sources completely, then return an immutable snapshot.

    Exact release counts belong in the caller's release-expectations document,
    not this reusable loader. These schemas deliberately distinguish the V5
    identity-only source from the historical source containing recorded doses.
    """
    historical, h_receipt = _read(clinical_metadata, "clinical_metadata", METADATA_COLUMNS)
    v5, v_receipt = _read(registry_v5, "registry_v5", V5_COLUMNS)
    ids = frozenset(v5)
    return LineageTables(historical, ids, ids - frozenset(historical), (h_receipt, v_receipt))
