"""Apply explicitly content-bound registry reviews with transactional write provenance.

Review decisions are attestations, not verification of reviewer credentials. Existing
unbound decisions are refused. An accepted undosed draft is refused until its typed
applicability can be represented throughout the registry's actual dose consumers.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.domain.amount_requirement import normalize_requirement, validate_registry_amount_requirement
from app.services.registry_source_enrichment import is_source_enrichment_value

from sqlalchemy.dialects.postgresql import JSONB

import sqlalchemy as sa

DATA = Path(__file__).resolve().parents[2] / "data" / "registry-import"
PENDING_CSV = DATA / "exercise_registry_clinical_metadata_pending.csv"
REVIEW_CSV = DATA / "exercise_registry_clinical_metadata_review.csv"
PENDING_SHA256 = "ff88114aa420de31906b038a7c8913f9a2dc3b64b398d61a13abfccbd02115ff"

ACCEPT, REJECT, WITHDRAW = "accept", "reject", "withdraw"
REQUIRED_HEADER = ("ExerciseID", "Decision", "DecidedBy", "DecisionDate")
PENDING_STATE = "pending_physician_review"

# CSV column -> (exercise_library column, cell kind)
COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("AmountRequirement", "amount_requirement", "requirement"),
    ("Aliases", "aliases", "json"),
    ("AllowedPhases", "allowed_phases", "json"),
    ("ApplicableConditions", "applicable_conditions", "json"),
    ("Contraindications", "contraindications", "json"),
    ("Precautions", "precautions", "json"),
    ("DefaultSets", "default_sets", "text"),
    ("DefaultReps", "default_reps", "text"),
    ("DefaultHold", "default_hold", "text"),
    ("DefaultFrequency", "default_frequency", "text"),
    ("EquipmentNeeded", "equipment_needed", "json"),
    ("DosageRanges", "dosage_ranges", "json"),
)


class ReviewError(ValueError):
    """A review decision that cannot be applied as recorded."""


@lru_cache(maxsize=1)
def pending_rows() -> dict[str, dict[str, str]]:
    """exercise_id -> the raw pending CSV row (hash-checked)."""
    return _read_pending(PENDING_CSV, PENDING_SHA256)


def _read_pending(path: Path, expected_sha256: str) -> dict[str, dict[str, str]]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("exercise_registry_clinical_metadata_pending.csv hash mismatch")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))
    out = {row["ExerciseID"]: row for row in rows}
    if len(out) != len(rows):
        raise ValueError("pending metadata repeats an exercise id")
    if any(row["ReviewState"] != PENDING_STATE for row in rows):
        raise ValueError("pending metadata may only hold rows awaiting review")
    return out


def values_of(row: dict[str, str]) -> dict[str, Any]:
    """{exercise_library column: value} for the fields the draft states."""
    values: dict[str, Any] = {}
    for column, field, kind in COLUMNS:
        cell = (row.get(column) or "").strip()
        if cell:
            values[field] = json.loads(cell) if kind == "json" else normalize_requirement(cell) if kind == "requirement" else cell
    return values


def is_complete(values: dict[str, Any]) -> bool:
    """The completeness an accepted row must meet: a recorded condition and recorded safety text."""
    return bool(values.get("applicable_conditions")) and bool(
        values.get("contraindications") or values.get("precautions")
    )


CONTRACT = "registry-metadata-review/1"
SOURCE_CONTRACT = "registry-metadata-source/3"
MAINTAINED_SOURCE_FIELDS = (
    "id", "exercise_id", "canonical_name", "display_name", "instructions", "specialty",
    "body_system", "body_region", "category", "subcategory", "source_registry",
    "evidence_source", "evidence_level", "safety_level", "is_active", "approval_status",
)
SOURCE_FIELDS = (*MAINTAINED_SOURCE_FIELDS, *(field for _, field, _ in COLUMNS))


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def draft_digest(row: dict[str, str]) -> str:
    """Digest the complete reviewed row, including semantic and provenance fields."""
    return hashlib.sha256(_canonical({"contract": CONTRACT, "draft": row}).encode()).hexdigest()


def source_digest(stored: Any) -> str:
    """Bind the exact maintained source and all material fill-target preconditions."""
    value = {key: stored[key] for key in SOURCE_FIELDS}
    return hashlib.sha256(_canonical({"contract": SOURCE_CONTRACT, "source": value}).encode()).hexdigest()


def _prepared_source(draft: dict[str, str]) -> dict[str, Any]:
    if draft.get("SourceContract") != SOURCE_CONTRACT:
        raise ReviewError("REVIEW_SOURCE_REFRESH_REQUIRED: first acceptance requires a source/3 review packet")
    try:
        context = json.loads(draft["SourceContext"])
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ReviewError("REVIEW_SOURCE_CONTEXT: the reviewed material context is missing or invalid") from error
    if not isinstance(context, dict) or set(context) != set(SOURCE_FIELDS):
        raise ReviewError("REVIEW_SOURCE_CONTEXT: material context fields do not match the declared contract")
    if context["exercise_id"] != draft["ExerciseID"] or source_digest(context) != draft["SourceSHA256"]:
        raise ReviewError("REVIEW_SOURCE_CONTEXT: context and reviewed source digest differ")
    return context


def decisions(path: Path = REVIEW_CSV, *, drafts: dict[str, dict[str, str]] | None = None) -> dict[str, dict[str, str]]:
    """Read explicit decisions; never manufacture a digest for legacy approval rows."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = [name.strip() for name in (reader.fieldnames or [])]
        missing = [name for name in REQUIRED_HEADER if name not in header]
        if missing:
            raise ReviewError(f"review file header lacks {missing}")
        rows = [{(key or "").strip(): value for key, value in row.items()} for row in reader
                if any(value.strip() for value in row.values() if isinstance(value, str))]
    pending = pending_rows() if drafts is None else drafts
    out: dict[str, dict[str, str]] = {}
    seen: dict[str, str] = {}
    for row in rows:
        if any(not isinstance(value, str) for value in row.values()):
            raise ReviewError("review CSV has missing or extra cells")
        eid = row.get("ExerciseID", "").strip()
        decision = row.get("Decision", "").strip().lower()
        if not decision and eid in pending and all(not row.get(key, "").strip()
                for key in ("ReviewID", "DecidedBy", "DecisionDate", "AcceptanceReviewID")):
            # An exported worksheet is a review opportunity, never an implied acceptance.
            continue
        if eid not in pending or decision not in (ACCEPT, REJECT, WITHDRAW):
            raise ReviewError(f"{eid}: unknown pending row or decision")
        if not row.get("DecidedBy", "").strip():
            raise ReviewError(f"{eid}: reviewer is required")
        try:
            dt.date.fromisoformat(row.get("DecisionDate", "").strip())
        except ValueError as error:
            raise ReviewError(f"{eid}: decision date is not an ISO date") from error
        review_id = row.get("ReviewID", "").strip()
        if not review_id:
            raise ReviewError(f"{eid}: UNBOUND_REVIEW: explicit ReviewID is required")
        encoded = _canonical(row)
        if review_id in seen and seen[review_id] != encoded:
            raise ReviewError(f"{eid}: conflicting reused ReviewID")
        seen[review_id] = encoded
        previous = out.get(eid)
        if decision == REJECT and previous is not None and previous["Decision"] == ACCEPT:
            raise ReviewError(f"{eid}: reject cannot retract an acceptance; record withdraw")
        if decision == WITHDRAW and not row.get("AcceptanceReviewID", "").strip():
            raise ReviewError(f"{eid}: withdrawal must identify a committed AcceptanceReviewID")
        if decision in (ACCEPT, REJECT):
            if row.get("DraftSHA256") != draft_digest(pending[eid]):
                raise ReviewError(f"{eid}: UNBOUND_REVIEW: reviewed draft digest differs or is missing")
        if decision == ACCEPT:
            source = pending[eid].get("SourceSHA256", "")
            if len(source) != 64 or any(c not in "0123456789abcdef" for c in source):
                raise ReviewError(f"{eid}: UNBOUND_SOURCE: reviewed source digest is required")
            if not is_complete(values_of(pending[eid])):
                raise ReviewError(f"{eid}: accepted metadata is not clinically complete")
            _validate_amount(values_of(pending[eid]))
            if pending[eid].get("DoseType", "").strip().lower() == "not_dosed" and not pending[eid].get("AmountRequirement", "").strip():
                raise ReviewError(f"{eid}: REGISTRY_UNDOSED_REPRESENTATION_UNSUPPORTED")
        out[eid] = {**row, "Decision": decision, "ReviewID": review_id}
    return out


def _validate_amount(values: Any) -> None:
    try:
        validate_registry_amount_requirement(values)
    except ValueError as error:
        raise ReviewError(f"REGISTRY_AMOUNT_CONTRADICTION: {error}") from error


def _table() -> sa.TableClause:
    kinds = {"id": sa.Integer(), "version": sa.Integer(), "is_active": sa.Boolean(),
             "display_name": sa.JSON(none_as_null=True), "instructions": sa.JSON(none_as_null=True)}
    columns = {name: kinds.get(name, sa.Text()) for name in (*SOURCE_FIELDS, "version")}
    columns.update({field: sa.JSON(none_as_null=True) if kind == "json" else sa.Text()
                    for _, field, kind in COLUMNS})
    return sa.table("exercise_library", *(sa.column(name, kind) for name, kind in columns.items()))


def _same(stored: Any, recorded: Any) -> bool:
    """Typed JSON equivalence; booleans never become numerical preconditions."""
    return _canonical(stored) == _canonical(recorded)


def _equals(column: Any, value: Any) -> Any:
    if value is None:
        return column.is_(None)
    if isinstance(column.type, sa.JSON):
        return sa.cast(column, JSONB) == sa.bindparam(None, value, type_=JSONB)
    return column == value


def _source_predicates(table: Any, stored: Any) -> list[Any]:
    return [_equals(table.c[key], stored[key]) for key in SOURCE_FIELDS]


def _audit_table() -> Any:
    return sa.table("audit_logs", sa.column("id", sa.Integer()), sa.column("event_type", sa.Text()),
                    sa.column("resource_type", sa.Text()), sa.column("resource_id", sa.Text()),
                    sa.column("action", sa.Text()), sa.column("detail", sa.Text()),
                    sa.column("success", sa.Text()), sa.column("timestamp", sa.DateTime()))


def prepare_review_packet(connection: Any, output_dir: Path, *, exercise_ids: list[str] | None = None,
                          amount_requirements: dict[str, str] | None = None) -> dict[str, Any]:
    """Export source-bound drafts BEFORE review; write no DB rows and no approval decisions."""
    original = pending_rows()
    selected = sorted(original) if exercise_ids is None else sorted(set(exercise_ids))
    if not selected or set(selected) - original.keys():
        raise ReviewError("review packet requires existing pending exercise identities")
    declarations = dict(amount_requirements) if amount_requirements is not None else {}
    if set(declarations) - set(selected):
        raise ReviewError("amount declaration must name a selected pending exercise")
    for eid, value in declarations.items():
        if normalize_requirement(value) is None:
            raise ReviewError(f"{eid}: explicit amount declaration cannot be blank")
    table = _table()
    stored = {row["exercise_id"]: row for row in connection.execute(
        sa.select(*table.c).where(table.c.exercise_id.in_(selected))).mappings()}
    missing = sorted(set(selected) - stored.keys())
    if missing:
        raise ReviewError(f"review packet source rows missing: {missing}")
    drafts = [{**original[eid], "AmountRequirement": declarations.get(eid, ""), "SourceContract": SOURCE_CONTRACT,
               "SourceContext": _canonical({key: stored[eid][key] for key in SOURCE_FIELDS}),
               "SourceSHA256": source_digest(stored[eid])} for eid in selected]
    pending_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(pending_buffer, fieldnames=list(drafts[0]), lineterminator="\n")
    writer.writeheader(); writer.writerows(drafts)
    review_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(review_buffer, fieldnames=["ExerciseID", "Decision", "DecidedBy", "DecisionDate",
        "Note", "ReviewID", "DraftSHA256", "AcceptanceReviewID"], lineterminator="\n")
    writer.writeheader()
    writer.writerows({"ExerciseID": row["ExerciseID"], "DraftSHA256": draft_digest(row)} for row in drafts)
    files = {"pending.csv": pending_buffer.getvalue().encode("utf-8"),
             "review.csv": review_buffer.getvalue().encode("utf-8")}
    manifest = {"contract": CONTRACT, "source_contract": SOURCE_CONTRACT,
                "original_pending_sha256": PENDING_SHA256, "rows": len(drafts),
                "exercise_ids": selected, "added_columns": ["AmountRequirement", "SourceContract", "SourceContext", "SourceSHA256"],
                "decision_count": 0, "files": {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}}
    output_dir.mkdir(parents=True, exist_ok=False)
    for name, raw in files.items():
        (output_dir / name).write_bytes(raw)
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _receipts(connection: Any, eid: str) -> list[dict[str, Any]]:
    audit = _audit_table()
    rows = connection.execute(sa.select(audit.c.id, audit.c.detail).where(
        audit.c.resource_type == "exercise_library", audit.c.resource_id == eid,
        audit.c.event_type.in_(["registry.metadata.accept", "registry.metadata.withdraw"]))).all()
    result = []
    for audit_id, detail in rows:
        parsed = json.loads(detail)
        if parsed.get("contract") != CONTRACT:
            raise ReviewError(f"{eid}: unknown receipt contract")
        result.append({**parsed, "audit_id": audit_id})
    return result


_PLACEHOLDER_SHAPES_CACHE: tuple[dict[str, Any] | None, frozenset[str]] = (None, frozenset())


def _canonical_json_dict(stored: Any) -> str | None:
    """Canonical JSON string for a JSON object (or JSON-encoded object), or None on malformed/non-JSON input."""
    if isinstance(stored, str):
        try:
            stored = json.loads(stored)
        except (TypeError, ValueError):
            return None
    if not isinstance(stored, dict) or not all(isinstance(key, str) for key in stored):
        return None
    try:
        return _canonical(stored)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def _recorded_placeholders() -> dict[str, Any]:
    """exercise_id -> the bulk placeholder range the draft records it replaces."""
    return {eid: json.loads(row["ReplacesDosageRanges"]) for eid, row in pending_rows().items()
            if (row.get("ReplacesDosageRanges") or "").strip()}


def _recorded_placeholder_shapes() -> frozenset[str]:
    """Canonical JSON forms of all bulk placeholder ranges in the pinned pending record."""
    global _PLACEHOLDER_SHAPES_CACHE
    recorded = _recorded_placeholders()
    cached_recorded, cached_shapes = _PLACEHOLDER_SHAPES_CACHE
    if cached_recorded is recorded:
        return cached_shapes
    shapes = frozenset(_canonical(value) for value in recorded.values())
    _PLACEHOLDER_SHAPES_CACHE = (recorded, shapes)
    return shapes


def has_pending_dose_review(exercise_id: Any) -> bool:
    """Whether `exercise_id` has a recorded pending placeholder dose review.

    A changed range value alone cannot discharge a recorded pending review; the
    generation consumer still requires a valid current Source3 review receipt.
    """
    return isinstance(exercise_id, str) and exercise_id in _recorded_placeholders()


def is_known_bulk_placeholder_range(stored: Any) -> bool:
    """Whether `stored` matches any recorded bulk placeholder shape, independent of row ID.

    Read-only generation classification, not write authority. A row carrying a known
    bulk shape is treated as unreviewed during plan generation unless it holds a valid
    current Source3 review receipt; write/replacement eligibility stays row-specific via
    `is_unreviewed_placeholder_range`. Malformed, non-JSON, Decimal, or NaN/Inf inputs
    return False deterministically.
    """
    encoded = _canonical_json_dict(stored)
    return encoded is not None and encoded in _recorded_placeholder_shapes()


def is_unreviewed_placeholder_range(exercise_id: str, stored: Any) -> bool:
    """Whether `stored` is still the exact recorded bulk placeholder for `exercise_id`.

    Row-specific write/replacement authority shared by `registry_review_actions.writable_fields`
    and `_apply`'s `ReplacesDosageRanges` check. Returns True only when `exercise_id` is in
    the pinned pending record and `stored` exactly matches that row's recorded placeholder;
    malformed, non-JSON, Decimal, or NaN/Inf inputs return False without broadening write
    authority. For ID-independent generation classification, use `is_known_bulk_placeholder_range`.
    """
    if not isinstance(exercise_id, str):
        return False
    recorded = _recorded_placeholders().get(exercise_id)
    if recorded is None:
        return False
    encoded = _canonical_json_dict(stored)
    return encoded is not None and encoded == _canonical(recorded)


def _append(connection: Any, eid: str, detail: dict[str, Any]) -> int:
    audit = _audit_table()
    return connection.execute(audit.insert().values(
        event_type="registry.metadata." + detail["decision"], resource_type="exercise_library",
        resource_id=eid, action=detail["decision"], detail=_canonical(detail), success="true",
        timestamp=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None),
    ).returning(audit.c.id)).scalar_one()


def _conditional_update(connection: Any, table: Any, predicates: list[Any], values: dict[str, Any]) -> Any:
    # The prior revision is data, not new_revision minus one (legacy NULL is meaningful).
    # Lock and read it inside the same command that tests eligibility and mutates.
    prior = sa.select(table.c.id, table.c.version).where(*predicates).with_for_update().cte("registry_review_before")
    updated = connection.execute(table.update().where(table.c.id == prior.c.id).values(**values)
                                 .returning(table.c.version, prior.c.version)).one_or_none()
    if updated is not None and updated[0] != (1 if updated[1] is None else updated[1] + 1):
        raise ReviewError("REGISTRY_REVIEW_REVISION: mutation did not advance the actual registry revision")
    return updated


def _require_revision_contract(connection: Any) -> None:
    # Hold this lock through mutation+receipt commit. A concurrent downgrade's
    # ACCESS EXCLUSIVE lock either precedes admission or waits for our receipt.
    connection.execute(sa.text("LOCK TABLE exercise_library IN ROW EXCLUSIVE MODE"))
    installed = connection.execute(sa.text("""
        SELECT EXISTS (
          SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
          JOIN pg_namespace n ON n.oid=p.pronamespace
          WHERE t.tgrelid='exercise_library'::regclass
            AND t.tgname='zz_registry_review_revision' AND t.tgtype=19
            AND t.tgenabled IN ('O','A') AND NOT t.tgisinternal
            AND p.proname='registry_review_revision' AND n.nspname=current_schema()
        )
    """)).scalar_one()
    if not installed:
        raise ReviewError("REGISTRY_REVIEW_REVISION: required registry revision trigger is unavailable")


def _apply(connection: Any, *, apply: bool, review_path: Path, pending: dict[str, dict[str, str]]) -> dict[str, Any]:
    table = _table()
    decided = decisions(review_path, drafts=pending)
    if apply and any(row["Decision"] in (ACCEPT, WITHDRAW) for row in decided.values()):
        # Acquire shared projection writer lock BEFORE table/row locks so full
        # reconciliation (which takes the exclusive lock first) can never race
        # accept/withdraw or deadlock.
        from app.services.registry_dose_receipt_projection import acquire_projection_writer_lock
        acquire_projection_writer_lock(connection)
        _require_revision_contract(connection)
    result = {"pending": len(pending), "accepted": 0, "rejected": 0, "withdrawn": 0,
              "rows_written": 0, "fields_written": 0, "placeholder_ranges_replaced": 0,
              "fields_reverted": 0, "missing_row": 0, "preserved_existing": 0,
              "already_applied": 0, "conflict": 0, "review_rejected": 0, "receipts": [],
              "retained_acceptances": [], "rejected_bindings": []}
    would_write = {}
    for eid, decision in sorted(decided.items()):
        action = decision["Decision"]
        result[{ACCEPT: "accepted", REJECT: "rejected", WITHDRAW: "withdrawn"}[action]] += 1
        if apply:
            # Serialize this importer's decision/receipt replay; clinician writes retain their ordinary locks.
            connection.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
                               {"identity": "registry.metadata:" + eid})
        receipts = _receipts(connection, eid)
        if action == REJECT:
            withdrawn_ids = {item.get("acceptance_audit_id") for item in receipts if item["decision"] == WITHDRAW}
            active = [item for item in receipts if item["decision"] == ACCEPT and item["audit_id"] not in withdrawn_ids]
            current = connection.execute(sa.select(table.c.id, table.c.version).where(table.c.exercise_id == eid)).one_or_none()
            if any(item["draft_sha256"] == decision["DraftSHA256"] and current is not None
                   and item["row_id"] == current[0] and item["version_after"] == current[1] for item in active):
                raise ReviewError(f"{eid}: reject cannot retract a committed acceptance; record withdraw")
            result["review_rejected"] += 1
            result["rejected_bindings"].append({"exercise_id": eid, "review_id": decision["ReviewID"],
                                                 "draft_sha256": decision["DraftSHA256"]})
            result["retained_acceptances"].extend({"exercise_id": eid, "audit_id": item["audit_id"],
                "review_id": item["review_id"], "draft_sha256": item["draft_sha256"],
                "row_id": item["row_id"], "version_after": item["version_after"]} for item in active)
            continue
        stored = connection.execute(sa.select(*table.c).where(table.c.exercise_id == eid)).mappings().one_or_none()
        if stored is None:
            result["missing_row"] += 1
            continue
        existing = [item for item in receipts if item["review_id"] == decision["ReviewID"]]
        if existing:
            if len(existing) != 1 or existing[0]["review"] != decision:
                raise ReviewError(f"{eid}: reused or conflicting committed ReviewID")
            if existing[0]["row_id"] != stored["id"]:
                result["conflict"] += 1
                continue
            result["already_applied"] += 1
            continue
        detail = {"contract": CONTRACT, "decision": action, "review_id": decision["ReviewID"],
                  "review": decision, "row_id": stored["id"], "changes": {},
                  "version_before": stored["version"], "version_after": stored["version"]}
        if action == WITHDRAW:
            acceptances = [item for item in receipts if item["decision"] == ACCEPT
                           and item["review_id"] == decision["AcceptanceReviewID"]]
            if len(acceptances) != 1:
                raise ReviewError(f"{eid}: withdrawal has no unique committed acceptance receipt")
            accepted = acceptances[0]
            if any(item.get("acceptance_audit_id") == accepted["audit_id"] for item in receipts):
                result["already_applied"] += 1
                continue
            detail["acceptance_audit_id"] = accepted["audit_id"]
            if stored["id"] != accepted["row_id"] or stored["version"] != accepted["version_after"]:
                result["conflict"] += 1
                continue
            changes = accepted["changes"]
            if changes:
                predicates = [table.c.id == accepted["row_id"],
                              _equals(table.c.version, accepted["version_after"])]
                predicates.extend(_equals(table.c[field], change["after"]) for field, change in changes.items())
                values = {field: change["before"] for field, change in changes.items()}
                if apply:
                    updated = _conditional_update(connection, table, predicates, values)
                    if updated is None:
                        result["conflict"] += 1
                        continue
                    detail["version_after"] = updated[0]
                    detail["version_before"] = updated[1]
                detail["changes"] = {field: {"before": change["after"], "after": change["before"]}
                                     for field, change in changes.items()}
            detail["draft_sha256"] = accepted["draft_sha256"]
            detail["source_sha256"] = accepted["source_sha256"]
            detail["source_contract"] = accepted["source_contract"] if "source_contract" in accepted else "registry-metadata-source/1"
            if "source_context" in accepted:
                detail["source_context"] = accepted["source_context"]
        else:
            draft = pending[eid]
            prepared = _prepared_source(draft)
            if source_digest(stored) != draft["SourceSHA256"]:
                result["conflict"] += 1
                continue
            detail["draft_sha256"] = decision["DraftSHA256"]
            detail["source_sha256"] = draft["SourceSHA256"]
            detail["source_contract"] = SOURCE_CONTRACT
            detail["source_context"] = prepared
            values = values_of(draft)
            replaces = json.loads(draft["ReplacesDosageRanges"]) if draft.get("ReplacesDosageRanges") else None
            changes = {}
            placeholder_replaced = False
            for field, value in values.items():
                before = prepared[field]
                placeholder_replacement = field == "dosage_ranges" and replaces is not None and _same(before, replaces)
                enrichment_replacement = is_source_enrichment_value(eid, field, before)
                if field == "amount_requirement" and before is not None and not _same(before, value):
                    raise ReviewError(f"{eid}: AMOUNT_DECLARATION_CONFLICT: reviewed declaration differs from stored authority")
                if before is not None and not (placeholder_replacement or enrichment_replacement):
                    result["preserved_existing"] += 1
                    continue
                if _same(before, value):
                    result["preserved_existing"] += 1
                    continue
                changes[field] = {"before": before, "after": value}
                placeholder_replaced = placeholder_replaced or placeholder_replacement
            effective = {**prepared, **{field: change["after"] for field, change in changes.items()}}
            _validate_amount(effective)
            if apply:
                if changes:
                    updated = _conditional_update(connection, table, _source_predicates(table, prepared),
                        {field: change["after"] for field, change in changes.items()})
                    if updated is None:
                        result["conflict"] += 1
                        continue
                    detail["version_before"], detail["version_after"] = updated[1], updated[0]
                else:
                    locked = connection.execute(sa.select(table.c.version).where(
                        *_source_predicates(table, prepared)).with_for_update()).one_or_none()
                    if locked is None:
                        result["conflict"] += 1
                        continue
                    detail["version_before"] = detail["version_after"] = locked[0]
                result["placeholder_ranges_replaced"] += int(placeholder_replaced)
            detail["changes"] = changes
        count = len(detail["changes"])
        if apply:
            result["receipts"].append(_append(connection, eid, detail))
            # Maintain backend-owned dose receipt projection in the SAME transaction,
            # derived solely from `current_dose_reviews()` after the authority audit insert.
            from app.services.registry_dose_receipt_projection import sync_dose_receipt_projection_for_ids
            sync_dose_receipt_projection_for_ids(connection, [eid])
            result["rows_written"] += int(count > 0)
            result["fields_written"] += count
            if action == WITHDRAW:
                result["fields_reverted"] += count
        else:
            would_write[eid] = sorted(detail["changes"])
    if not apply:
        result["would_write"] = would_write
    return result


def apply_accepted(connection: Any, *, apply: bool = True, review_path: Path = REVIEW_CSV,
                   pending_path: Path | None = None, pending_sha256: str | None = None) -> dict[str, Any]:
    """Atomic eligible mutations and audit receipts; failures restore the enclosing transaction."""
    if (pending_path is None) != (pending_sha256 is None):
        raise ReviewError("explicit pending packet requires both path and SHA256")
    pending = pending_rows() if pending_path is None else _read_pending(pending_path, pending_sha256)
    if not apply:
        return _apply(connection, apply=False, review_path=review_path, pending=pending)
    connection.execute(sa.text("SAVEPOINT registry_metadata_review"))
    try:
        result = _apply(connection, apply=True, review_path=review_path, pending=pending)
    except Exception:
        connection.execute(sa.text("ROLLBACK TO SAVEPOINT registry_metadata_review"))
        connection.execute(sa.text("RELEASE SAVEPOINT registry_metadata_review"))
        raise
    connection.execute(sa.text("RELEASE SAVEPOINT registry_metadata_review"))
    return result


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--prepare", action="store_true", help="read-only source binding export; creates no decisions")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--exercise-id", action="append")
    parser.add_argument("--amount-requirement", action="append", metavar="EXERCISE_ID=STATE",
                        help="explicit amount-only draft declaration before review; required or not_required")
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--packet-sha256")
    parser.add_argument("--review", type=Path, default=REVIEW_CSV)
    args = parser.parse_args()
    if (args.packet is None) != (args.packet_sha256 is None):
        parser.error("--packet and --packet-sha256 must be supplied together")
    if args.amount_requirement and not args.prepare:
        parser.error("--amount-requirement is only valid with --prepare")
    if args.prepare:
        if args.output is None or args.packet is not None:
            parser.error("--prepare requires --output and uses the original pinned pending catalogue")
        declarations = {}
        for item in args.amount_requirement or []:
            eid, separator, value = item.partition("=")
            if not separator or not eid or eid in declarations or normalize_requirement(value) is None:
                parser.error("--amount-requirement needs one unique EXERCISE_ID=required|not_required")
            declarations[eid] = value
        from app.db.database import engine
        with engine.begin() as connection:
            connection.execute(sa.text("SET TRANSACTION READ ONLY"))
            result = prepare_review_packet(connection, args.output, exercise_ids=args.exercise_id, amount_requirements=declarations)
        print(json.dumps(result))
        return
    if args.status:
        pending = pending_rows() if args.packet is None else _read_pending(args.packet, args.packet_sha256)
        decided = decisions(args.review, drafts=pending)
        print(json.dumps({
            "pending": len(pending),
            "accepted": sum(1 for r in decided.values() if r["Decision"] == ACCEPT),
            "rejected": sum(1 for r in decided.values() if r["Decision"] == REJECT),
            "withdrawn": sum(1 for r in decided.values() if r["Decision"] == WITHDRAW),
            "awaiting_review": len(pending) - len(decided),
        }))
        return
    from app.db.database import engine

    with engine.begin() as connection:
        result = apply_accepted(connection, apply=args.apply, review_path=args.review,
                                pending_path=args.packet, pending_sha256=args.packet_sha256)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
