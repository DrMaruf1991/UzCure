"""The search document of one registry row, and where registry rows come from.

THE DOCUMENT IS THE ROW'S OWN TEXT, NOTHING ADDED. It is built
deterministically from the registry row's own fields — its names in the four
plan languages, its maintained aliases, its English instruction, body region,
equipment and supervision level — in a fixed order with fixed labels. No
synonym, no clinical word and no condition is written in here; a registry edit
changes the document, and with it `content_sha256`, which is what makes the
embedding refresh incremental. `PREPROCESSING_VERSION` names this exact
construction: change the construction, change the version, and every row is
re-embedded into a new vector space instead of mixing two.

Row sources:
  * `SqlRegistryRowSource` — the offerable (active and approved) rows of
    `exercise_library` (PostgreSQL: the table has ARRAY columns).
  * `StaticRegistryRowSource` — rows supplied by the caller (tests, offline
    evaluation).
  * `repository_registry_rows()` — the 2,461 reviewed rows rebuilt from the
    repository's own registry files, for the offline evaluation only. It
    approximates the database (aliases and equipment exist only for the 1,473
    seed rows; supervision is absent) and is never a runtime source.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
import logging
import threading
import weakref
from collections import OrderedDict
from typing import Any, Protocol, runtime_checkable

from app.core.exercise_locale import stored_instruction

PREPROCESSING_VERSION = "registry-search-doc-v1"

#: The plan languages, in the codes the engine uses for a plan.
PLAN_LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
#: The registry's own keys for the four authored names.
_NAME_KEYS = ("en", "ru", "uz-Latn", "uz-Cyrl")


@dataclass(frozen=True)
class RegistrySearchRow:
    """The fields of one offerable registry row that retrieval reads."""

    exercise_id: str
    canonical_name: str
    names: dict[str, str] = field(default_factory=dict)  # en / ru / uz-Latn / uz-Cyrl
    aliases: tuple[str, ...] = ()
    instruction_en: str = ""
    body_region: str = ""
    equipment: tuple[str, ...] = ()
    supervision: str = ""
    specialty: str = ""
    # Plan languages (PLAN_LANGUAGES codes) with a stored instruction.
    instruction_languages: frozenset[str] = frozenset()
    has_verified_video: bool = False
    # The registry's own recorded applicability (`applicable_conditions`). Read
    # for eligibility ranking only (REG-1); never part of the embedded document,
    # so recording it changes no `content_sha256` and stales no vector.
    applicable_conditions: tuple[str, ...] = ()
    # REG-3: whether the row records its contraindications or precautions (None:
    # unknown to this source). Ranks an unrecorded row lower; not embedded.
    safety_metadata_recorded: bool | None = None

    def labels(self) -> tuple[str, ...]:
        """Every maintained identity of the row: canonical name, four names, aliases."""
        values = [self.canonical_name, *(self.names.get(k, "") for k in _NAME_KEYS), *self.aliases]
        return tuple(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


def _clean(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def search_document(row: RegistrySearchRow) -> str:
    """The deterministic text embedded for this row (PREPROCESSING_VERSION)."""
    lines = [f"name: {_clean(row.canonical_name)}"]
    for key in _NAME_KEYS:
        value = _clean(row.names.get(key, ""))
        if value:
            lines.append(f"name {key}: {value}")
    aliases = [_clean(a) for a in row.aliases if _clean(a)]
    if aliases:
        lines.append("aliases: " + "; ".join(aliases))
    for label, value in (
        ("body region", row.body_region),
        ("equipment", "; ".join(_clean(e) for e in row.equipment if _clean(e))),
        ("supervision", row.supervision),
        ("instructions", row.instruction_en),
    ):
        value = _clean(value)
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines)


def content_sha256(row: RegistrySearchRow) -> str:
    """Identity of exactly what would be embedded, version included."""
    payload = PREPROCESSING_VERSION + "\n" + search_document(row)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _strings(value: Any) -> tuple[str, ...]:
    if isinstance(value, (list, tuple, set)):
        return tuple(str(v).strip() for v in value if isinstance(v, str) and v.strip())
    return ()


def _instruction_languages(instructions: Any) -> frozenset[str]:
    return frozenset(lang for lang in PLAN_LANGUAGES if stored_instruction(instructions, lang))


def row_from_library(row: Any) -> RegistrySearchRow:
    """Map an `exercise_library` row (ORM object or row tuple) to a search row."""
    display = row.display_name if isinstance(row.display_name, dict) else {}
    instructions = row.instructions if isinstance(row.instructions, dict) else {}
    names = {key: str(display[key]) for key in _NAME_KEYS if isinstance(display.get(key), str)}
    if "uz-Latn" not in names and isinstance(display.get("uz"), str):
        names["uz-Latn"] = display["uz"]
    from app.core.registry_media_authority import registry_media_review
    from app.models.exercise_library import _playable_video_url

    try:
        reviewed = registry_media_review(row) is not None
        playable = reviewed and _playable_video_url(row.video_url, row.video_status) is not None
    except Exception:  # noqa: BLE001 - a media read never removes a candidate
        playable = False
    return RegistrySearchRow(
        exercise_id=row.exercise_id,
        canonical_name=row.canonical_name or "",
        names=names,
        aliases=_strings(row.aliases),
        instruction_en=stored_instruction(instructions, "en") or "",
        body_region=str(row.body_region or ""),
        equipment=_strings(row.equipment_needed),
        supervision=str(row.supervision_level or ""),
        specialty=str(row.specialty or ""),
        instruction_languages=_instruction_languages(instructions),
        has_verified_video=bool(playable),
        applicable_conditions=_strings(getattr(row, "applicable_conditions", None)),
        safety_metadata_recorded=_safety_recorded(row),
    )


def _safety_recorded(row: Any) -> bool:
    """Whether a library row records contraindications or precautions (registry_recording contract)."""
    from app.features.plan_generation.domain.registry_recording import recorded_entries

    return any(
        recorded_entries(getattr(row, field, None)) is not None for field in ("contraindications", "precautions")
    )


@runtime_checkable
class RegistryRowSource(Protocol):
    async def by_ids(self, identifiers: list[str]) -> list[RegistrySearchRow]:
        """Offerable rows for exact stored identities, without scanning the catalogue."""
        ...

    async def rows(self) -> list[RegistrySearchRow]:
        """Every offerable registry row, in exercise_id order."""


class StaticRegistryRowSource:
    def __init__(self, rows: list[RegistrySearchRow]):
        self._rows = sorted(rows, key=lambda r: r.exercise_id)

    async def rows(self) -> list[RegistrySearchRow]:
        return list(self._rows)

    async def by_ids(self, identifiers: list[str]) -> list[RegistrySearchRow]:
        wanted = set(identifiers)
        return [row for row in self._rows if row.exercise_id in wanted]


# THE OFFERABLE REGISTRY IS READ ONCE PER PROCESS PER REGISTRY STATE (master prompt §8:
# repeated retrieval). Every generation read all 2,461 offerable rows with their
# four-language text (staging job 1a956aa8: rows_ms 802.6 of a 2,648 ms retrieval;
# gate candidate f35136c6: match_exercises 0.9-1.9 s per job against 0.13 s on the
# legacy pool, which pushed the fifth of five concurrent submissions past the 5 s
# queue bound, A-LAT-1). The rows are frozen dataclasses. The cache is keyed by the
# engine (a weak reference: a disposed test engine takes its entry with it) and by a
# fingerprint of the offerable set - every (exercise_id, version, updated_at) - read
# with one indexed query; any registry change (a new row, an edit, a withdrawal) is a
# different fingerprint and a fresh read. Nothing is served from a stale registry.
_ROWS_BY_ENGINE: "weakref.WeakKeyDictionary[Any, OrderedDict[str, tuple[list[RegistrySearchRow], Any]]]" = weakref.WeakKeyDictionary()
_ROWS_CACHE_ENTRIES_PER_ENGINE = 2
ROWS_CACHE_STATS = {"hits": 0, "misses": 0, "waited": 0}
# SINGLE FLIGHT: concurrent first readers of one engine wait for the one read instead
# of each reading (gate a90947f1, concurrency gate: the first three of five jobs started
# together before any entry existed and each read the registry in parallel, 1.1-2.3 s;
# the two jobs that followed read it in 0.13 s).
_READ_LOCKS: "weakref.WeakKeyDictionary[Any, threading.Lock]" = weakref.WeakKeyDictionary()
_LOCKS_GUARD = threading.Lock()


def _read_lock(engine: Any) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _READ_LOCKS.get(engine)
        if lock is None:
            lock = _READ_LOCKS[engine] = threading.Lock()
        return lock
_log = logging.getLogger(__name__)


def _offerable_fingerprint(db: Any) -> str:
    """sha256 over every offerable row's (exercise_id, version, updated_at, text digest), in id order.

    The text digest (instructions, display names, canonical name) is computed by the database on PostgreSQL
    (md5 of the JSON text, no row text crosses the wire) and in Python elsewhere: a text
    migration written with raw SQL (v1226/v1227 `UPDATE ... jsonb_set`) moves neither
    version nor updated_at (Fable, FABLE-C41-AUDIT F12), so the texts themselves are part
    of the registry state the cache is keyed by.
    """
    from sqlalchemy import Text, cast, func
    from app.models.exercise_library import ExerciseLibrary

    dialect = ""
    try:
        dialect = db.get_bind().dialect.name
    except Exception:  # noqa: BLE001
        dialect = ""
    if dialect == "postgresql":
        text_digest = func.md5(func.concat(
            func.coalesce(cast(ExerciseLibrary.instructions, Text), ""), "|",
            func.coalesce(cast(ExerciseLibrary.display_name, Text), ""), "|",
            func.coalesce(ExerciseLibrary.canonical_name, ""),
        ))
        rows = (
            db.query(ExerciseLibrary.exercise_id, ExerciseLibrary.version, ExerciseLibrary.updated_at, text_digest)
            .filter(*ExerciseLibrary.offerable())
            .order_by(ExerciseLibrary.exercise_id.asc())
            .all()
        )
    else:
        raw = (
            db.query(ExerciseLibrary.exercise_id, ExerciseLibrary.version, ExerciseLibrary.updated_at,
                     ExerciseLibrary.instructions, ExerciseLibrary.display_name, ExerciseLibrary.canonical_name)
            .filter(*ExerciseLibrary.offerable())
            .order_by(ExerciseLibrary.exercise_id.asc())
            .all()
        )
        rows = [
            (r[0], r[1], r[2], hashlib.md5(("|".join(json.dumps(x, sort_keys=True, ensure_ascii=False) if isinstance(x, dict) else str(x or "") for x in r[3:])).encode("utf-8")).hexdigest())
            for r in raw
        ]
    digest = hashlib.sha256()
    for exercise_id, version, updated_at, text in rows:
        digest.update(f"{exercise_id}{version}{updated_at}{text}".encode("utf-8"))
    return f"{len(rows)}:{digest.hexdigest()}"


def _engine_of(db: Any) -> Any:
    try:
        return db.get_bind()
    except Exception:  # noqa: BLE001 - a session without a bind caches nothing
        return None


async def warm_offerable_rows(db: Any) -> dict[str, Any]:
    """Read the offerable registry once at process start so no generation pays the
    first read (gate 16d10e35: with the cache alone the first reader in each server
    process still took ~1.0 s inside match_exercises while its siblings waited; the
    queue's fifth submission sat at 4.9 s against A-LAT-1's 5.0 s)."""
    import time

    started = time.monotonic()
    source = SqlRegistryRowSource(db)
    rows = await source.rows()
    report = {"rows": len(rows), "source": source.rows_source, "ms": round((time.monotonic() - started) * 1000, 1)}
    _log.info("registry_rows_warm rows=%d source=%s ms=%s", report["rows"], report["source"], report["ms"])
    return report


class SqlRegistryRowSource:
    """Offerable `exercise_library` rows (PostgreSQL). One read per instance,
    and one read per process per registry state (see _ROWS_BY_ENGINE).

    RC-031: rows a specialty lists under one name with different safety
    levels are never returned (app.core.registry_identity); the report that
    withheld them is `identity_report()`, for the retrieval audit.
    """

    def __init__(self, db: Any, *, identity: Any = None):
        self._db = db
        self._cache: list[RegistrySearchRow] | None = None
        self._identity = identity
        self.rows_source: str | None = None

    def _supplied_identity(self) -> Any:
        """The report given at construction (a report, or a callable the
        repository shares so one job reads its registry once), else None."""
        if callable(self._identity):
            self._identity = self._identity()
        return self._identity

    def identity_report(self) -> Any:
        """This source's identity report; computed from its own full read when
        none was supplied (never from a partial read)."""
        report = self._supplied_identity()
        if report is None:
            from app.core.registry_identity import registry_identity_report

            self._identity = report = registry_identity_report(self._db)
        return report

    async def by_ids(self, identifiers: list[str]) -> list[RegistrySearchRow]:
        if not identifiers:
            return []
        wanted = list(dict.fromkeys(identifiers))
        if self._cache is not None:
            return [row for row in self._cache if row.exercise_id in wanted]
        from app.core.db_thread import db_in_thread
        from app.core.registry_identity import IdentityRow, identity_report
        from app.models.exercise_library import ExerciseLibrary

        def read():
            try:
                supplied = self._supplied_identity()
                criteria = ExerciseLibrary.exercise_id.in_(wanted)
                if supplied is None:
                    # ONE bounded SQL still: the requested rows and the offerable
                    # rows of their specialties, where every RC-031 conflict of a
                    # requested row lives (a conflict is within one specialty).
                    from sqlalchemy import or_, select

                    criteria = or_(criteria, ExerciseLibrary.specialty.in_(
                        select(ExerciseLibrary.specialty).where(ExerciseLibrary.exercise_id.in_(wanted))
                        .scalar_subquery()
                    ))
                found = self._db.query(ExerciseLibrary).filter(
                    *ExerciseLibrary.offerable(), criteria
                ).order_by(ExerciseLibrary.exercise_id.asc()).all()
                withheld = (supplied or identity_report(
                    IdentityRow(r.exercise_id, r.canonical_name or "", r.specialty, r.safety_level) for r in found
                )).withheld_ids
                return [
                    row_from_library(row) for row in found
                    if row.exercise_id in wanted and row.exercise_id not in withheld
                ]
            finally:
                self._db.rollback()

        return await db_in_thread(read)

    async def rows(self) -> list[RegistrySearchRow]:
        if self._cache is not None:
            return list(self._cache)
        from app.core.db_thread import db_in_thread
        from app.core.registry_identity import IdentityRow, identity_report
        from app.models.exercise_library import ExerciseLibrary

        def _served_from_cache(engine: Any, fingerprint: str, waited: bool) -> list[RegistrySearchRow] | None:
            cached = _ROWS_BY_ENGINE.get(engine, {}).get(fingerprint) if engine is not None else None
            if cached is None:
                return None
            rows, report = cached
            ROWS_CACHE_STATS["hits"] += 1
            if waited:
                ROWS_CACHE_STATS["waited"] += 1
            self.rows_source = "process_cache"
            if self._supplied_identity() is None:
                self._identity = report
            _log.info("registry_rows_cache hit=true waited=%s fingerprint=%s rows=%d", waited, fingerprint[-8:], len(rows))
            return list(rows)

        def _read() -> list[RegistrySearchRow]:
            try:
                engine = _engine_of(self._db)
                fingerprint = _offerable_fingerprint(self._db)
                served = _served_from_cache(engine, fingerprint, waited=False)
                if served is not None:
                    return served
                lock = _read_lock(engine) if engine is not None else threading.Lock()
                with lock:
                    served = _served_from_cache(engine, fingerprint, waited=True)
                    if served is not None:
                        return served
                    return _read_locked(engine, fingerprint)
            finally:
                self._db.rollback()

        def _read_locked(engine: Any, fingerprint: str) -> list[RegistrySearchRow]:
            found = (
                self._db.query(ExerciseLibrary)
                .filter(*ExerciseLibrary.offerable())
                .order_by(ExerciseLibrary.exercise_id.asc())
                .all()
            )
            # The identity report of the FULL offerable read, cached with the rows it
            # describes; a caller that supplied its own report keeps it.
            report = identity_report(
                IdentityRow(r.exercise_id, r.canonical_name or "", r.specialty, r.safety_level)
                for r in found
            )
            if self._supplied_identity() is None:
                self._identity = report
            withheld = self._identity.withheld_ids
            rows = [row_from_library(r) for r in found if r.exercise_id not in withheld]
            ROWS_CACHE_STATS["misses"] += 1
            self.rows_source = "database"
            if engine is not None:
                entries = _ROWS_BY_ENGINE.setdefault(engine, OrderedDict())
                entries[fingerprint] = (rows, self._identity)
                while len(entries) > _ROWS_CACHE_ENTRIES_PER_ENGINE:
                    entries.popitem(last=False)
            _log.info("registry_rows_cache hit=false fingerprint=%s rows=%d", fingerprint[-8:], len(rows))
            return rows

        self._cache = await db_in_thread(_read)
        return list(self._cache)


# ── Offline evaluation corpus (never a runtime source) ─────────────────────

_ROOT = Path(__file__).resolve().parents[4]
_CSV = _ROOT / "data" / "registry-import" / "exercise_registry_v5_2461.csv"
_TEXT = _ROOT / "alembic" / "data" / "registry_exercise_text_v1143.json"


def repository_registry_rows() -> list[RegistrySearchRow]:
    """The 2,461 reviewed registry rows rebuilt from repository files.

    Names, specialty and body region from the reviewed CSV; four-language
    names and instructions from the reviewed text (v1143); aliases, equipment
    and supervision from the pinned clinical metadata the database registry is
    provisioned with (registry_clinical_metadata; S9c: never the deleted Python
    seed registries it was once derived from). Every row counts as offerable
    here; the database decides that at runtime.
    """
    from app.services.registry_clinical_metadata import metadata_by_id

    metadata = metadata_by_id()
    with _CSV.open(encoding="utf-8-sig", newline="") as handle:
        reviewed = list(csv.DictReader(handle))
    text = json.loads(_TEXT.read_text(encoding="utf-8"))
    rows: list[RegistrySearchRow] = []
    for record in reviewed:
        exercise_id = record["ExerciseID"]
        reviewed_text = text.get(exercise_id) or {}
        names = {k: v for k, v in (reviewed_text.get("name") or {}).items() if isinstance(v, str)}
        for key, column in (("en", "NameEN"), ("ru", "NameRU"), ("uz-Latn", "NameUZ"), ("uz-Cyrl", "NameUZCyrl")):
            if not names.get(key) and record.get(column):
                names[key] = record[column]
        instructions = reviewed_text.get("instructions") or {}
        rows.append(
            RegistrySearchRow(
                exercise_id=exercise_id,
                canonical_name=record["CanonicalName"],
                names=names,
                aliases=_strings((metadata.get(exercise_id) or {}).get("aliases")),
                instruction_en=stored_instruction(instructions, "en") or "",
                body_region=record.get("BodyRegion") or "",
                equipment=_strings((metadata.get(exercise_id) or {}).get("equipment_needed")),
                supervision=str((metadata.get(exercise_id) or {}).get("supervision_level") or ""),
                specialty=record.get("Specialty") or "",
                instruction_languages=_instruction_languages(instructions),
                applicable_conditions=_strings((metadata.get(exercise_id) or {}).get("applicable_conditions")),
                safety_metadata_recorded=bool({"contraindications", "precautions"} & set(metadata.get(exercise_id) or {})),
            )
        )
    return sorted(rows, key=lambda r: r.exercise_id)
