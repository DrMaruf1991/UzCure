"""The exercise registry — the only built-in clinical source (owner rule).

Rows come from the platform's `exercise_library` table (one READ-ONLY snapshot transaction) or a JSONL export of
the same rows. Code then attaches `dose_v1` (dose.py) and condition codes (data/condition_vocab.json +
data/tags.json, both ai_proposed structure built in the lab). Embeddings are built once per registry content and
cached on disk.

DIRECT POSTGRESQL (merged with the concurrent v1259 release, 2026-11-29; backend-receipt-projection-contract.md):
- PostgreSQL `exercise_library` is the catalog; the service reloads when its fingerprint changes (api.py watcher).
- The 38 exported columns carry the v1259 metadata (clinical_profile, evidence_provenance, ICF, PMIDs ...).
- A dose-review receipt comes ONLY from the backend-owned table `exercise_registry_dose_receipts`, joined on
  (exercise_id, row_id, registry_version). This service never reads audit_logs and never infers a review:
  `governance_tier = 'AUTO_APPROVED'` and a rewritten range are not receipts, and a missing approval is not approval.
- `read_postgres_catalog` reads the fingerprint AND the rows in ONE `REPEATABLE READ, READ ONLY` transaction, so
  the fingerprint the service remembers always describes the rows it holds. (Two separate reads let a writer commit
  in between: the service then remembered the newer state while holding the older rows and never reloaded.)
- Nothing is written to disk here. A registry is published (api.py) only after it passed integrity and vector checks.
"""
from __future__ import annotations

import hashlib
import json
import math
import copy
import os
import tempfile
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import core
from .dose import normalize_rows

log = logging.getLogger("uzcure_v4.registry")

PKG_DATA = Path(__file__).resolve().parent / "data"
RECEIPT_TABLE = "exercise_registry_dose_receipts"
RECEIPT_PROJECTION = "postgres_receipt_projection"
LEGACY_VERIFIED_ABSENT = "legacy_verified_absent"
# The exported row: exactly these keys (plus `dose_review` where a receipt joins). `id` and `updated_at` are read
# for the join and the fingerprint only and are not part of a row.
REGISTRY_COLUMNS = (
    "exercise_id", "canonical_name", "display_name", "aliases", "specialty", "body_system", "body_region",
    "category", "subcategory", "allowed_phases", "applicable_conditions", "contraindications", "precautions",
    "safety_level", "default_sets", "default_reps", "default_hold", "default_frequency", "dosage_ranges",
    "equipment_needed", "supervision_level", "instructions", "video_url", "video_status",
    "video_managed_object_id", "amount_requirement", "evidence_level", "evidence_source", "evidence_pmids",
    "icf_codes", "progression_criteria", "next_exercise_id", "prerequisite_exercise_id", "difficulty_rank",
    "version", "governance_tier", "clinical_profile", "evidence_provenance")
# What a database from before v1259 has (explicit legacy mode only).
LEGACY_REGISTRY_COLUMNS = (
    "exercise_id", "canonical_name", "display_name", "aliases", "specialty", "body_region", "category",
    "subcategory", "allowed_phases", "applicable_conditions", "contraindications", "precautions", "safety_level",
    "default_sets", "default_reps", "default_hold", "default_frequency", "dosage_ranges", "equipment_needed",
    "supervision_level", "instructions", "video_url", "amount_requirement")
# ExerciseLibrary.offerable(), strict: a NULL approval_status is not an approval and is never coalesced to one.
_OFFERABLE = "e.is_active IS TRUE AND e.approval_status = 'approved'"
_RECEIPT_JOIN = (f"LEFT JOIN {RECEIPT_TABLE} r ON r.exercise_id = e.exercise_id AND r.row_id = e.id "
                 "AND r.registry_version = e.version")


def _lateral(columns) -> str:
    return "CROSS JOIN LATERAL (SELECT " + ", ".join(f"e.{c}" for c in columns) + ") d"


# Contract section 3.3. Besides the row, each line says whether a receipt joined and whether the stored envelope
# agrees with the columns of its own table row; an envelope that does not is not attached (see _attach_receipts).
EXPORT_SQL = f"""SELECT row_to_json(d)::text, r.dose_review::text, r.exercise_id IS NOT NULL,
       COALESCE(r.dose_review->>'row_id' = r.row_id::text
                AND r.dose_review->>'registry_version' = r.registry_version::text
                AND r.dose_review->>'audit_id' = r.audit_id::text
                AND r.dose_review->>'review_id' = r.review_id
                AND r.dose_review->>'source_contract' = r.source_contract
                AND r.dose_review->>'dose_sha256' = r.dose_sha256::text, FALSE)
FROM exercise_library e
{_RECEIPT_JOIN}
{_lateral(REGISTRY_COLUMNS)}
WHERE {_OFFERABLE}
ORDER BY e.exercise_id"""

# Contract section 3.4: a receipt that appears, disappears or stops joining changes the hash although no registry
# column moved (an acceptance or withdrawal that changes no value leaves `version` where it was). Including
# `md5(row_to_json(d)::text)` also ensures an unbumped direct SQL edit to any exported column is never missed by
# the watcher (`force=False`).
FINGERPRINT_SQL = f"""SELECT COUNT(*)::int, COALESCE(MAX(e.version), 0)::int, COALESCE(MAX(e.updated_at)::text, ''),
       COALESCE(encode(sha256(convert_to(string_agg(
           e.exercise_id || ':' || COALESCE(e.version::text, '0') || ':' || COALESCE(e.updated_at::text, '') || ':' ||
           md5(row_to_json(d)::text) || ':' ||
           COALESCE(r.audit_id::text, '0') || ':' || COALESCE(r.dose_sha256, ''),
           '|' ORDER BY e.exercise_id), 'UTF8')), 'hex'), '')
FROM exercise_library e
{_RECEIPT_JOIN}
{_lateral(REGISTRY_COLUMNS)}
WHERE {_OFFERABLE}"""

# Receipts recorded for an offerable row that no longer join it (the row was edited or recreated after the review).
STALE_RECEIPTS_SQL = f"""SELECT COUNT(*)::int FROM {RECEIPT_TABLE} r JOIN exercise_library e ON e.exercise_id = r.exercise_id
WHERE {_OFFERABLE} AND NOT COALESCE(r.row_id = e.id AND r.registry_version = e.version, FALSE)"""

NEW_CODE_MERGE = {"prematurity": "preterm_infant", "wheelchair_user": "wheelchair_dependence"}
NO_EQUIPMENT = frozenset({"none", "no_equipment", "no equipment", "n/a", "na"})
# Only direct clinical guideline records may answer routine non-harm internal evidence lookups.
# Indirect specialty guidelines, case reports, case applications and very-low-certainty reviews keep
# their exact provenance on the row (`evidence_provenance` / `evidence_pmids`) but are never returned
# as direct internal evidence (those questions fall back to PubMed).
DIRECT_INTERNAL_EVIDENCE_TYPES = frozenset({"direct_exercise_guideline"})
_SYNTHESIZED_EVIDENCE_PREFIXES = (
    "direct evidence supporting ",
    "specialty rehabilitation guideline supporting ",
)


@dataclass(frozen=True)
class Catalog:
    """One consistent read of the source. `rows` is None when the caller's fingerprint is still current."""
    rows: list | None
    fingerprint: str = ""
    info: dict = field(default_factory=dict)


def _table_columns(cur, table: str) -> set[str]:
    cur.execute("SELECT attname FROM pg_attribute WHERE attrelid = to_regclass(%s) AND attnum > 0 AND NOT attisdropped",
                (table,))
    return {r[0] for r in cur.fetchall()}


def _require(columns: set[str], needed, what: str) -> None:
    if not columns:
        raise RuntimeError("Direct PostgreSQL: table exercise_library is absent or not visible to the engine role")
    missing = [c for c in needed if c not in columns]
    if missing:
        raise RuntimeError(f"Direct PostgreSQL: exercise_library lacks {what} column(s): {', '.join(missing)}")


def _prove_no_authority_state(cur, columns: set[str]) -> None:
    """Legacy mode only. Raises unless THIS transaction can show that no acceptance and no source enrichment
    exists; a loader that carries neither may serve the rows only then."""
    import psycopg

    try:
        cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass('audit_logs')")
        audit = cur.fetchone()
        if audit is not None:
            if audit[0]:
                raise RuntimeError("Direct PostgreSQL cannot prove receipt absence under audit RLS; use the backend JSONL export")
            cur.execute("""SELECT EXISTS (SELECT 1 FROM audit_logs
                WHERE resource_type='exercise_library' AND event_type='registry.metadata.accept'
                AND success='true')""")
            if cur.fetchone()[0]:
                raise RuntimeError("Direct PostgreSQL cannot preserve Source3 receipts without the backend receipt "
                                   f"projection table {RECEIPT_TABLE}; use it or the backend JSONL export")
    except psycopg.Error:
        raise RuntimeError("Direct PostgreSQL cannot verify receipt authority; use the backend receipt projection "
                           "or the backend JSONL export") from None
    # The same holds for the source-enrichment recording state: which stored lists are still the
    # unreviewed primary-source packet is decided by the backend against its pinned packet and written
    # into its JSONL export (`source_enrichment`). These raw columns cannot show it, so a database where
    # an enrichment was ever applied is refused rather than read as `recorded`. Two independent traces
    # of the migration are checked: its audit event and its row actor.
    try:
        enriched = False
        if audit is not None:
            cur.execute("""SELECT EXISTS (SELECT 1 FROM audit_logs
                WHERE resource_type='exercise_library' AND event_type='registry.source_enrichment')""")
            enriched = bool(cur.fetchone()[0])
        if not enriched and "updated_by" in columns:
            cur.execute("""SELECT EXISTS (SELECT 1 FROM exercise_library
                WHERE updated_by LIKE 'registry\\_source\\_enrichment%')""")
            enriched = bool(cur.fetchone()[0])
    except psycopg.Error:
        raise RuntimeError("Direct PostgreSQL cannot verify source-enrichment state; use the backend JSONL export") from None
    if enriched:
        raise RuntimeError("Direct PostgreSQL cannot carry the source-enrichment review state; use the backend JSONL export")


def _receipt_mode(cur, receipt_projection: str) -> tuple[str, tuple]:
    """(receipt source, exported columns) for this transaction, or a clear refusal. Introspection only: a failed
    statement would end the snapshot transaction, so nothing here is tried and retried."""
    columns = _table_columns(cur, "exercise_library")
    cur.execute("SELECT to_regclass(%s) IS NOT NULL, COALESCE(has_table_privilege(to_regclass(%s), 'SELECT'), FALSE)",
                (RECEIPT_TABLE, RECEIPT_TABLE))
    present, readable = cur.fetchone()
    if present and not readable:
        raise RuntimeError(f"Direct PostgreSQL: the engine role has no SELECT on the backend receipt projection "
                           f"table {RECEIPT_TABLE}; refusing to serve rows without their receipts")
    if present:
        _require(columns, (*REGISTRY_COLUMNS, "id", "updated_at", "is_active", "approval_status"), "v1259 registry")
        return RECEIPT_PROJECTION, REGISTRY_COLUMNS
    if receipt_projection != LEGACY_VERIFIED_ABSENT:
        raise RuntimeError(f"Direct PostgreSQL requires the backend receipt projection table {RECEIPT_TABLE} "
                           "(backend migration v1260); it is absent or not visible to the engine role")
    _require(columns, (*LEGACY_REGISTRY_COLUMNS, "is_active", "approval_status"), "registry")
    _prove_no_authority_state(cur, columns)
    return LEGACY_VERIFIED_ABSENT, tuple(c for c in REGISTRY_COLUMNS if c in columns)


def _attach_receipts(cur) -> tuple[list[dict], list[str]]:
    rows, inconsistent = [], []
    for text, envelope, joined, bound in cur.fetchall():
        row = json.loads(text)
        if joined and bound:
            row["dose_review"] = json.loads(envelope)
        elif joined:
            # The envelope names another audit row, review, row or digest than the table row that carries it.
            # Nothing can say which is right, so the row is served without a receipt.
            inconsistent.append(row["exercise_id"])
        rows.append(row)
    return rows, inconsistent


def read_postgres_catalog(database_url: str, *, receipt_projection: str = "required",
                          unless_fingerprint: str | None = None, rows: bool = True) -> Catalog:
    """Fingerprint and rows of ONE database snapshot.

    `unless_fingerprint`: the fingerprint of the rows the caller holds; when the snapshot still has it, no rows are
    read and `Catalog.rows` is None. `rows=False` reads the fingerprint only.
    """
    import psycopg  # only needed for the postgres source

    with psycopg.connect(database_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            source, columns = _receipt_mode(cur, receipt_projection)
            info = {"receipt_source": source, "receipts_stale": 0, "receipts_inconsistent": []}
            if source == RECEIPT_PROJECTION:
                cur.execute(FINGERPRINT_SQL)
                count, max_version, max_updated_at, digest = cur.fetchone()
                info.update(rows=int(count or 0), max_version=int(max_version or 0), max_updated_at=str(max_updated_at or ""))
            else:
                # no version/updated_at/receipt to rely on there: the fingerprint is of the exported content itself
                cur.execute(f"""SELECT COUNT(*)::int, COALESCE(encode(sha256(convert_to(string_agg(
                    COALESCE(e.exercise_id::text, '') || ':' || md5(row_to_json(d)::text), '|' ORDER BY e.exercise_id),
                    'UTF8')), 'hex'), '') FROM exercise_library e {_lateral(columns)} WHERE {_OFFERABLE}""")
                count, digest = cur.fetchone()
                info.update(rows=int(count or 0))
            fingerprint = f"{source}:{digest}" if digest else ""
            info["catalog_sha256"] = str(digest or "")
            loaded = None
            if rows and not (unless_fingerprint and fingerprint and fingerprint == unless_fingerprint):
                if source == RECEIPT_PROJECTION:
                    cur.execute(EXPORT_SQL)
                    loaded, info["receipts_inconsistent"] = _attach_receipts(cur)
                    cur.execute(STALE_RECEIPTS_SQL)
                    info["receipts_stale"] = int(cur.fetchone()[0] or 0)
                else:
                    cur.execute(f"SELECT row_to_json(d)::text FROM exercise_library e {_lateral(columns)} "
                                f"WHERE {_OFFERABLE} ORDER BY e.exercise_id")
                    loaded = [json.loads(r[0]) for r in cur.fetchall()]
                if len(loaded) != info["rows"]:   # cannot happen inside one snapshot; never stamp a state not held
                    raise RuntimeError("Direct PostgreSQL: row count and fingerprint disagree within one snapshot")
        conn.rollback()
    if info["receipts_inconsistent"]:
        log.warning("%s receipt projection row(s) disagree with their own envelope and are served without a receipt: %s",
                    len(info["receipts_inconsistent"]), ", ".join(info["receipts_inconsistent"][:20]))
    return Catalog(loaded, fingerprint, info)


def postgres_catalog_fingerprint(database_url: str, receipt_projection: str = "required") -> dict:
    """READ-ONLY digest of the offerable catalog and its joined receipts (no rows are read)."""
    catalog = read_postgres_catalog(database_url, receipt_projection=receipt_projection, rows=False)
    return {"rows": catalog.info.get("rows", 0), "max_version": catalog.info.get("max_version", 0),
            "max_updated_at": catalog.info.get("max_updated_at", ""), "catalog_sha256": catalog.info["catalog_sha256"],
            "receipt_source": catalog.info["receipt_source"], "fingerprint": catalog.fingerprint}


def rows_from_postgres(database_url: str, receipt_projection: str = "required") -> list[dict]:
    return read_postgres_catalog(database_url, receipt_projection=receipt_projection).rows


def rows_from_file(path: str) -> list[dict]:
    with Path(path).open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def load_catalog(s, unless_fingerprint: str | None = None) -> Catalog:
    catalog = _load_catalog(s, unless_fingerprint)
    if catalog.rows is not None:
        from . import corrections   # V4_REGISTRY_CORRECTIONS=1 only; the source itself is never written
        applied = corrections.apply(catalog.rows)
        if applied:
            catalog.info["load_time_corrections"] = applied
    return catalog


def _load_catalog(s, unless_fingerprint: str | None = None) -> Catalog:
    if s.registry_source == "file":
        if not s.registry_file:
            raise RuntimeError("V4_REGISTRY_SOURCE=file needs V4_REGISTRY_FILE")
        return Catalog(rows_from_file(s.registry_file), "", {"receipt_source": "exported_file"})
    if s.registry_source != "postgres":
        raise RuntimeError(f"Unsupported V4_REGISTRY_SOURCE={s.registry_source!r}")
    if not s.database_url:
        raise RuntimeError("V4_REGISTRY_SOURCE=postgres needs DATABASE_URL")
    return read_postgres_catalog(s.database_url, unless_fingerprint=unless_fingerprint,
                                 receipt_projection=getattr(s, "registry_receipt_projection", "required"))


def load_rows(s) -> list[dict]:
    return load_catalog(s).rows


def write_atomic_snapshot(path: str | Path, rows: list[dict]) -> Path:
    """Replace `path` with these rows (canonical JSONL) in one step. The caller publishes verified rows only."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            for row in sorted(rows, key=lambda r: r["exercise_id"]):
                output.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return target


def _four_languages(value) -> bool:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return False
    if not isinstance(value, dict):
        return False
    text = lambda *keys: any(isinstance(value.get(k), str) and value[k].strip() for k in keys)  # noqa: E731
    return text("en") and text("ru") and text("uz-Latn", "uz") and text("uz-Cyrl")


def verify_registry_integrity(rows: list[dict]) -> dict:
    """What must hold before a set of rows may replace the registry in service, and what it contains.

    `errors` refuse the rows (no row, a row that is not an object, a missing/blank/duplicate id). The counts are
    reported in /v1/meta; a low count is information about the content, not a refusal.
    """
    errors: list[str] = []
    rows = rows if isinstance(rows, list) else []
    if not rows:
        errors.append("empty_registry")
    usable = [r for r in rows if isinstance(r, dict)]
    ids = [r.get("exercise_id") for r in usable]
    unique = {x for x in ids if isinstance(x, str) and x.strip()}
    if len(unique) != len(rows):
        errors.append(f"duplicate_or_missing_exercise_ids:{len(rows)}!={len(unique)}")
    count = lambda test: sum(1 for r in usable if test(r))  # noqa: E731
    return {
        "ok": not errors, "errors": errors, "rows": len(rows), "unique_ids": len(unique),
        "missing_4lang_name": count(lambda r: not _four_languages(r.get("display_name"))),
        "missing_4lang_instr": count(lambda r: not _four_languages(r.get("instructions"))),
        "with_pmids": count(lambda r: bool(core.as_list(r.get("evidence_pmids")))),
        "with_icf": count(lambda r: bool(core.as_list(r.get("icf_codes")))),
        "with_contraindications": count(lambda r: bool(core.as_list(r.get("contraindications")))),
        "with_phases": count(lambda r: bool(core.as_list(r.get("allowed_phases")))),
        "with_verified_video": count(lambda r: r.get("video_status") == "verified"),
    }


def load_structure(rows: list[dict]) -> tuple[dict, dict]:
    """Attach _codes/_groups/_general; return (code -> label, code -> group)."""
    vp, tp = PKG_DATA / "condition_vocab.json", PKG_DATA / "tags.json"
    vmap = json.loads(vp.read_text(encoding="utf-8"))["map"] if vp.exists() else {}
    tags = json.loads(tp.read_text(encoding="utf-8"))["tags"] if tp.exists() else {}
    vocab, groups = {}, {}
    for v in vmap.values():
        if v["group"] != "non_diagnostic":
            vocab.setdefault(v["code"], v["label_en"])
            groups.setdefault(v["code"], v["group"])
    # condition_vocab_extra.json (2026-12-03): the registry labels no entry above reached, mapped and reviewed for
    # sensitive/high-volume labels, awaiting the owner's confirmation, plus three codes the vocabulary lacked (tetraplegia,
    # spasticity, freezing_of_gait). Measured: 5,099 of 13,966 rows carried no code. Absent file = earlier behaviour.
    # OFF unless UZCURE_VOCAB_EXTRA=1: the owner's rule (test_unadjudicated_synonyms_stay_raw) is that a synonym no
    # clinician adjudicated stays raw; this file is for the doctors' test until the owner confirms it, switched on explicitly.
    xp = PKG_DATA / "condition_vocab_extra.json"
    extra = (json.loads(xp.read_text(encoding="utf-8"))
             if os.environ.get("UZCURE_VOCAB_EXTRA") == "1" and xp.exists() else {})
    for c, n in (extra.get("new_codes") or {}).items():
        vocab.setdefault(c, n["label_en"])
        groups.setdefault(c, n["group"])
    for raw, x in (extra.get("map") or {}).items():
        if raw not in vmap and x.get("code") in groups:
            vmap[raw] = {"raw": raw, "code": x["code"], "group": groups[x["code"]], "label_en": vocab[x["code"]]}
    for t in tags.values():
        for n in t.get("new_codes", []):
            c = NEW_CODE_MERGE.get(n["code"], n["code"])
            vocab.setdefault(c, n["label_en"])
            groups.setdefault(c, n["group"])
    for r in rows:
        codes, grp, gen = set(), set(), False
        for raw in core.as_list(r.get("applicable_conditions")):
            m = vmap.get(raw) if isinstance(raw, str) else None
            if m and m["group"] != "non_diagnostic":
                codes.add(m["code"])
                grp.add(m["group"])
            elif m is None and isinstance(raw, str) and raw.strip():
                # A value the map does not list but which, lower-cased with spaces as underscores, IS one of the
                # existing codes (the v1259 rows record conditions that way). Exact equality only: no partial
                # match, no synonym, no new code. A value that equals no existing code stays unmapped.
                norm = raw.strip().lower().replace(" ", "_")
                if norm in vocab:
                    codes.add(norm)
                    if norm in groups:
                        grp.add(groups[norm])
        t = tags.get(r["exercise_id"])
        if t and not codes:
            codes |= set(t["codes"]) | {NEW_CODE_MERGE.get(n["code"], n["code"]) for n in t.get("new_codes", [])}
            grp |= set(t["groups"]) | {groups[c] for c in codes if c in groups}
            gen = t["general"]
        r["_codes"], r["_groups"], r["_general"] = sorted(codes), sorted(grp), gen
    return vocab, groups


class Registry:
    DOCUMENT_VERSION = "v2_activity"
    MAX_DOCUMENT_CHARS = 2000

    def __init__(self, raw_rows: list[dict], data_dir: str | Path | None = None, *,
                 sync_source: str = "unknown", catalog: dict | None = None) -> None:
        if (not isinstance(raw_rows, (list, tuple))
                or any(not isinstance(r, dict) or not isinstance(r.get("exercise_id"), str) for r in raw_rows)):
            raise ValueError("Registry must contain unique, nonempty exercise IDs")
        raw_sorted = sorted(copy.deepcopy(raw_rows), key=lambda r: r["exercise_id"])
        ids = [r["exercise_id"] for r in raw_sorted]
        if not ids or any(not isinstance(x, str) or not x.strip() for x in ids) or len(ids) != len(set(ids)):
            raise ValueError("Registry must contain unique, nonempty exercise IDs")
        # normalize_rows() creates shallow dict copies and never mutates raw_sorted, so one deepcopy
        # isolates us from caller mutations without duplicating all nested row structures in memory.
        self.raw_rows = raw_sorted
        self.integrity = verify_registry_integrity(raw_sorted)
        # where these rows came from and what the source said about itself in the same read (read_postgres_catalog)
        self.sync_source = sync_source
        self.synced_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.catalog = copy.deepcopy(catalog) if catalog else {}
        self.content_hash = hashlib.sha256("\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False)
                                                     for r in raw_sorted).encode()).hexdigest()
        self.rows = normalize_rows(raw_sorted)
        self.vocab, self.vocab_groups = load_structure(self.rows)
        self.by_id = {r["exercise_id"]: r for r in self.rows}
        self.docs = [self._doc(r) for r in self.rows]
        self.dtoks = [core.toks(d) for d in self.docs]
        self.avgdl = sum(map(len, self.dtoks)) / max(len(self.dtoks), 1)
        df = Counter(t for d in self.dtoks for t in set(d))
        n = len(self.dtoks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in self.dtoks]
        np_ = PKG_DATA / "neutral_names.json"
        self.neutral = json.loads(np_.read_text(encoding="utf-8"))["names"] if np_.exists() else {}
        self.data_dir = Path(data_dir) if data_dir else None
        # Content-bound vector cache contract (format 3): keyed strictly by the exact embedding inputs
        # (documents_hash, exercise_ids, model, dimensions, document_version, max_document_chars) and
        # NOT by registry_hash, so metadata-only or receipt-only reloads reuse verified vectors with
        # zero provider calls and zero extra vector files while historical registry snapshots stay
        # keyed by content_hash.
        self.vector_contract = {
            "format": 3,
            "model": core.EMBEDDING_MODEL, "dimensions": core.EMBEDDING_DIMENSIONS,
            "document_version": self.DOCUMENT_VERSION, "max_document_chars": self.MAX_DOCUMENT_CHARS,
            "exercise_ids": ids,
            "documents_hash": hashlib.sha256(json.dumps(
                [d[:self.MAX_DOCUMENT_CHARS] for d in self.docs], ensure_ascii=False).encode()).hexdigest(),
        }
        self.vector_cache_hash = hashlib.sha256(json.dumps(self.vector_contract, sort_keys=True).encode()).hexdigest()
        # The backend's `source_enrichment` objects (core.source_enrichment_fields) are part of raw_rows, so of
        # content_hash and the persisted snapshot (never part of _doc or vector_cache_hash). Counted for /v1/meta;
        # a row whose object does not validate is served with degraded safety states and named.
        marked = [(r["exercise_id"], core.source_enrichment_fields(r)) for r in self.rows
                  if core.SOURCE_ENRICHMENT_KEY in r]
        self.source_enrichment = {"contract": core.SOURCE_ENRICHMENT_EXPORT_CONTRACT,
                                  "unreviewed_rows": sum(1 for _, fields in marked if fields),
                                  "invalid_rows": sum(1 for _, fields in marked if fields is None)}
        invalid = [eid for eid, fields in marked if fields is None]
        if invalid:
            logging.getLogger(__name__).warning(
                "%s registry row(s) carry an invalid source_enrichment object and are served as unreviewed: %s",
                len(invalid), ", ".join(invalid[:20]))
        self.receipts = self._receipt_status()
        self.rows_without_condition_code = sum(1 for r in self.rows if not r.get("_codes"))
        self._internal_evidence_index = self._build_internal_evidence_index()
        self.vecs = None
        vp = self._vec_path()
        if vp and vp.exists():
            try:
                cached = json.loads(vp.read_text(encoding="utf-8"))
                if cached.get("contract") != self.vector_contract:
                    raise ValueError("Vector cache contract mismatch")
                self._validate_vectors(cached.get("vectors"))
                self.vecs = cached["vectors"]
            except (OSError, ValueError, TypeError, AttributeError):
                logging.getLogger(__name__).warning("Ignoring invalid registry vector cache %s", vp.name)

    def _receipt_status(self) -> dict:
        """What is true of the receipts on the rows being served. `valid` is counted with the same check the
        dose rules use; an unvalidated `dose_review` object is never counted as a review."""
        from . import engine  # at call time: engine imports this module

        carrying = [r for r in self.rows if "dose_review" in r]
        valid = sum(1 for r in carrying if engine.has_current_dose_review(r))
        rejected = [r["exercise_id"] for r in carrying if not engine.has_current_dose_review(r)]
        if rejected:
            log.warning("%s registry row(s) carry a dose_review that does not validate and are served as unreceipted: %s",
                        len(rejected), ", ".join(rejected[:20]))
        return {"source": self.catalog.get("receipt_source") or "exported_rows", "valid": valid,
                "rejected": len(rejected), "stale": int(self.catalog.get("receipts_stale") or 0),
                "inconsistent": len(self.catalog.get("receipts_inconsistent") or [])}

    @staticmethod
    def _clean_internal_summary(src: dict) -> str:
        """Return a non-synthesized bibliographic summary or exact title; never emit template claims."""
        title = str(src.get("title") or "").strip()
        for key in ("section_or_recommendation", "summary"):
            raw = str(src.get(key) or "").strip()
            if raw and not raw.lower().startswith(_SYNTHESIZED_EVIDENCE_PREFIXES):
                return raw
        return title

    def _build_internal_evidence_index(self) -> dict[str, dict]:
        """PMID -> direct exercise guideline citation recorded by registry rows (`evidence_provenance.verified_sources`).

        Indirect specialty guidelines, case reports, case applications, and very-low-certainty reviews are
        excluded here (their exact provenance remains on each row's metadata) and fall back to PubMed.
        Synthesized template sentences ('Direct evidence supporting ...') are never used as passage text.
        """
        idx: dict[str, dict] = {}
        for r in self.rows:
            prov = r.get("evidence_provenance")
            if not isinstance(prov, dict):
                continue
            spec = str(r.get("specialty") or "")
            codes = set(r.get("_codes") or ()) | {str(c).lower() for c in core.as_list(r.get("applicable_conditions"))}
            sources = prov.get("verified_sources")
            for src in sources if isinstance(sources, list) else []:
                if not isinstance(src, dict):
                    continue
                pmid = str(src.get("pmid") or "").strip()
                if not pmid.isdigit():
                    continue
                ev_type = str(src.get("evidence_type") or "").strip().lower()
                if ev_type not in DIRECT_INTERNAL_EVIDENCE_TYPES:
                    continue
                summary = self._clean_internal_summary(src)
                if not summary:
                    continue
                if pmid not in idx:
                    idx[pmid] = {
                        "pmid": pmid, "doi": str(src.get("doi") or ""), "title": str(src.get("title") or "").strip(),
                        "journal": str(src.get("journal") or ""), "year": str(src.get("year") or ""),
                        "society": str(src.get("society") or ""),
                        "evidence_quality": str(src.get("evidence_quality") or ""),
                        "recommendation_strength": str(src.get("recommendation_strength") or ""),
                        "population": str(src.get("population_studied") or src.get("population") or ""),
                        "summary": summary,
                        "evidence_type": ev_type,
                        "specialties": set(), "codes": set(),
                    }
                if spec:
                    idx[pmid]["specialties"].add(spec)
                idx[pmid]["codes"].update(codes)
        return idx

    def internal_evidence_for_domain(self, domain: str, query: str, codes: frozenset, candidate_rows: list[dict],
                                     k: int = 2) -> list[dict]:
        """Direct guideline citations the registry records for the offered exercises (or for this patient's
        codes/specialty) that match the question. The text is the registry's bibliographic record (title /
        non-synthesized recommendation), not a passage fetched or retraction-checked from PubMed in this job."""
        if not self._internal_evidence_index:
            return []
        qt = {w for w in core.toks(query) if len(w) > 3}
        cand_pmids: set[str] = set()
        cand_specs: set[str] = set()
        for r in candidate_rows:
            if r.get("specialty"):
                cand_specs.add(str(r["specialty"]))
            for p in core.as_list(r.get("evidence_pmids")):
                if str(p).strip().isdigit():
                    cand_pmids.add(str(p).strip())
        codes = frozenset(codes or ())
        scored = []
        for pmid, rec in self._internal_evidence_index.items():
            blob = set(core.toks(f"{rec['title']} {rec['summary']} {rec['population']} {rec['society']} "
                                 f"{' '.join(sorted(rec['specialties']))}"))
            overlap = len(qt & blob)
            code_hit, cand_hit, spec_hit = bool(codes & rec["codes"]), pmid in cand_pmids, bool(cand_specs & rec["specialties"])
            if not (cand_hit or (overlap >= 2 and (code_hit or spec_hit))):
                continue
            score = (3.0 if cand_hit else 0.0) + (2.0 if code_hit else 0.0) + (1.0 if spec_hit else 0.0) + overlap * 0.75
            scored.append((score, rec))
        scored.sort(key=lambda x: (-x[0], x[1]["pmid"]))
        out = []
        for _, rec in scored[:k]:
            text = f"{rec['society']} ({rec['year']}): {rec['summary']}" if rec["society"] else rec["summary"]
            if rec["recommendation_strength"]:
                text = f"{text} [{rec['recommendation_strength']}]"
            out.append({"pmid": rec["pmid"], "doi": rec["doi"], "title": rec["title"], "year": rec["year"],
                        "journal": rec["journal"], "passage": text[:500],
                        "types": [rec["evidence_type"]] if rec["evidence_type"] else [],
                        "url": f"https://pubmed.ncbi.nlm.nih.gov/{rec['pmid']}/",
                        "retraction_status": "registry_metadata_unverified_pubmed", "source_channel": "internal_registry"})
        return out

    def persist_snapshot(self) -> None:
        """Keep the exact source version used by jobs, including after a restart/reload."""
        if self.data_dir is None:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        destination = self.data_dir / f"registry-{self.content_hash}.jsonl"
        if destination.exists():
            return
        fd, temporary = tempfile.mkstemp(prefix=".registry-", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
                for row in self.raw_rows:
                    output.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def snapshot(self, content_hash: str):
        if content_hash == self.content_hash:
            return self
        if len(content_hash) != 64 or any(c not in "0123456789abcdef" for c in content_hash):
            raise ValueError("Invalid registry snapshot hash")
        if self.data_dir is None:
            raise RuntimeError("Registry snapshot storage is unavailable")
        registry = Registry(rows_from_file(self.data_dir / f"registry-{content_hash}.jsonl"), self.data_dir,
                            sync_source="snapshot")
        if registry.content_hash != content_hash:
            raise RuntimeError("Registry snapshot content does not match its hash")
        return registry

    def _vec_path(self) -> Path | None:
        return self.data_dir / f"vectors-v2-{self.vector_cache_hash}.json" if self.data_dir else None

    @staticmethod
    def _doc(r: dict) -> str:
        """What the row IS, in English: name, aliases, region, category, equipment. The condition list, the specialty,
        the other-language names and the instruction text are not part of it (measured 2026-11-29: they made rows of
        one condition closer to each other than rows of one activity; the instruction text matched warnings)."""
        name = (r.get("canonical_name") or "").strip()
        dn = r.get("display_name")
        if isinstance(dn, str):
            try:
                dn = json.loads(dn)
            except ValueError:
                dn = {}
        shown = (dn.get("en") or "").strip() if isinstance(dn, dict) else ""
        aliases = [a for a in (str(x).strip() for x in core.as_list(r.get("aliases"))) if a]
        fields = [(r.get(f) or "").strip().replace("_", " ") for f in ("body_region", "category", "subcategory")]
        equipment = [e.replace("_", " ") for e in (str(x).strip() for x in core.as_list(r.get("equipment_needed")))
                     if e and e.lower() not in NO_EQUIPMENT]
        return " ".join(p for p in [name, "" if shown.lower() == name.lower() else shown, " ".join(aliases),
                                    *fields, " ".join(equipment)] if p)

    def _validate_vectors(self, vectors) -> None:
        if not isinstance(vectors, list) or len(vectors) != len(self.rows):
            raise ValueError("Embedding row count mismatch")
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != core.EMBEDDING_DIMENSIONS:
                raise ValueError("Embedding dimension mismatch")
            if any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) for x in vector):
                raise ValueError("Embedding contains invalid values")
            if not 0.99 <= sum(x * x for x in vector) <= 1.01:
                raise ValueError("Embedding is not unit normalized")

    def ensure_vectors(self) -> None:
        """Cache exact embedding inputs and model contract; publish only complete valid vectors."""
        if self.vecs is not None:
            return
        vecs = []
        try:
            for i in range(0, len(self.docs), 256):
                texts = [d[:self.MAX_DOCUMENT_CHARS] for d in self.docs[i:i + 256]]
                out, _ = core.embed(texts)
                if len(out) != len(texts):
                    raise ValueError("Embedding response batch count mismatch")
                vecs.extend(out)
            self._validate_vectors(vecs)
        except (ValueError, KeyError, TypeError) as e:
            # An answer that is not a complete set of valid vectors is a provider failure, not an engine fault:
            # boot keeps serving ready:false and a job reports a stable, retryable code. Nothing is published.
            reason = str(e) if isinstance(e, ValueError) else f"malformed embeddings response ({type(e).__name__})"
            raise core.ProviderError("PROVIDER_BAD_OUTPUT", f"embeddings: {reason}", True) from e
        vp = self._vec_path()
        if vp:
            vp.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".vectors-", dir=vp.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump({"contract": self.vector_contract, "vectors": vecs}, output, allow_nan=False)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, vp)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        self.vecs = vecs

    def bm25(self, query: str, k1: float = 1.4, b: float = 0.75) -> list[tuple[float, int]]:
        q = core.toks(query)
        scores = []
        for i, tf in enumerate(self.tf):
            dl = len(self.dtoks[i])
            s = sum(self.idf.get(t, 0) * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * dl / self.avgdl)) for t in q if t in tf)
            if s:
                scores.append((s, i))
        return sorted(scores, reverse=True)

    def dense(self, qvec: list[float]) -> list[tuple[float, int]]:
        """Cosine, not the raw product: stored and query vectors are only unit length to within 1%."""
        if not self.rows:
            return []
        if not self.vecs:
            raise core.ProviderError("PROVIDER_BAD_OUTPUT", "embeddings: registry vectors unavailable", True)
        if getattr(self, "_norms_of", None) is not self.vecs:
            self._norms = [math.sqrt(sum(x * x for x in v)) for v in self.vecs]
            self._norms_of = self.vecs
        try:
            qn = math.sqrt(sum(x * x for x in qvec))
            usable = (len(qvec) == len(self.vecs[0]) and math.isfinite(qn) and qn > 0
                      and all(type(x) in (int, float) and math.isfinite(x) for x in qvec))
        except (TypeError, ValueError, OverflowError):
            usable = False
        if not usable:
            raise core.ProviderError("PROVIDER_BAD_OUTPUT", "embeddings: unusable query vector", True)
        return sorted(((sum(a * b for a, b in zip(qvec, v)) / (qn * self._norms[i]), i)
                       for i, v in enumerate(self.vecs)), key=lambda item: (-item[0], self.rows[item[1]]["exercise_id"]))

    def status(self) -> dict:
        return {"rows": len(self.rows), "content_hash": self.content_hash[:16], "vectors_ready": self.vecs is not None,
                "condition_codes": len(self.vocab), "source_enrichment": dict(self.source_enrichment),
                # all of the below describe the rows IN SERVICE (a failed later sync is reported by api.meta)
                "sync_source": self.sync_source, "synced_at": self.synced_at,
                "catalog_fingerprint": self.catalog.get("catalog_sha256") or None,
                "load_time_corrections": dict(self.catalog.get("load_time_corrections") or {}),
                "receipts": dict(self.receipts),
                "integrity_ok": self.integrity["ok"],
                **{key: self.integrity[key] for key in ("missing_4lang_name", "missing_4lang_instr", "with_pmids",
                                                         "with_icf", "with_contraindications", "with_phases",
                                                         "with_verified_video")},
                "rows_without_condition_code": self.rows_without_condition_code,
                "internal_evidence_pmids": len(self._internal_evidence_index)}


def shown_name(reg, row: dict, patient_codes) -> dict:
    """The four-language name the doctor and the patient read (DrMaruf's audit 2026-11-22, patient 215: 'Passive ankle
    movement after spinal cord injury', '... in complex regional pain syndrome' for a trauma patient with neither).
    A registry name that names a condition, procedure or patient group the patient does not have is shown by its
    neutral name (data/neutral_names.json: the same name with only that part removed, four languages, drafted and
    judged by Claude, checked by code). A neutral name never adds a diagnosis, so an unmatched code errs safe."""
    n = (getattr(reg, "neutral", None) or {}).get(row.get("exercise_id"))
    dn = row.get("display_name") or {}
    if not n or set(n.get("named_codes") or ()) & set(patient_codes or ()):
        return dn
    return {"en": n["en"], "ru": n["ru"], "uz": n["uz-Latn"], "uz-Latn": n["uz-Latn"], "uz-Cyrl": n["uz-Cyrl"]}
