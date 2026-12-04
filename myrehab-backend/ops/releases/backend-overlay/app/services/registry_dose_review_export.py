"""Export canonical offerable registry rows with current Source3 dose review receipts.

This helper runs inside a single PostgreSQL REPEATABLE READ, READ ONLY snapshot so
exported row content and committed audit receipts come from the exact same database
snapshot. It delegates review-authority evaluation to `current_dose_reviews()` and
never invents clinical approval or modifies registry rows.

It also carries the one recording state the raw columns cannot show. A stored list that
still equals the pinned, unreviewed primary-source packet is `recorded_source_unreviewed`
(`registry_recording.safety_metadata`, `registry_source_enrichment.is_source_enrichment_value`).
The engine sees only this export, so without a statement here it reads that list as
`recorded`. Each such row gets a `source_enrichment` object naming the fields, bound by
digest to the row identity, the packet pin and the exact exported values. The decision is
the backend's own predicate; nothing here judges a value, and the object is a caution
only: it can lower `recorded` to `recorded_source_unreviewed`, never raise a state.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Mapping

import sqlalchemy as sa

from app.features.plan_generation.domain.registry_recording import (
    RECORDED_SOURCE_UNREVIEWED,
    SAFETY_METADATA_FIELDS,
    safety_metadata,
)
from app.services import registry_metadata_review as review
from app.services import registry_source_enrichment as enrichment
from app.services.registry_dose_review_binding import current_dose_reviews

EXPORT_CONTRACT = "registry-dose-review-export/1"
SOURCE_CONTRACT = review.SOURCE_CONTRACT
EXPORTED_DOSE_FIELDS: tuple[str, ...] = (
    "default_sets",
    "default_reps",
    "default_hold",
    "default_frequency",
    "dosage_ranges",
    "amount_requirement",
)
REQUIRED_RECEIPT_KEYS: frozenset[str] = frozenset({
    "contract",
    "audit_id",
    "review_id",
    "row_id",
    "registry_version",
    "source_contract",
    "dose_sha256",
})
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"

# Source-enrichment recording state (see the module text). The engine validates the same
# envelope in uzcure_v4/core.py; a golden vector in both test suites keeps the digests equal.
ENRICHMENT_EXPORT_KEY = "source_enrichment"
ENRICHMENT_EXPORT_CONTRACT = "registry-source-enrichment-export/1"
ENRICHMENT_SOURCE_CONTRACT = enrichment.CONTRACT
ENRICHMENT_STATE = RECORDED_SOURCE_UNREVIEWED
ENRICHMENT_FIELDS: tuple[str, ...] = tuple(sorted(enrichment.ALLOWED_FIELDS))
REQUIRED_ENRICHMENT_KEYS: frozenset[str] = frozenset({
    "contract",
    "source_contract",
    "packet_sha256",
    "state",
    "fields",
    "fields_sha256",
})
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def exported_dose_state(row: Mapping[str, Any]) -> dict[str, Any]:
    """Extract the six exported dose columns bound by `dose_sha256`."""
    return {field: row.get(field) for field in EXPORTED_DOSE_FIELDS}


def exported_dose_digest(row: Mapping[str, Any]) -> str:
    """Digest the export contract, exercise identity, and six exported dose columns."""
    if not isinstance(row, Mapping):
        raise ValueError("Exported registry row must be a mapping")
    exercise_id = row.get("exercise_id")
    if not isinstance(exercise_id, str) or not exercise_id or exercise_id != exercise_id.strip():
        raise ValueError("Exported registry row must carry a non-empty stripped exercise_id")
    payload = {
        "contract": EXPORT_CONTRACT,
        "exercise_id": exercise_id,
        "dose": exported_dose_state(row),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def build_dose_review_export(
    exported_row: Mapping[str, Any],
    receipt: Mapping[str, Any],
    *,
    registry_version: Any,
) -> dict[str, Any]:
    """Validate backend receipt metadata and build the exported `dose_review` object."""
    if not isinstance(receipt, Mapping):
        raise ValueError("Dose review receipt must be a mapping")
    audit_id = receipt.get("audit_id")
    row_id = receipt.get("row_id")
    review_id = receipt.get("review_id")
    source_contract = receipt.get("source_contract")
    if not _is_positive_int(audit_id):
        raise ValueError(f"Invalid dose review audit_id: {audit_id!r}")
    if not _is_positive_int(row_id):
        raise ValueError(f"Invalid dose review row_id: {row_id!r}")
    if not _is_positive_int(registry_version):
        raise ValueError(f"Invalid dose review registry_version: {registry_version!r}")
    if not isinstance(review_id, str) or not review_id.strip():
        raise ValueError(f"Invalid dose review review_id: {review_id!r}")
    if source_contract != SOURCE_CONTRACT:
        raise ValueError(f"Unsupported dose review source_contract: {source_contract!r}")
    return {
        "contract": EXPORT_CONTRACT,
        "audit_id": audit_id,
        "review_id": review_id,
        "row_id": row_id,
        "registry_version": registry_version,
        "source_contract": source_contract,
        "dose_sha256": exported_dose_digest(exported_row),
    }


def validate_exported_dose_review(row: Mapping[str, Any]) -> bool:
    """Validate an exported row's `dose_review` envelope and digest (fail closed)."""
    if not isinstance(row, Mapping):
        return False
    exercise_id = row.get("exercise_id")
    if not isinstance(exercise_id, str) or not exercise_id or exercise_id != exercise_id.strip():
        return False
    envelope = row.get("dose_review")
    if not isinstance(envelope, Mapping) or set(envelope) != REQUIRED_RECEIPT_KEYS:
        return False
    if (
        envelope.get("contract") != EXPORT_CONTRACT
        or envelope.get("source_contract") != SOURCE_CONTRACT
        or not _is_positive_int(envelope.get("audit_id"))
        or not _is_positive_int(envelope.get("row_id"))
        or not _is_positive_int(envelope.get("registry_version"))
        or not isinstance(envelope.get("review_id"), str)
        or not envelope["review_id"].strip()
        or not isinstance(envelope.get("dose_sha256"), str)
    ):
        return False
    try:
        return envelope["dose_sha256"] == exported_dose_digest(row)
    except (TypeError, ValueError):
        return False


def _valid_enrichment_fields(fields: Any) -> bool:
    return (
        isinstance(fields, (list, tuple))
        and bool(fields)
        and all(isinstance(field, str) for field in fields)
        and list(fields) == sorted(set(fields))
        and set(fields) <= set(ENRICHMENT_FIELDS)
    )


def unreviewed_enrichment_fields(row: Any) -> tuple[str, ...]:
    """The fields of a registry row (attribute access) the backend holds as unreviewed source enrichment.

    No rule of its own. A safety field is asked of `registry_recording.safety_metadata`,
    the state plan generation and the doctor review read; any other enrichable field of
    `is_source_enrichment_value`, the predicate those consumers share.
    """
    exercise_id = getattr(row, "exercise_id", None)
    safety = safety_metadata(row)
    fields = []
    for field in ENRICHMENT_FIELDS:
        if field in SAFETY_METADATA_FIELDS:
            unreviewed = safety[field][0] == RECORDED_SOURCE_UNREVIEWED
        else:
            unreviewed = enrichment.is_source_enrichment_value(exercise_id, field, getattr(row, field, None))
        if unreviewed:
            fields.append(field)
    return tuple(fields)


def exported_enrichment_digest(
    row: Mapping[str, Any], fields: Iterable[str], packet_sha256: str | None = None
) -> str:
    """Digest the contract, packet pin, state, exercise identity and the exact exported values of `fields`."""
    if not isinstance(row, Mapping):
        raise ValueError("Exported registry row must be a mapping")
    exercise_id = row.get("exercise_id")
    if not isinstance(exercise_id, str) or not exercise_id or exercise_id != exercise_id.strip():
        raise ValueError("Exported registry row must carry a non-empty stripped exercise_id")
    payload = {
        "contract": ENRICHMENT_EXPORT_CONTRACT,
        "source_contract": ENRICHMENT_SOURCE_CONTRACT,
        "packet_sha256": enrichment.ENRICHMENT_SHA256 if packet_sha256 is None else packet_sha256,
        "state": ENRICHMENT_STATE,
        "exercise_id": exercise_id,
        "values": {field: row.get(field) for field in fields},
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def build_source_enrichment_export(exported_row: Mapping[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    """Build the exported `source_enrichment` object for fields the backend holds as unreviewed.

    Refuses a field list the exported row does not bear out: each named field must be a
    stored list the backend still holds as unreviewed source enrichment for this identity.
    """
    names = list(fields) if isinstance(fields, (list, tuple)) else fields
    if not _valid_enrichment_fields(names):
        raise ValueError(f"Invalid source enrichment fields: {fields!r}")
    judged = unreviewed_enrichment_fields(_RowView(exported_row))
    if not set(names) <= set(judged) or any(not isinstance(exported_row.get(field), list) for field in names):
        raise ValueError(
            f"Row {exported_row.get('exercise_id')!r} does not hold {names!r} as unreviewed source enrichment"
        )
    return {
        "contract": ENRICHMENT_EXPORT_CONTRACT,
        "source_contract": ENRICHMENT_SOURCE_CONTRACT,
        "packet_sha256": enrichment.ENRICHMENT_SHA256,
        "state": ENRICHMENT_STATE,
        "fields": names,
        "fields_sha256": exported_enrichment_digest(exported_row, names),
    }


class _RowView:
    """Attribute access over an exported row mapping, for the recording contract's `getattr` reads."""

    def __init__(self, row: Mapping[str, Any]) -> None:
        self._row = row

    def __getattr__(self, name: str) -> Any:
        return self._row.get(name)


def validate_exported_source_enrichment(row: Mapping[str, Any]) -> bool:
    """Validate an exported row's `source_enrichment` envelope and digest (fail closed).

    False never means "reviewed": a row whose object does not validate has an unknown
    recording state, and the engine degrades it (uzcure_v4.core.registry_safety_metadata).
    """
    if not isinstance(row, Mapping):
        return False
    exercise_id = row.get("exercise_id")
    if not isinstance(exercise_id, str) or not exercise_id or exercise_id != exercise_id.strip():
        return False
    envelope = row.get(ENRICHMENT_EXPORT_KEY)
    if not isinstance(envelope, Mapping) or set(envelope) != REQUIRED_ENRICHMENT_KEYS:
        return False
    packet_sha256 = envelope.get("packet_sha256")
    if (
        envelope.get("contract") != ENRICHMENT_EXPORT_CONTRACT
        or envelope.get("source_contract") != ENRICHMENT_SOURCE_CONTRACT
        or envelope.get("state") != ENRICHMENT_STATE
        or not isinstance(packet_sha256, str)
        or not _SHA256.fullmatch(packet_sha256)
        or not isinstance(envelope.get("fields"), list)
        or not _valid_enrichment_fields(envelope["fields"])
        or not isinstance(envelope.get("fields_sha256"), str)
        # the object describes a stored list of values, never a null or an empty list
        or any(not isinstance(row.get(field), list) or not row[field] for field in envelope["fields"])
    ):
        return False
    try:
        return envelope["fields_sha256"] == exported_enrichment_digest(row, envelope["fields"], packet_sha256)
    except (TypeError, ValueError):
        return False


def export_canonical_rows(db: Any, export_sql: str) -> list[dict[str, Any]]:
    """Run `export_sql`, attach current Source3 receipts and source-enrichment states in one read-only snapshot.

    Rows without a current committed receipt receive no `dose_review` key, and rows holding
    no unreviewed source enrichment receive no `source_enrichment` key, so an export with
    neither remains byte-identical to `export_sql` alone.
    """
    bind = db.get_bind() if hasattr(db, "get_bind") else None
    dialect = getattr(getattr(bind, "dialect", None), "name", None)
    if dialect == "sqlite":
        raise RuntimeError("Canonical registry export requires a PostgreSQL REPEATABLE READ, READ ONLY snapshot")

    db.execute(sa.text(SNAPSHOT_SQL))
    exported_rows: list[dict[str, Any]] = []
    exported_by_id: dict[str, dict[str, Any]] = {}
    for raw_row in db.execute(sa.text(export_sql)):
        parsed = json.loads(raw_row[0])
        if not isinstance(parsed, dict):
            raise ValueError("Canonical export SQL returned a non-object row")
        eid = parsed.get("exercise_id")
        if not isinstance(eid, str) or not eid or eid != eid.strip():
            raise ValueError("Canonical export SQL returned a missing or malformed exercise_id")
        if eid in exported_by_id:
            raise ValueError(f"Canonical export SQL returned duplicate exercise_id {eid!r}")
        if "dose_review" in parsed:
            raise ValueError(f"Canonical export SQL row {eid!r} unexpectedly already carries dose_review")
        if ENRICHMENT_EXPORT_KEY in parsed:
            raise ValueError(f"Canonical export SQL row {eid!r} unexpectedly already carries {ENRICHMENT_EXPORT_KEY}")
        exported_rows.append(parsed)
        exported_by_id[eid] = parsed

    from app.models.exercise_library import ExerciseLibrary

    orm_rows = (
        db.query(ExerciseLibrary)
        .filter(*ExerciseLibrary.offerable())
        .order_by(ExerciseLibrary.exercise_id)
        .all()
    )
    orm_by_id = {row.exercise_id: row for row in orm_rows}
    if len(orm_rows) != len(orm_by_id) or set(orm_by_id) != set(exported_by_id):
        raise ValueError("Canonical export SQL population diverged from ExerciseLibrary.offerable() within snapshot")

    # The pinned packet is read before any row is judged: an export that cannot verify the
    # packet cannot say which lists are unreviewed, and publishes nothing (EnrichmentError).
    enrichment.enrichments_by_id()
    if not orm_rows:
        return exported_rows

    for eid, orm_row in orm_by_id.items():
        fields = unreviewed_enrichment_fields(orm_row)
        if not fields:
            continue
        exported_row = exported_by_id[eid]
        orm_values = {field: getattr(orm_row, field, None) for field in fields}
        if _canonical_json({field: exported_row.get(field) for field in fields}) != _canonical_json(orm_values):
            raise ValueError(f"Exported enrichment columns diverged from ORM snapshot for {eid!r}")
        exported_row[ENRICHMENT_EXPORT_KEY] = build_source_enrichment_export(exported_row, list(fields))

    receipts = current_dose_reviews(db, orm_rows)
    if not receipts:
        return exported_rows

    for eid, receipt in receipts.items():
        if eid not in exported_by_id or eid not in orm_by_id:
            raise ValueError(f"Receipt returned for non-exported exercise_id {eid!r}")
        exported_row = exported_by_id[eid]
        orm_row = orm_by_id[eid]
        orm_dose = {field: getattr(orm_row, field) for field in EXPORTED_DOSE_FIELDS}
        if _canonical_json(exported_dose_state(exported_row)) != _canonical_json(orm_dose):
            raise ValueError(f"Exported dose columns diverged from ORM snapshot for {eid!r}")
        exported_row["dose_review"] = build_dose_review_export(
            exported_row,
            receipt,
            registry_version=orm_row.version,
        )

    return exported_rows
