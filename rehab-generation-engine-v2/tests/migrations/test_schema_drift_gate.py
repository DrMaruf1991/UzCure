"""Schema drift gate -- the bidirectional check that closes findings A and D.

Finding A (fixed in v1015): ``alembic upgrade head`` from empty historically created
fewer tables than the ORM declares; the gap was backfilled at boot by
``app.scripts.create_missing_tables`` (``start.sh``). ``v1015_create_model_only_tables``
gives every such table a real migration, so migrations now create the FULL ORM table
set. Finding D: nothing in CI verified this and a conftest comment falsely claimed
parity -- this gate is that CI check.

On a real Postgres this enforces, in BOTH directions:

  * Forward (ORM -> migrations): ``alembic upgrade head`` creates every ORM table; the
    set of ORM tables migrations do NOT create is empty (``_KNOWN_MODEL_ONLY_TABLES``).
    A new ORM model shipped without a migration fails this -- an A-class regression
    caught at the root.
  * Forward mitigation: ``create_missing_tables`` leaves nothing missing (now a
    defensive no-op for tables; its active job is applying RLS, which is not in
    SQLAlchemy metadata).
  * Inverse (migrations -> ORM): tables created by a migration but with no ORM model
    equal the reviewed set ``_KNOWN_MIGRATION_ONLY_TABLES``. This freezes those tables
    so a blanket ``alembic revision --autogenerate`` cannot silently drop them, and a
    NEW unmodeled table fails CI until it is modeled or added to the set deliberately.

The same two directions are also enforced at COLUMN level (within tables present in
both the ORM and migrations):

  * Forward columns (ORM -> migrations): every ORM column is created by a migration --
    the set of ORM columns no migration creates is empty. A model column shipped
    without a migration fails this (on a freshly migrated database the app would hit a
    missing column).
  * Inverse columns (migrations -> ORM): columns a migration creates but no ORM model
    declares equal the reviewed set ``_KNOWN_MIGRATION_ONLY_COLUMNS`` -- so a blanket
    autogenerate cannot DROP them (for the tenancy ``clinic_id`` columns that would
    break tenant isolation) and a NEW unmodeled column fails CI.

Postgres-only (alembic migrations use PG-specific DDL). Skips cleanly when
``TEST_DATABASE_URL`` is unset or the role lacks CREATE DATABASE.
"""

import importlib.util
import os
import socket
import subprocess
import sys
import uuid
from contextlib import contextmanager
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest
from sqlalchemy import create_engine, inspect, text

# Tables declared as ORM models but created by no Alembic migration. As of v1015
# (v1015_create_model_only_tables) this set is EMPTY: every formerly model-only table
# now has a real migration, so `alembic upgrade head` creates the entire ORM table set.
# If this is ever non-empty again, an ORM model shipped without a migration -- add the
# migration for it (do NOT re-populate this set) so migrations stay authoritative.
_KNOWN_MODEL_ONLY_TABLES: frozenset[str] = frozenset()

# Tables created by Alembic migrations that have NO ORM model. The six v949
# "split rehab_plans" facet tables that used to be frozen here (an abandoned
# "split rehab_plans" refactor -- unread duplicates of rehab_plans) were dropped
# in v1020_drop_dead_split_tables, so this set is now empty: a migration that
# creates a NEW table without an ORM model fails CI until it is modeled or added
# here deliberately.
#
# v1187 (R2 backfill) adds two deliberately unmodeled tables: the restore archive of the plans it
# expired and the open tasks it removed. No application code may read them (every grant is
# revoked; only the migration role owns them); the v1187 downgrade restores from them and drops them.
_KNOWN_MIGRATION_ONLY_TABLES: frozenset[str] = frozenset(
    {"superseded_plan_backfill_archive", "superseded_task_backfill_archive"}
)


def _probe_tcp(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True if a TCP connection to host:port succeeds quickly."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_usable(url: str, timeout: float = 3.0) -> bool:
    """Return True only if this URL can actually be CONNECTED TO.

    An open port is not a usable database. The candidates below carry ASSUMED
    credentials, so a Postgres listening on 5433 with a different password
    satisfies the TCP probe and then fails at connect time -- turning what
    should be a clean skip into a hard error for every test in this module.

    The except clause is deliberately broad rather than OperationalError,
    because the failure that actually escaped here was NOT an OperationalError:
    when libpq reports "password authentication failed" in a non-English locale,
    psycopg2 decodes that message as UTF-8 and raises UnicodeDecodeError. A
    narrow except would let it through and hide the real cause behind a codec
    error.

    Any failure means "not usable", which is all this needs to decide.
    """
    try:
        import psycopg2

        conn = psycopg2.connect(url, connect_timeout=int(timeout))
        conn.close()
        return True
    except Exception:  # noqa: BLE001 - see docstring
        return False


def _with_sslmode_disable(url: str) -> str:
    """Ensure sslmode=disable in the URL (local dev Postgres has no SSL)."""
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    q.setdefault("sslmode", "disable")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


# Conventional LOCAL test-Postgres endpoints, in priority order. 5433 first: the
# documented throwaway container port (POSTGRES_PASSWORD=testpass), chosen to avoid
# clashing with a system Postgres on 5432. Each entry points at the always-present
# "postgres" admin database -- _throwaway_migrated_db swaps in its own throwaway DB
# name, so the gate never reads or writes an existing database.
_LOCAL_PG_CANDIDATES: tuple[tuple[str, int, str, str, str], ...] = (
    ("localhost", 5433, "postgres", "testpass", "postgres"),
    ("localhost", 5432, "postgres", "postgres", "postgres"),
)


def _resolve_pg_test_url() -> str | None:
    """Resolve the Postgres URL the drift gate runs against.

    Precedence:
      1. Explicit TEST_DATABASE_URL -- unchanged behaviour; explicit always wins.
      2. Auto-discover a LOCAL Postgres (the documented throwaway container) by
         probing conventional localhost ports. Only localhost is probed, and the
         gate only ever CREATEs/DROPs its own throwaway databases (see
         _throwaway_migrated_db) -- it never touches an existing database -- so
         auto-discovery is safe and cannot reach production.
      3. None -> the gate skips, exactly as before.

    Set DRIFT_GATE_NO_AUTODISCOVER=1 to force the old skip-when-unset behaviour
    (e.g. to assert the gate is wired into CI with an explicit URL).
    """
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    if os.environ.get("DRIFT_GATE_NO_AUTODISCOVER"):
        return None
    for host, port, user, pw, db in _LOCAL_PG_CANDIDATES:
        # TCP first because it is cheap and rules out most candidates; then a
        # real connect, because the credentials above are assumed rather than
        # known. Both must pass before this URL is offered to the gate.
        if not _probe_tcp(host, port):
            continue
        url = _with_sslmode_disable(f"postgresql://{user}:{pw}@{host}:{port}/{db}")
        if _probe_usable(url):
            return url
    return None


_PG_TEST_URL = _resolve_pg_test_url()
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _orm_table_names() -> set[str]:
    import app.models  # noqa: F401 -- registers every ORM model on Base.metadata
    from app.db.database import Base

    return set(Base.metadata.tables.keys())


def _swap_db_name(url: str, new_db: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + new_db, parts.query, parts.fragment))


def _run(cmd: list[str], db_url: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DATABASE_URL"] = db_url
    env["TEST_DATABASE_URL"] = db_url
    # Model the deployed split-role contract: migrations use the admin URL;
    # v1145 restricts a separate non-bypass API principal, never the superuser.
    from sqlalchemy.engine import make_url
    parsed = make_url(db_url)
    api_role = parsed.database + "_api"
    env["APP_DATABASE_URL"] = parsed.set(username=api_role, password="unused").render_as_string(hide_password=False)
    env["API_DATABASE_CONTEXT_GUARD"] = "true"
    # encoding/errors are explicit on purpose. `text=True` alone decodes with the
    # machine's locale, so on a non-UTF-8 console this raises UnicodeDecodeError
    # before the test can assert anything -- alembic's own revision messages
    # contain non-ASCII (e.g. the em-dash in v1051), and that made this entire
    # gate unrunnable on Windows.
    #
    # errors="replace" is safe here: the assertions read `returncode`, and stdout
    # is used only to build the failure message. A replacement character in a log
    # line cannot change a verdict.
    return subprocess.run(
        cmd,
        cwd=_BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


@contextmanager
def _throwaway_migrated_db():
    """Create a throwaway database, run ``alembic upgrade head``, yield
    ``(db_url, migrated_table_set)``, then drop the database.

    Skips the test if the role cannot CREATE DATABASE.
    """
    admin_url = _swap_db_name(_PG_TEST_URL, "postgres")
    tmp_db = f"drift_gate_{uuid.uuid4().hex[:12]}"
    tmp_url = _swap_db_name(_PG_TEST_URL, tmp_db)
    api_role = tmp_db + "_api"

    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            try:
                conn.execute(text(f'CREATE DATABASE "{tmp_db}"'))
                conn.execute(text(f'CREATE ROLE "{api_role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
            except Exception as exc:  # pragma: no cover - environment dependent
                pytest.skip(f"cannot CREATE DATABASE for drift gate: {exc}")

        up = _run([sys.executable, "-m", "alembic", "upgrade", "head"], tmp_url)
        assert up.returncode == 0, f"alembic upgrade head failed:\n{up.stdout}\n{up.stderr}"

        eng = create_engine(tmp_url)
        try:
            migrated = set(inspect(eng).get_table_names(schema="public")) - {"alembic_version"}
        finally:
            eng.dispose()

        yield tmp_url, migrated
    finally:
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :d AND pid <> pg_backend_pid()"
                ),
                {"d": tmp_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{tmp_db}"'))
            conn.execute(text(f'DROP ROLE IF EXISTS "{api_role}"'))
        admin.dispose()


@pytest.mark.skipif(not _PG_TEST_URL, reason="drift gate requires Postgres (TEST_DATABASE_URL)")
def test_migration_vs_orm_table_drift_is_exactly_the_known_model_only_set():
    with _throwaway_migrated_db() as (tmp_url, migrated):
        # 1) migrations ALONE must create every ORM table (zero forward drift).
        orm = _orm_table_names()
        missing_after_migration = orm - migrated

        assert missing_after_migration == _KNOWN_MODEL_ONLY_TABLES, (
            "Migration-vs-ORM table drift detected. `alembic upgrade head` must create "
            "every ORM table -- migrations are authoritative as of v1015.\n"
            f"  ORM tables with no migration (add a migration for these): "
            f"{sorted(missing_after_migration - _KNOWN_MODEL_ONLY_TABLES)}\n"
            f"  expected-empty known set but now created by a migration (unexpected): "
            f"{sorted(_KNOWN_MODEL_ONLY_TABLES - missing_after_migration)}"
        )

        # 2) create_missing_tables must leave zero missing tables. Post-v1015 migrations
        #    create every table, so this is now a defensive no-op for tables (its active
        #    job is applying RLS); the assertion proves it neither errors nor leaves a gap.
        #    The mitigation is the HOST's boot script (start.sh); the engine does not carry it, so in
        #    v2 alone half 1 (with an empty known set) is the whole table claim, and the assembled
        #    backend, which has the script, runs this half (measured 2026-10-06: "No module named
        #    app.scripts.create_missing_tables" in v2 alone on the migrated schema).
        if importlib.util.find_spec("app.scripts.create_missing_tables") is None:
            assert _KNOWN_MODEL_ONLY_TABLES == frozenset()
            return
        cmt = _run([sys.executable, "-m", "app.scripts.create_missing_tables"], tmp_url)
        assert cmt.returncode == 0, f"create_missing_tables failed:\n{cmt.stdout}\n{cmt.stderr}"

        eng = create_engine(tmp_url)
        try:
            after_mitigation = set(inspect(eng).get_table_names(schema="public")) - {
                "alembic_version"
            }
        finally:
            eng.dispose()

        still_missing = _orm_table_names() - after_mitigation
        assert not still_missing, (
            "create_missing_tables did not create every ORM table; these ORM tables are "
            f"still absent after `alembic upgrade head` + the boot mitigation: "
            f"{sorted(still_missing)}"
        )


@pytest.mark.skipif(not _PG_TEST_URL, reason="drift gate requires Postgres (TEST_DATABASE_URL)")
def test_migration_only_tables_are_exactly_the_known_raw_set():
    """Inverse drift: tables a migration creates but no ORM model declares must equal the
    reviewed raw set -- so a blanket autogenerate cannot drop them and a new unmodeled
    table is caught in CI."""
    with _throwaway_migrated_db() as (_tmp_url, migrated):
        orm = _orm_table_names()
        migration_only = migrated - orm

        assert migration_only == _KNOWN_MIGRATION_ONLY_TABLES, (
            "Inverse schema drift detected. Tables created by a migration but with NO ORM "
            "model must equal the reviewed migration-only set.\n"
            f"  new migration-only tables (give them an ORM model, or add to the known "
            f"set deliberately): {sorted(migration_only - _KNOWN_MIGRATION_ONLY_TABLES)}\n"
            f"  in the known set but no longer migration-only (gained a model -> remove "
            f"from the set): {sorted(_KNOWN_MIGRATION_ONLY_TABLES - migration_only)}"
        )


# Columns present in the migrated schema but declared by no ORM model. 30 of these are
# the multi-tenancy denormalization (clinic_id / active_clinic_id added to ~30 tables by
# v712 / v945 / v946 so Postgres RLS can filter by tenant without a join) -- DB/RLS-
# managed by design, intentionally not on the models. The remaining ~56 are per-feature
# columns the models do not (yet) declare (e.g. rehab_plans review/audit columns,
# universal_assessments scoring columns). All are frozen here so a blanket
# `alembic revision --autogenerate` cannot DROP them -- dropping a clinic_id column would
# break tenant isolation -- and a NEW migration-only column fails CI until it is modeled
# or added here deliberately.
# Recommended follow-up (separate, per-column, needs the intended ORM behavior): decide
# which of the ~56 feature columns to promote onto their models; remove each from this
# set as it is modeled.
_KNOWN_MIGRATION_ONLY_COLUMNS: frozenset[str] = frozenset(
    {
        # ai_audit_logs.clinic_id is NO LONGER migration-only: undeclared, every audit
        # row was written as clinic 1 (v106's server default); the engine's failure
        # audit now names the generation's clinic (2026-10-06).
        "baseline_assessments.clinic_id",
        "caregiver_alerts.clinic_id",
        "caregiver_links.clinic_id",
        "caregiver_observations.clinic_id",
        "compliance_logs.clinic_id",
        "daily_log_history.clinic_id",
        "dpi_assessments.clinic_id",
        # evidence_ledger.clinic_id is NO LONGER migration-only (ledger DD-7/OM-31):
        # v946 left it for new rows to fill at INSERT and the model never declared
        # it, so every engine ledger row was written with clinic_id NULL.
        # llm_usage_logs.clinic_id is NO LONGER migration-only: the model now
        # declares it, so new spend rows carry their tenant. It sat on this list
        # while every usage row in production was written with clinic_id NULL,
        # which made LLM spend attributable to a provider and to nothing else.
        # This list is a record of tolerated drift, so removing an entry is part
        # of fixing the drift, not incidental to it.
        "nurse_visits.clinic_id",
        "outcome_assessments.clinic_id",
        "patient_allergies.clinic_id",
        "patient_analytics_daily.clinic_id",
        "patient_badges.clinic_id",
        "patient_consent_records.clinic_id",
        "patient_education_cards.clinic_id",
        "patient_education_progress.clinic_id",
        "patient_goals.clinic_id",
        "patient_lab_results.clinic_id",
        "patient_learning_stats.clinic_id",
        "patient_vital_signs.clinic_id",
        "plan_expiration.clinic_id",
        "plan_lineage.clinic_id",
        "point_transactions.clinic_id",
        "progress_snapshots.clinic_id",
        # REMOVED 2026-08-21 by v1081: doctors.clinic_id, users.clinic_id and
        # users.active_clinic_id are no longer migration-only because they no
        # longer exist. v712 added them for a "user clinic context" design that
        # was replaced by request-resolved clinic context (domain / X-Clinic-Slug
        # + DoctorClinicMembership); nothing in app/, scripts/ or alembic/ ever
        # read or wrote them, and `active_clinic_id` survives only as a JWT claim.
        #
        # They are not comparable to the entries above: those columns back
        # clinic-scoped RLS POLICIES, which is why the ORM does not need to
        # declare them. users and doctors carry no policy at all -- they sit in
        # the documented-exception list -- so their clinic columns backed
        # nothing, while still making both tables count as tenant-scoped in
        # /health and demanding an exception that claimed an access pattern
        # neither table has.
    }
)


def _orm_tables():
    import app.models  # noqa: F401 -- registers every ORM model on Base.metadata
    from app.db.database import Base

    return Base.metadata.tables


@pytest.mark.skipif(not _PG_TEST_URL, reason="drift gate requires Postgres (TEST_DATABASE_URL)")
def test_column_drift_is_exactly_the_known_migration_only_set():
    """Column-level drift, within tables present in both the ORM and migrations.

    Forward (ORM -> migrations) must be zero: every ORM column is created by a migration,
    so the app never hits a missing column on a freshly migrated database. Inverse
    (migrations -> ORM) must equal the reviewed migration-only set: those columns are
    DB-managed (the clinic_id tenancy denormalization, plus per-feature columns) and are
    frozen so a blanket autogenerate cannot DROP them and a new unmodeled column fails CI.
    """
    with _throwaway_migrated_db() as (tmp_url, migrated_tables):
        orm = _orm_tables()
        eng = create_engine(tmp_url)
        try:
            insp = inspect(eng)
            orm_missing_from_migration: set[str] = set()
            migration_only: set[str] = set()
            for t in sorted(set(orm.keys()) & migrated_tables):
                orm_cols = {c.name for c in orm[t].columns}
                mig_cols = {c["name"] for c in insp.get_columns(t, schema="public")}
                for c in orm_cols - mig_cols:
                    orm_missing_from_migration.add(f"{t}.{c}")
                for c in mig_cols - orm_cols:
                    migration_only.add(f"{t}.{c}")
        finally:
            eng.dispose()

        assert not orm_missing_from_migration, (
            "Forward column drift: these ORM columns are created by no migration, so a "
            "freshly migrated database is missing them and the app fails when it queries "
            f"them. Add a migration for each:\n  {sorted(orm_missing_from_migration)}"
        )

        unexpected = migration_only - _KNOWN_MIGRATION_ONLY_COLUMNS
        gone = _KNOWN_MIGRATION_ONLY_COLUMNS - migration_only
        assert not unexpected and not gone, (
            "Inverse column drift changed. Columns a migration creates but no ORM model "
            "declares must equal the reviewed migration-only set.\n"
            f"  new migration-only columns (model them, or add to the set deliberately): "
            f"{sorted(unexpected)}\n"
            f"  in the set but no longer migration-only (modeled or dropped -> remove from "
            f"the set): {sorted(gone)}"
        )


# Columns the ORM declares nullable=True but the migrated (production) schema makes
# NOT NULL. The app can legitimately insert NULL into an ORM-nullable column, so a
# stricter live column raises a NOT NULL violation the ORM test schema never sees.
# This is the reviewed "always-set in practice, benign" set. The caregiver invite
# column (caregiver_links.caregiver_user_id) was NOT benign — a pending invite has
# no user — and was aligned to the ORM by making the live column nullable (v1024).
_KNOWN_LIVE_STRICTER_NOT_NULL: frozenset = frozenset(
    {
        ("progress_snapshots", "snapshot_date"),
        ("task_schedules", "schedule_type"),
        ("user_sessions", "is_active"),
    }
)


@pytest.mark.skipif(not _PG_TEST_URL, reason="drift gate requires Postgres (TEST_DATABASE_URL)")
def test_orm_nullable_columns_are_nullable_in_migration():
    """A column the ORM declares nullable must not be NOT NULL in the migrated
    (production) schema.

    The app can insert NULL into an ORM-nullable column, so a stricter live column
    raises a NOT NULL violation that passes on the ORM test schema but 500s on a
    freshly migrated database. This is the class that broke the caregiver invite
    path (caregiver_links.caregiver_user_id, fixed in v1024): the invite creates a
    pending link with no caregiver_user_id. Anything still stricter on live must be
    in the reviewed benign set.
    """
    with _throwaway_migrated_db() as (tmp_url, migrated_tables):
        orm = _orm_tables()
        eng = create_engine(tmp_url)
        try:
            insp = inspect(eng)
            offenders = set()
            for t in sorted(set(orm.keys()) & migrated_tables):
                mig = {c["name"]: c for c in insp.get_columns(t, schema="public")}
                for col in orm[t].columns:
                    if col.nullable and col.name in mig and not mig[col.name]["nullable"]:
                        offenders.add((t, col.name))
        finally:
            eng.dispose()

    unexpected = offenders - _KNOWN_LIVE_STRICTER_NOT_NULL
    assert not unexpected, (
        "ORM-nullable columns are NOT NULL in the migrated schema. The app can insert "
        "NULL there, so this 500s on a freshly migrated (production) database while "
        "passing on the ORM test schema. Make the migrated column nullable via a "
        "migration (as v1024 did for caregiver_links.caregiver_user_id) or, if the "
        "column is genuinely always-set, add it to _KNOWN_LIVE_STRICTER_NOT_NULL "
        f"deliberately:\n  {sorted(unexpected)}"
    )


# ── Foreign keys (E4-2 / H2-1.6) ──────────────────────────────────────────────
# The gates above compare tables, columns and nullability, never constraints, so the
# ORM schema the engine tests run on could lack a foreign key the deployed schema
# enforces (or enforce one it lacks) and nothing said so: 42 engine-test seeds
# violated plan_generation_jobs_clinic_id_fkey on the migrated schema while passing
# on the ORM one. Compared here per (table, columns, referenced table, columns), with
# ON DELETE and DEFERRABLE, for every column both sides have.
#
# The ORM declares these and the migrations do not create them (measured 2026-10-05).
# Recorded, not allowed: a NEW one fails; each one added by a migration (or removed
# from the model) must be removed from this set.
_KNOWN_ORM_ONLY_FOREIGN_KEYS: frozenset[tuple[str, str, str, str]] = frozenset(
    {
        ("adverse_events", "exercise_id", "exercise_videos", "id"),
        ("adverse_events", "patient_id", "patients", "id"),
        ("adverse_events", "plan_id", "rehab_plans", "id"),
        ("adverse_events", "reviewed_by_id", "users", "id"),
        ("adverse_events", "task_id", "daily_tasks", "id"),
        ("caregiver_alerts", "patient_id", "patients", "id"),
        ("compliance_logs", "task_id", "daily_tasks", "id"),
        ("doctor_clinic_memberships", "invited_by_user_id", "users", "id"),
        ("doctor_patient", "assigned_by_user_id", "users", "id"),
        ("doctor_patient", "clinic_id", "clinics", "id"),
        ("invite_tokens", "rehab_plan_id", "rehab_plans", "id"),
        ("mdt_chat_messages", "reply_to_message_id", "mdt_chat_messages", "id"),
        ("patient_lab_results", "reviewed_by", "users", "id"),
        ("patient_medications", "entered_by", "users", "id"),
        ("plan_delivery_confirmation", "patient_id", "patients", "id"),
        ("plan_visibility_rules", "locked_by", "users", "id"),
        ("plan_visibility_rules", "patient_id", "patients", "id"),
        ("universal_assessments", "assessed_by", "users", "id"),
    }
)

_ON_DELETE = {"a": "NO ACTION", "r": "RESTRICT", "c": "CASCADE", "n": "SET NULL", "d": "SET DEFAULT"}


def _migrated_foreign_keys(url: str) -> dict:
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            rows = conn.execute(text(
                "SELECT cl.relname, "
                "array_to_string(array(SELECT a.attname FROM unnest(con.conkey) k JOIN pg_attribute a "
                "  ON a.attrelid = con.conrelid AND a.attnum = k ORDER BY a.attname), ','), "
                "rf.relname, "
                "array_to_string(array(SELECT a.attname FROM unnest(con.confkey) k JOIN pg_attribute a "
                "  ON a.attrelid = con.confrelid AND a.attnum = k ORDER BY a.attname), ','), "
                "con.confdeltype, con.condeferrable, con.condeferred "
                "FROM pg_constraint con JOIN pg_class cl ON cl.oid = con.conrelid "
                "JOIN pg_class rf ON rf.oid = con.confrelid "
                "WHERE con.contype = 'f' AND cl.relnamespace = 'public'::regnamespace"
            )).all()
    finally:
        eng.dispose()
    return {
        (t, cols, rt, rcols): (_ON_DELETE[d], bool(deferrable), bool(deferred))
        for t, cols, rt, rcols, d, deferrable, deferred in rows
    }


def _orm_foreign_keys() -> dict:
    out = {}
    for table in _orm_tables().values():
        for fk in table.foreign_key_constraints:
            key = (
                table.name,
                ",".join(sorted(c.name for c in fk.columns)),
                fk.referred_table.name,
                ",".join(sorted(e.column.name for e in fk.elements)),
            )
            out[key] = (
                (fk.ondelete or "NO ACTION").upper(),
                bool(fk.deferrable),
                (fk.initially or "").upper() == "DEFERRED",
            )
    return out


@pytest.mark.skipif(not _PG_TEST_URL, reason="drift gate requires Postgres (TEST_DATABASE_URL)")
def test_foreign_keys_agree_between_the_orm_and_the_migrations():
    with _throwaway_migrated_db() as (tmp_url, migrated_tables):
        migrated = _migrated_foreign_keys(tmp_url)
    orm_tables = _orm_tables()
    orm = _orm_foreign_keys()

    def columns_in_orm(key) -> bool:
        table = orm_tables.get(key[0])
        return table is not None and all(c in table.c for c in key[1].split(","))

    missing_in_orm = sorted(k for k in set(migrated) - set(orm) if columns_in_orm(k))
    orm_only = set(orm) - set(migrated)
    differing = sorted(
        (k, orm[k], migrated[k]) for k in set(orm) & set(migrated) if orm[k] != migrated[k]
    )
    assert not missing_in_orm, (
        "the migrated schema enforces foreign keys the ORM does not declare (the ORM test "
        f"schema then accepts rows production refuses): {missing_in_orm}"
    )
    assert not differing, (
        "ON DELETE / DEFERRABLE differ between the ORM and the migrations (orm, migrated): "
        f"{differing}"
    )
    assert orm_only - _KNOWN_ORM_ONLY_FOREIGN_KEYS == set(), (
        f"new ORM-only foreign keys: {sorted(orm_only - _KNOWN_ORM_ONLY_FOREIGN_KEYS)}"
    )
    assert _KNOWN_ORM_ONLY_FOREIGN_KEYS - orm_only == set(), (
        "now created by a migration; remove from the record: "
        f"{sorted(_KNOWN_ORM_ONLY_FOREIGN_KEYS - orm_only)}"
    )
