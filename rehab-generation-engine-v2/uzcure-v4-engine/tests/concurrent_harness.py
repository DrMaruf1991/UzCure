"""Shared harness for the concurrent-release integration tests (2026-11-29).

Real PostgreSQL only (V4_TEST_PG_URL, an isolated test cluster): every test gets its own schema holding
- `exercise_library` with the 38 exported v1259 columns plus the identity/admission columns the loader joins and
  filters on (id, version, updated_at, is_active, approval_status), and
- `exercise_registry_dose_receipts` exactly as written in backend-receipt-projection-contract.md section 1.

The engine under test is whatever `uzcure_v4` package is first on sys.path. The same test files are run, unchanged,
against the captured foreign release (task/fable-concurrent-engine/foreign_pkg) to record what fails before the merge.
Nothing here asserts on source text; every assertion is on what the service loads, serves, stamps or publishes.

`Tap` wraps psycopg.connect for the ENGINE's connections only and calls a hook at exact points (after its k-th
statement, after its n-th connection closed). A hook commits a change through a separate admin connection, so a
concurrent writer lands at a chosen boundary on every run. No sleeps decide an outcome.

Every registry row is a synthetic fixture unless a test says otherwise; no value is a clinical statement.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

PG_URL = os.environ.get("V4_TEST_PG_URL")
FIXTURES = Path(__file__).resolve().parent / "fixtures"

TEXT_COLUMNS = ("canonical_name specialty body_system body_region category subcategory safety_level default_sets "
                "default_reps default_hold default_frequency supervision_level video_url video_status "
                "video_managed_object_id amount_requirement evidence_level evidence_source progression_criteria "
                "next_exercise_id prerequisite_exercise_id governance_tier").split()
JSON_COLUMNS = ("display_name aliases allowed_phases applicable_conditions contraindications precautions "
                "equipment_needed instructions evidence_pmids icf_codes").split()
JSONB_COLUMNS = "dosage_ranges clinical_profile evidence_provenance".split()
EXPORTED_COLUMNS = frozenset(["exercise_id", "difficulty_rank", "version", *TEXT_COLUMNS, *JSON_COLUMNS, *JSONB_COLUMNS])
assert len(EXPORTED_COLUMNS) == 38
LEGACY_COLUMNS = ("exercise_id canonical_name display_name aliases specialty body_region category subcategory "
                  "allowed_phases applicable_conditions contraindications precautions safety_level default_sets "
                  "default_reps default_hold default_frequency dosage_ranges equipment_needed supervision_level "
                  "instructions video_url amount_requirement").split()
DOSE_FIELDS = ("default_sets", "default_reps", "default_hold", "default_frequency", "dosage_ranges", "amount_requirement")

LIBRARY_DDL = ("CREATE TABLE exercise_library (id SERIAL PRIMARY KEY, exercise_id VARCHAR(100) UNIQUE NOT NULL, "
               + ", ".join(f"{c} TEXT" for c in TEXT_COLUMNS) + ", "
               + ", ".join(f"{c} JSON" for c in JSON_COLUMNS) + ", "
               + ", ".join(f"{c} JSONB" for c in JSONB_COLUMNS)
               + ", difficulty_rank INTEGER, version INTEGER DEFAULT 1, is_active BOOLEAN DEFAULT TRUE, "
                 "approval_status VARCHAR(30), updated_by TEXT, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
# backend-receipt-projection-contract.md section 1, unqualified so it lives in the test schema
RECEIPTS_DDL = """CREATE TABLE exercise_registry_dose_receipts (
  exercise_id VARCHAR(100) PRIMARY KEY REFERENCES exercise_library(exercise_id) ON DELETE CASCADE,
  row_id INTEGER NOT NULL CHECK (row_id > 0),
  registry_version INTEGER NOT NULL CHECK (registry_version > 0),
  audit_id BIGINT NOT NULL CHECK (audit_id > 0),
  review_id VARCHAR(128) NOT NULL CHECK (btrim(review_id) <> ''),
  source_contract VARCHAR(64) NOT NULL CHECK (source_contract = 'registry-metadata-source/3'),
  dose_sha256 CHAR(64) NOT NULL CHECK (dose_sha256 ~ '^[0-9a-f]{64}$'),
  dose_review JSONB NOT NULL CHECK (jsonb_typeof(dose_review) = 'object'),
  projected_at TIMESTAMPTZ NOT NULL DEFAULT now())"""


def fixture_row(n: int, **over) -> dict:
    row = {
        "exercise_id": f"EX_{n:03d}", "canonical_name": f"Fixture exercise {n}",
        "display_name": {"en": f"Fixture {n}", "ru": f"Fixture {n}", "uz-Latn": f"Fixture {n}", "uz-Cyrl": f"Fixture {n}"},
        "aliases": [], "specialty": "fixture", "body_system": "FIXTURE", "body_region": "knee", "category": "strength",
        "subcategory": None, "allowed_phases": ["subacute"], "applicable_conditions": ["fixture_condition"],
        "contraindications": ["fixture contraindication"], "precautions": ["fixture precaution"],
        "safety_level": "low", "default_sets": "3", "default_reps": "10", "default_hold": "5",
        "default_frequency": "2x daily", "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12},
        "equipment_needed": [], "supervision_level": "independent", "instructions": {"en": "Fixture instruction."},
        "video_url": None, "video_status": "placeholder", "video_managed_object_id": None, "amount_requirement": None,
        "evidence_level": "B", "evidence_source": "fixture source", "evidence_pmids": [], "icf_codes": ["b730"],
        "progression_criteria": "fixture progression", "next_exercise_id": None, "prerequisite_exercise_id": None,
        "difficulty_rank": 2, "governance_tier": "AUTO_APPROVED", "clinical_profile": {"safety": {"stop_criteria": ["fixture stop"]}},
        "evidence_provenance": {"verified_sources": []},
    }
    row.update(over)
    return row


def dose_digest(row: dict) -> str:
    """Section 2 of the contract, written out here independently of the engine's own implementation."""
    payload = {"contract": "registry-dose-review-export/1", "exercise_id": row["exercise_id"],
               "dose": {field: row.get(field) for field in DOSE_FIELDS}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class Database:
    """One throwaway schema. `url` is what the engine connects with; `admin` is the test's own autocommit connection."""

    def __init__(self, *, library_ddl: str = LIBRARY_DDL, receipts: bool = True) -> None:
        import psycopg
        from psycopg.conninfo import make_conninfo
        self._connect = psycopg.connect            # the untapped function, captured before any Tap is installed
        self.schema = "fable_ce_" + uuid.uuid4().hex[:20]
        self.url = make_conninfo(PG_URL, options=f"-c search_path={self.schema}")
        self.admin = self._connect(PG_URL, autocommit=True)
        self.admin.execute(f"CREATE SCHEMA {self.schema}")
        self.admin.execute(f"SET search_path TO {self.schema}")
        self.admin.execute(library_ddl)
        if receipts:
            self.admin.execute(RECEIPTS_DDL)
        self.roles: list[str] = []

    def close(self) -> None:
        try:
            self.admin.execute(f"DROP SCHEMA {self.schema} CASCADE")
            for role in self.roles:
                self.admin.execute(f"DROP OWNED BY {role}")
                self.admin.execute(f"DROP ROLE {role}")
        finally:
            self.admin.close()

    # ---------------------------------------------------------------- registry rows
    def insert(self, row: dict, *, is_active=True, approval_status="approved", version=1) -> None:
        from psycopg.types.json import Json
        columns = [c for c in row if c in EXPORTED_COLUMNS and c != "version"]
        values = [Json(row[c]) if (c in JSON_COLUMNS or c in JSONB_COLUMNS) and row[c] is not None else row[c] for c in columns]
        self.admin.execute(
            f"INSERT INTO exercise_library ({', '.join(columns)}, is_active, approval_status, version) "
            f"VALUES ({', '.join(['%s'] * len(columns))}, %s, %s, %s)", [*values, is_active, approval_status, version])

    def seed(self, count: int = 3) -> list[dict]:
        rows = [fixture_row(n) for n in range(1, count + 1)]
        for row in rows:
            self.insert(row)
        return rows

    def edit(self, exercise_id: str, **columns) -> None:
        """A content edit as every real writer makes it: the value changes and the row version moves."""
        from psycopg.types.json import Json
        sets = ", ".join(f"{c} = %s" for c in columns)
        values = [Json(v) if (c in JSON_COLUMNS or c in JSONB_COLUMNS) and v is not None else v for c, v in columns.items()]
        self.admin.execute(f"UPDATE exercise_library SET {sets}, version = COALESCE(version, 0) + 1, "
                           "updated_at = clock_timestamp() WHERE exercise_id = %s", [*values, exercise_id])

    def raw_update(self, sql: str, params=()) -> None:
        self.admin.execute(sql, params)

    def identity(self, exercise_id: str) -> tuple[int, int]:
        return self.admin.execute("SELECT id, version FROM exercise_library WHERE exercise_id = %s", [exercise_id]).fetchone()

    def name_of(self, exercise_id: str) -> str:
        return self.admin.execute("SELECT canonical_name FROM exercise_library WHERE exercise_id = %s", [exercise_id]).fetchone()[0]

    def stored_row(self, exercise_id: str) -> dict:
        """The row as the database returns it (so a receipt digest is taken over the stored values)."""
        columns = ", ".join(sorted(EXPORTED_COLUMNS))
        return json.loads(self.admin.execute(
            f"SELECT row_to_json(d)::text FROM (SELECT {columns} FROM exercise_library WHERE exercise_id = %s) d",
            [exercise_id]).fetchone()[0])

    # ---------------------------------------------------------------- receipts, as the backend writer leaves them
    def envelope(self, exercise_id: str, *, audit_id: int = 7001, review_id: str = "web:fixture-review") -> dict:
        row_id, version = self.identity(exercise_id)
        return {"contract": "registry-dose-review-export/1", "audit_id": audit_id, "review_id": review_id,
                "row_id": row_id, "registry_version": version, "source_contract": "registry-metadata-source/3",
                "dose_sha256": dose_digest(self.stored_row(exercise_id))}

    def accept(self, exercise_id: str, *, audit_id: int = 7001, envelope: dict | None = None, **column_over) -> dict:
        """Project a receipt. `envelope`/`column_over` let a test store a row the backend would never write."""
        from psycopg.types.json import Json
        envelope = envelope or self.envelope(exercise_id, audit_id=audit_id)
        columns = {"exercise_id": exercise_id, "row_id": envelope.get("row_id"),
                   "registry_version": envelope.get("registry_version"), "audit_id": envelope.get("audit_id"),
                   "review_id": envelope.get("review_id"), "source_contract": envelope.get("source_contract"),
                   "dose_sha256": envelope.get("dose_sha256"),
                   "dose_review": Json(envelope), **column_over}
        self.admin.execute("DELETE FROM exercise_registry_dose_receipts WHERE exercise_id = %s", [exercise_id])
        self.admin.execute(f"INSERT INTO exercise_registry_dose_receipts ({', '.join(columns)}) "
                           f"VALUES ({', '.join(['%s'] * len(columns))})", list(columns.values()))
        return envelope

    def withdraw(self, exercise_id: str) -> None:
        self.admin.execute("DELETE FROM exercise_registry_dose_receipts WHERE exercise_id = %s", [exercise_id])

    def readonly_role(self, *, receipts: bool, audit_logs: bool = False) -> str:
        """A login role holding only the grants the read-only engine role has. Returns its connection string."""
        from psycopg.conninfo import make_conninfo
        role = "fable_ce_ro_" + uuid.uuid4().hex[:12]
        self.admin.execute(f"CREATE ROLE {role} LOGIN")
        self.roles.append(role)
        self.admin.execute(f"GRANT USAGE ON SCHEMA {self.schema} TO {role}")
        self.admin.execute(f"GRANT SELECT ON exercise_library TO {role}")
        if receipts:
            self.admin.execute(f"GRANT SELECT ON exercise_registry_dose_receipts TO {role}")
        if audit_logs:
            self.admin.execute(f"GRANT SELECT ON audit_logs TO {role}")
        return make_conninfo(PG_URL, user=role, options=f"-c search_path={self.schema}")


class Tap:
    """Calls `hook(event, n)` at exact points of the ENGINE's database traffic.

    events: ("statement", k) after the engine's k-th statement returned (counted over the tap's life),
            ("closed", n) after its n-th connection was closed.
    """

    def __init__(self, engine_url: str, real_connect) -> None:
        self.engine_url, self.real_connect = engine_url, real_connect
        self.statements, self.closed, self.hook, self.sql = 0, 0, None, []

    def connect(self, conninfo="", *args, **kwargs):
        real = self.real_connect(conninfo, *args, **kwargs)
        return _TappedConnection(real, self) if conninfo == self.engine_url else real

    def _fire(self, event: str, n: int) -> None:
        if self.hook:
            self.hook(event, n)


class _TappedCursor:
    def __init__(self, real, tap: Tap) -> None:
        self._real, self._tap = real, tap

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *exc):
        return self._real.__exit__(*exc)

    def execute(self, query, *args, **kwargs):
        result = self._real.execute(query, *args, **kwargs)
        self._tap.statements += 1
        self._tap.sql.append(str(query))
        self._tap._fire("statement", self._tap.statements)
        return self if result is self._real else result

    def __iter__(self):
        return iter(self._real)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _TappedConnection:
    def __init__(self, real, tap: Tap) -> None:
        self._real, self._tap = real, tap

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *exc):
        result = self._real.__exit__(*exc)
        self._tap.closed += 1
        self._tap._fire("closed", self._tap.closed)
        return result

    def cursor(self, *args, **kwargs):
        return _TappedCursor(self._real.cursor(*args, **kwargs), self._tap)

    def execute(self, query, *args, **kwargs):
        cursor = _TappedCursor(self._real.cursor(), self._tap)
        return cursor.execute(query, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


@contextmanager
def tapped(db: Database):
    import psycopg
    from unittest.mock import patch
    tap = Tap(db.url, db._connect)
    with patch.object(psycopg, "connect", tap.connect):
        yield tap


def once(event: str, n: int, action):
    """A hook that runs `action` exactly once, at (event, n)."""
    fired = []

    def hook(seen_event, seen_n):
        if not fired and (seen_event, seen_n) == (event, n):
            fired.append(True)
            action()
    hook.fired = fired
    return hook


def settings(db_or_url, data_dir, **over):
    from uzcure_v4.config import Settings
    url = db_or_url if isinstance(db_or_url, str) else db_or_url.url
    values = {"registry_source": "postgres", "database_url": url, "data_dir": str(data_dir), "openai_api_key": "",
              "job_store": "memory", "registry_sync_interval_s": 0, "registry_snapshot_file": "", **over}
    return Settings(**values)


def boot(db_or_url, data_dir, **over):
    from uzcure_v4.api import App
    return App(settings(db_or_url, data_dir, **over))


def served(app) -> dict:
    """exercise_id -> canonical_name of what the service answers from right now."""
    return {r["exercise_id"]: r["canonical_name"] for r in app.svc.reg.rows}


def in_database(db: Database) -> dict:
    return dict(db.admin.execute("SELECT exercise_id, canonical_name FROM exercise_library "
                                 "WHERE is_active IS TRUE AND approval_status = 'approved'").fetchall())


def sync(app) -> dict:
    """The watcher's own check: reload only when the catalog changed."""
    return app.reload_registry(force=False)


def temp_dir():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
