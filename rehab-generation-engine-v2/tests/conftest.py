"""
Pytest configuration and fixtures.
"""

import pytest
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

# Ensure `app` package is importable when pytest is run from backend directory.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _is_forbidden_test_db(url: str) -> bool:
    """True if ``url`` must NOT be used as TEST_DATABASE_URL.

    The test harness TRUNCATES tables between tests, so pointing it at a real
    database destroys data. The prior denylist only matched ``myrehab_dev`` /
    ``/prod`` substrings — and MISSED the actual production DB, whose name is
    ``myrehab`` (host ``myrehab-pg.postgres.database.azure.com``): neither
    substring is present, so the guard let it through. Root-cause fix: fail
    CLOSED by REQUIRING a dedicated test DB (name contains ``test``) and
    explicitly refusing the known prod/dev hosts and prod DB name. CI's
    ``myrehab_test`` on localhost passes; the prod URL is refused.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    dbname = (parsed.path or "").lstrip("/").lower()

    # Known managed prod/dev hosts must never be a test target.
    if host.endswith(".postgres.database.azure.com"):
        return True
    # The production database name, and the legacy dev/prod markers.
    if dbname in {"myrehab", "prod"} or "myrehab_dev" in url or "/prod" in url:
        return True
    # Explicitly refuse staging/live/prod targets by NAME or HOST. The
    # fail-closed rule below already catches most of these, but a database
    # honestly named e.g. "staging_test" would otherwise slip through, and
    # staging holds real-shaped clinical data that a truncating harness must
    # never touch.
    marked = ("staging", "stage", "prod", "production", "live")
    if any(m in dbname for m in marked) or any(m in host for m in marked):
        return True
    # Fail closed: a dedicated test DB must self-identify as one.
    if "test" not in dbname:
        return True
    return False


def assert_safe_destructive_target(engine) -> None:
    """Refuse a destructive schema operation against anything but a test DB.

    DEFENCE IN DEPTH. `_is_forbidden_test_db` runs ONCE at import, far from the
    `drop_all` it protects. This assertion sits immediately beside the
    destructive call, so the target is re-validated from the ENGINE'S OWN URL at
    the moment of truth — closing the window where anything (a stray
    APP_DATABASE_URL, a rebound engine, a future refactor) could point the engine
    somewhere else after the import-time check passed.

    Raises RuntimeError rather than returning a bool: this must never be
    accidentally used in a boolean context and silently pass.
    """
    url = str(getattr(engine, "url", "") or "")
    if url.startswith("sqlite"):
        return  # in-memory/file SQLite is disposable by construction
    if _is_forbidden_test_db(url):
        raise RuntimeError(
            "REFUSING a destructive schema operation (drop_all) against "
            f"{urlparse(url).hostname}/{(urlparse(url).path or '').lstrip('/')} — "
            "this is not a dedicated test database."
        )


# Set test environment — setdefault so real env vars are not overridden.
# Boss directive enforces "no defaults for secrets" in application code, so
# tests must explicitly set every required secret here. These values are
# ONLY for the pytest process and never reach production.
# Never read the developer's .env inside the test process (RC-40).
#
# app/core/config.py opens that file through TWO channels -- `load_dotenv()` at
# module scope and `env_file` in `model_config` -- and `reload(app.core.config)`
# re-runs the first one. That repopulates os.environ AFTER a test has done
# `patch.dict(os.environ, ..., clear=True)`, so config tests silently inherited
# whatever the developer happened to have in .env: ten tests in tests/unit
# failed locally with DEBUG=true / COOKIE_SECURE=false while passing in CI,
# where no .env exists (verified 2026-08-31).
#
# Setting this to "" disables both channels, so the suite reads only what is
# set below and behaves identically on every machine and in CI. Explicit
# assignment, not setdefault: hermetic tests are not a developer preference.
# Every secret the app requires is provided explicitly in this file.
os.environ["MYREHAB_ENV_FILE"] = ""

os.environ.setdefault("ENVIRONMENT", "test")
# S1/ENV-1: every process declares its class; the harness is "test" (not a real
# deployment). A test of real-deployment behaviour sets DEPLOYMENT_CLASS itself.
os.environ.setdefault("DEPLOYMENT_CLASS", "test")
# Explicit isolated-test capacities, never application/deployment defaults.
os.environ.setdefault("PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT", "1024")
os.environ.setdefault("PLAN_GENERATION_ADMISSION_CLINIC_LIMIT", "256")
os.environ.setdefault("PLAN_GENERATION_ADMISSION_RETRY_AFTER_SECONDS", "1")
# Force rate limit off in tests. Use explicit overwrite (not setdefault) so a
# stray RATE_LIMIT_ENABLED= or empty value loaded from .env cannot re-enable
# the limiter inside the test process.
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["DISABLE_RATE_LIMIT"] = "1"
# The o200k_base vocabulary every token count reads (context_estimator.count_tokens, the static-prefix and
# language-ratio measurements) is committed: data/tiktoken-cache/<sha1 of its URL>, the name tiktoken looks
# up, and tiktoken itself refuses bytes whose sha256 is not o200k_base's (446a9538...1a2d). Without this the
# suite read whatever cache the machine had: Windows passed on a %TEMP%\data-gym-cache copy from 2026-09-30,
# the Linux image (its baked /app/.tiktoken hidden by the /app mount) tried the network, the offline guard
# refused it, and count_tokens silently fell back to its character ratio (uz narrative ratio 1.049, not 1.41).
# Explicit assignment, not setdefault: a developer's TIKTOKEN_CACHE_DIR may not change what the tests measure.
os.environ["TIKTOKEN_CACHE_DIR"] = str(BACKEND_DIR / "data" / "tiktoken-cache")
# Effectively disable the outbound NCBI rate limiter in tests — NCBI HTTP is
# always mocked, so real throttling only adds wall-clock. A test that exercises
# the limiter itself constructs NcbiRateLimiter directly or clears this.
os.environ.setdefault("NCBI_MAX_REQUESTS_PER_SECOND", "100000")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
# ── Postgres harness opt-in ────────────────────────────────────────────────
# Set TEST_DATABASE_URL to a DEDICATED test database (NEVER dev/prod) to run the
# suite against real Postgres — matching production for JSONB columns, Fernet
# encryption round-trips, and real concurrency. This MUST be applied before any
# `app` import so the module-global engine / SessionLocal / db_in_thread all
# bind to it (no per-test override needed). Unset → fast in-memory SQLite below.
PG_TEST_URL = os.environ.get("TEST_DATABASE_URL")
# THE RUNTIME ROLE THE PERMISSION TESTS IMPERSONATE, DECLARED ONCE (R3, 2026-10-16).
# Two tests read it: one with a default (`myrehab_app`, the role the gate runner
# creates NOSUPERUSER/NOBYPASSRLS) and one without, so the full gate on
# 7678ae66 ended raw exit 1 on a KeyError in test_immutable_fixture_cleanup
# while every other test passed. The harness declares it here; a runner that
# names another role exports the variable before pytest starts.
SOURCE_PERMISSION_TEST_ROLE = os.environ.setdefault("SOURCE_PERMISSION_TEST_ROLE", "myrehab_app")
if PG_TEST_URL:
    if _is_forbidden_test_db(PG_TEST_URL):
        raise RuntimeError(
            "TEST_DATABASE_URL points at a dev/prod database — refuse to run "
            "the (truncating) test harness against it. Use a dedicated test DB "
            "whose name contains 'test' (e.g. myrehab_test)."
        )
    os.environ["DATABASE_URL"] = PG_TEST_URL
    # Pin the least-privilege runtime engine to the SAME test DB. Without this,
    # an APP_DATABASE_URL from the developer's .env (exported by config.py's
    # load_dotenv) silently binds SessionLocal to the dev/prod database while
    # the truncate fixture cleans the test one — tests then write outside the
    # harness.
    os.environ["APP_DATABASE_URL"] = PG_TEST_URL
else:
    # No dedicated test DB requested → FORCE the local SQLite test DB. This is an
    # explicit OVERWRITE (previously `setdefault`, which was a no-op): an
    # inherited DATABASE_URL — e.g. a dev/prod Azure URL from the container env or
    # a loaded .env — must NEVER become the test target, because this harness
    # TRUNCATES tables between tests. The old setdefault silently ran the entire
    # suite against the inherited (unreachable/prod) DB — hanging locally and,
    # against a reachable prod, mutating it.
    os.environ["DATABASE_URL"] = "sqlite:///test_myrehab.db"
    # Also blank APP_DATABASE_URL so a developer .env can't attach the runtime
    # engine (SessionLocal) to a real database behind the fast SQLite suite's back.
    os.environ["APP_DATABASE_URL"] = ""
    # Start every SQLite test session from a FRESH file so the schema always
    # matches the CURRENT ORM models. Rationale (root-cause, prevents recurrence):
    # the per-test setup uses Base.metadata.create_all, which only CREATES missing
    # tables — it NEVER ALTERs an existing one. So a test_myrehab.db left by an
    # EARLIER run (built against older models) keeps its stale columns, and a
    # newly-added model column (e.g. patient_vital_signs.blood_glucose) is silently
    # absent — inserts then fail with "no such column" even though the code and
    # migrations are correct. CI never hit this (fresh runner each build); only
    # repeated LOCAL runs did. Deleting the file (+ its WAL/SHM sidecars) here, once
    # per session before any engine is created, makes local runs deterministically
    # match CI and removes the drift class entirely. Postgres runs are unaffected
    # (this branch is skipped when TEST_DATABASE_URL is set).
    for _stale_db in (
        "test_myrehab.db",
        "test_myrehab.db-wal",
        "test_myrehab.db-shm",
    ):
        try:
            os.remove(_stale_db)
        except FileNotFoundError:
            pass
        except OSError as exc:
            # The file exists and will not go away. Do NOT continue: the whole
            # point of this block is that create_all never ALTERs, so a
            # surviving stale file produces "no such column" failures that look
            # like code bugs.
            #
            # Raised as a clear message rather than left as the raw OSError,
            # whose text libc renders in the OS locale -- on a non-English
            # Windows that arrives as undecodable bytes, so the one line telling
            # you what went wrong is the one line you cannot read.
            raise RuntimeError(
                f"cannot remove stale SQLite test database {_stale_db!r}: the file is "
                "locked. Another pytest process is almost certainly still running "
                "(or a DB viewer has it open). Close it and re-run; continuing would "
                "silently reuse a schema built from older models."
            ) from exc
# Fernet key generated once for tests (valid 32-byte url-safe base64).
# Regenerate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
os.environ.setdefault(
    "ENCRYPTION_KEY_V1",
    "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=",
)
os.environ.setdefault(
    "BLIND_INDEX_KEY_V1",
    "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=",
)
os.environ.setdefault(
    "MYREHAB_SIGNING_KEY_V1",
    "test-only-signing-key-not-for-production-use!!!",
)
os.environ.setdefault("CRON_SECRET", "test-cron-secret-not-for-production-use")
# Plan artifact HMAC key (audit R8). Set suite-wide so tests that build a
# staging/production Settings pass the boot guard and every test exercises the
# keyed signature path that real deployments use.
os.environ.setdefault("ARTIFACT_SIGNING_KEY", "test-only-artifact-signing-key-not-for-production")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder-not-used-in-mocks")

# THE TEST SUITE MUST NOT BE ABLE TO SPEND MONEY.
#
# Every provider key was read with `setdefault`, so a REAL key present in the
# developer's shell survived untouched into the run. The database is fail-closed
# in this file and the paid providers were not, which is backwards: a test that
# reaches Postgres by accident costs nothing, and one that reaches a frontier
# model by accident bills a clinical-scale prompt and, worse, makes a green run
# depend on an external service.
#
# A key that is already a placeholder is left alone, and a key that is ABSENT
# stays absent -- the "no provider configured" paths are real behaviour under
# test and must keep being reachable. Only a genuine-looking key is neutralised,
# and loudly, so nobody debugs a mysterious auth error for ten minutes.
for _provider_key in (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
):
    _value = os.environ.get(_provider_key)
    if _value and not any(m in _value.lower() for m in ("test", "placeholder", "fake", "dummy")):
        os.environ[_provider_key] = f"{_provider_key.lower()}-test-placeholder-not-a-real-key"
        print(
            f"conftest: neutralised a real-looking {_provider_key} for this test run "
            "(tests must never make a paid provider call)",
        )
# Plan-generation v2 settings are intentionally fail-loud in app code; tests
# provide an explicit non-secret model name so isolated test order is stable.
os.environ.setdefault("PLAN_V2_MODEL", "claude-sonnet-4-6")
# Every enqueue loads the clinical policy (P1-T13, D1). ENVIRONMENT=test accepts
# an unsigned bundle, so the suite carries the repository's draft rather than
# depending on a developer's .env. A test of the refusal sets it to "" itself.
os.environ.setdefault(
    "PLAN_V3_POLICY_BUNDLE",
    (BACKEND_DIR / "policy_bundles" / "uzcure-rehab-policy-2026-09-05-draft.json").read_text(
        encoding="utf-8"
    ),
)


@pytest.fixture(scope="session")
def test_db():
    """Provide test database session."""
    db_url = os.environ.get("DATABASE_URL", "sqlite:///test_myrehab.db")
    if not os.environ.get("DATABASE_URL"):
        os.environ["DATABASE_URL"] = db_url
    try:
        from app.db.database import SessionLocal

        db = SessionLocal()
        yield db
        db.close()
    except Exception:
        yield None


# ── Postgres harness fixtures (active only when TEST_DATABASE_URL is set) ────
# The alembic chain cannot build from empty (the project historically created
# several tables via Base.metadata.create_all + "catchup" migrations — see
# v700/v709), so the schema is built from the ORM models (the source of truth
# for what the app reads) rather than `alembic upgrade head`. Per-test isolation
# is TRUNCATE, not transaction rollback: this app uses db_in_thread (cross-thread
# sessions) and direct SessionLocal() commits that a savepoint-rollback fixture
# cannot undo.


def _pg_all_tables(engine):
    from sqlalchemy import text

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                "AND tablename <> 'alembic_version'"
            )
        ).fetchall()
    return [r[0] for r in rows]


def _pg_nonempty_tables(engine):
    """Return only the tables that currently hold at least one row.

    The per-test truncate ran ``TRUNCATE <~150 tables> RESTART IDENTITY CASCADE``
    after EVERY test, autouse. TRUNCATE takes an ACCESS EXCLUSIVE lock and rewrites
    each relation file even when the table is empty, so on a slow disk this cost
    ~1s+ per test — paid by every pure domain/unit test that never wrote a row
    (~40s of dead time for a 23-case file, which read as a shutdown "hang").

    A test that wrote nothing needs no truncate. We detect the exact non-empty set
    with a single round-trip of ``EXISTS`` probes (LIMIT-1 short-circuit, exact —
    NOT the unreliable pg_class.reltuples estimate), so correctness is unchanged:
    every table with rows is still truncated + identity-reset. Empty tables are
    skipped (truncating an already-empty table is a data no-op, and an untouched
    table's sequence is already at its start value)."""
    from sqlalchemy import text

    tables = _pg_all_tables(engine)
    if not tables:
        return []
    # One query returns each table name iff it has a row. Identifiers come from
    # pg_tables (the app's own tables) — safe to inline.
    probe = " UNION ALL ".join(
        f"SELECT '{t}' AS t WHERE EXISTS (SELECT 1 FROM \"{t}\")" for t in tables
    )
    with engine.connect() as conn:
        rows = conn.execute(text(probe)).fetchall()
    return [r[0] for r in rows]


@pytest.fixture(scope="session", autouse=True)
def _sqlite_full_schema():
    """SQLite runs start with every table the ORM can render on SQLite (V2-T7/T8 root).

    Tests created only the tables they listed. Engine code they exercise also reads or writes other tables
    (a Patient's eager relationships, completion notices), so a test passed in the full run, after some
    earlier test had created them, and failed alone ("no such table: clinics" / "notifications"): the
    suite's verdict depended on test order. The session fixture builds the whole renderable schema once
    on the fresh SQLite file; PostgreSQL-only column types are rendered portably on copies
    (tests/fixture_schema.create_sqlite_model_schema), independent of test order.
    PostgreSQL runs build their schema in _pg_build_schema below.
    """
    if PG_TEST_URL:
        yield
        return
    from app.db.database import engine
    from tests.fixture_schema import create_sqlite_model_schema

    # Portable copies of the whole model graph (RC-019b): which tables exist no
    # longer depends on whether a module with a global compile hook was collected.
    rejected = create_sqlite_model_schema(engine)
    # A model table SQLite refuses would otherwise be missing silently.
    assert rejected == [], f"model tables SQLite could not create: {rejected}"
    yield


def _pg_fixture_truncate(engine, tables):
    """Clean an explicitly disposable DB without weakening feature-time guards.

    TRUNCATE CASCADE reaches immutable child tables even when empty. Only the
    isolated fixture-control superuser may suspend their statement guard, in
    the same transaction as cleanup and restoration. Feature tests and runtime
    principals always execute with the production guard enabled.
    """
    from sqlalchemy import text

    assert_safe_destructive_target(engine)
    if not tables:
        return
    quoted = ", ".join(engine.dialect.identifier_preparer.quote(t) for t in tables)
    with engine.begin() as conn:
        if conn.execute(text("SELECT current_database()")).scalar_one() != engine.url.database:
            raise RuntimeError("Fixture cleanup database identity differs from its verified target")
        guard = conn.execute(text("""SELECT t.tgenabled FROM pg_trigger t
            JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname='managed_media_objects'
              AND t.tgname='managed_media_no_truncate' AND NOT t.tgisinternal""")).scalar_one_or_none()
        if guard is not None:
            if not conn.execute(text(
                "SELECT rolsuper FROM pg_roles WHERE rolname=current_user"
            )).scalar_one():
                raise RuntimeError("Isolated fixture-control role required for immutable cleanup")
            if guard != "O":
                raise RuntimeError("Fixture cleanup requires the immutable guard enabled")
            conn.execute(text("ALTER TABLE public.managed_media_objects DISABLE TRIGGER managed_media_no_truncate"))
        conn.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))
        if guard is not None:
            conn.execute(text("ALTER TABLE public.managed_media_objects ENABLE TRIGGER managed_media_no_truncate"))
        # On any SQL failure the transaction rolls back both cleanup and guard
        # suspension. Never run a restoration statement in an aborted transaction.


@pytest.fixture(scope="session", autouse=True)
def _pg_build_schema():
    if not PG_TEST_URL:
        yield
        return
    # Every model into Base.metadata. The engine has no app.main (the host app); alembic/env.py registers
    # models the same way.
    import app.models  # noqa: F401
    from app.db.database import Base, engine

    if os.environ.get("TEST_SCHEMA_SOURCE") == "migrated":
        # THE REAL SCHEMA. The database was built beforehand with
        # `alembic upgrade head` from empty (the chain does build; fin-E4 H1),
        # which is what staging runs: DATE medication bounds (DD-1), live FKs,
        # the one-current-plan index, triggers. Never drop/create it from the
        # ORM; start from empty rows exactly as the ORM path does.
        from sqlalchemy import text as _text

        from app.db.generation_admission import configure_generation_admission

        assert_safe_destructive_target(engine)
        with engine.connect() as _conn:
            _version = _conn.execute(_text("SELECT version_num FROM alembic_version")).scalar_one()
        _tables = _pg_nonempty_tables(engine)
        if _tables:
            _pg_fixture_truncate(engine, _tables)
        with engine.begin() as _conn:
            configure_generation_admission(
                _conn,
                global_limit=int(os.environ["PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT"]),
                clinic_limit=int(os.environ["PLAN_GENERATION_ADMISSION_CLINIC_LIMIT"]),
            )
        print("TEST_SCHEMA_SOURCE=migrated:", _version)
        _SCHEMA_GUARD["baseline"] = _public_schema_snapshot(engine)
        yield
        return

    from app.db.rls import (
        apply_patient_scoped_rls_policies,
        apply_recipient_scoped_rls_policies,
        apply_rls_policies,
        drop_all_rls_policies,
    )

    # drop_all has no knowledge of RLS policies; the Stage-3 patient-scoped
    # policies reference `patients` from tables with no FK to it, so a second
    # pytest session inheriting this schema (test-postgres runs two invocations
    # against the same service) would fail to DROP TABLE patients unless the
    # policies are dropped first.
    # Re-validate the ACTUAL engine target at the moment of destruction (D-05).
    assert_safe_destructive_target(engine)
    drop_all_rls_policies(engine)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    from app.db.generation_admission import install_generation_admission, configure_generation_admission
    with engine.begin() as connection:
        install_generation_admission(connection)
        configure_generation_admission(connection,
            global_limit=int(os.environ["PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT"]),
            clinic_limit=int(os.environ["PLAN_GENERATION_ADMISSION_CLINIC_LIMIT"]))
    # Apply RLS policies (idempotent, Postgres-only) so row-level security behaves
    # in tests as it does in production. NOTE: create_all above builds the ORM's
    # full table set, which is NOT identical to what `alembic upgrade head`
    # produces -- production closes that gap at boot with `create_missing_tables`,
    # and tests/migrations/test_schema_drift_gate.py is the guard that freezes the
    # known delta. Do not read this as schema parity.
    apply_rls_policies(engine)
    apply_patient_scoped_rls_policies(engine)
    apply_recipient_scoped_rls_policies(engine)
    yield


# ── The migrated schema is shared and must stay exactly as migrated ─────────
# Under TEST_SCHEMA_SOURCE=migrated every test runs on the schema `alembic
# upgrade head` built. A test that drops, recreates or re-policies a public table
# changes that schema for every test after it: those then fail for reasons that
# are not theirs (NotNullViolation on a column whose server default vanished) or
# pass on a schema staging does not have. Tests that need stand-in tables use a
# throwaway database (`pg_scratch_database` below). This guard proves it: the
# public schema is measured at session start and after every module, and the
# first module after which it differs is reported as an error, with the change.
_SCHEMA_GUARD: dict = {"baseline": None, "changed_by": []}

_SCHEMA_SNAPSHOT_SQL = {
    "relations": """
        SELECT c.relname, c.relkind::text, c.relrowsecurity::text, c.relforcerowsecurity::text
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind IN ('r','p','v','m','i','S')
    """,
    "columns": """
        SELECT table_name, column_name, data_type, coalesce(column_default, ''), is_nullable
          FROM information_schema.columns WHERE table_schema = 'public'
    """,
    "constraints": """
        SELECT cl.relname, co.conname, co.contype::text, pg_get_constraintdef(co.oid)
          FROM pg_constraint co JOIN pg_class cl ON cl.oid = co.conrelid
          JOIN pg_namespace n ON n.oid = cl.relnamespace
         WHERE n.nspname = 'public'
    """,
    "policies": """
        SELECT tablename, policyname, permissive, cmd, roles::text,
               coalesce(qual, ''), coalesce(with_check, '')
          FROM pg_policies WHERE schemaname = 'public'
    """,
}


def _public_schema_snapshot(engine) -> dict[str, frozenset]:
    from sqlalchemy import text

    with engine.connect() as conn:
        return {
            name: frozenset(tuple(row) for row in conn.execute(text(sql)))
            for name, sql in _SCHEMA_SNAPSHOT_SQL.items()
        }


def _schema_change_report(before: dict, after: dict, *, limit: int = 12) -> str:
    lines = []
    for name in _SCHEMA_SNAPSHOT_SQL:
        removed, added = sorted(before[name] - after[name]), sorted(after[name] - before[name])
        if name == "relations":
            gone = {r[0] for r in removed} - {r[0] for r in added}
            new = {r[0] for r in added} - {r[0] for r in removed}
            if new:
                lines.append(f"  relations added and not removed: {sorted(new)[:limit]}")
            if gone:
                lines.append(f"  relations removed: {sorted(gone)[:limit]}")
        for label, rows in (("removed", removed), ("added", added)):
            if rows:
                lines.append(f"  {name} {label} ({len(rows)}): {rows[:limit]}")
    return "\n".join(lines)


@pytest.fixture(scope="module", autouse=True)
def _migrated_schema_is_unchanged_by_this_module(request):
    yield
    if os.environ.get("TEST_SCHEMA_SOURCE") != "migrated" or _SCHEMA_GUARD["baseline"] is None:
        return
    from sqlalchemy.engine import Engine

    from app.db.database import engine

    if not isinstance(engine, Engine):
        return
    before = _SCHEMA_GUARD["baseline"]
    after = _public_schema_snapshot(engine)
    if after == before:
        return
    # Re-baseline so a later module is reported only for its own change.
    _SCHEMA_GUARD["baseline"] = after
    module = request.node.nodeid
    report = _schema_change_report(before, after)
    _SCHEMA_GUARD["changed_by"].append((module, report))
    pytest.fail(
        f"the migrated public schema changed during {module}; every later test runs on a "
        f"schema that is not the migrated one:\n{report}",
        pytrace=False,
    )


def pytest_terminal_summary(terminalreporter):
    changed = _SCHEMA_GUARD["changed_by"]
    if os.environ.get("TEST_SCHEMA_SOURCE") != "migrated":
        return
    if not changed:
        terminalreporter.write_line("migrated-schema guard: public schema unchanged by every module")
        return
    terminalreporter.write_line(
        f"migrated-schema guard: CHANGED; first by {changed[0][0]} ({len(changed)} module(s))"
    )
    for module, report in changed:
        terminalreporter.write_line(f"- {module}\n{report}")


def pytest_sessionfinish(session, exitstatus):
    if _SCHEMA_GUARD["changed_by"] and session.exitstatus == 0:
        session.exitstatus = 1


@pytest.fixture(scope="module")
def pg_scratch_database(request):
    """A throwaway PostgreSQL database for one module; its URL (same credentials).

    For tests that need stand-in tables under the real names (the RLS policy
    installers read fixed table lists) or that install policies of their own:
    they build and break whatever they like there, and the shared migrated
    database is never touched. Dropped (WITH FORCE) when the module ends.
    """
    if not PG_TEST_URL:
        pytest.skip("needs TEST_DATABASE_URL (PostgreSQL)")
    from sqlalchemy import create_engine, pool, text
    from sqlalchemy.engine import make_url

    base = make_url(PG_TEST_URL)
    leaf = request.module.__name__.rsplit(".", 1)[-1].lower()
    name = f"{base.database}_scratch_{leaf}"[:63]
    admin = create_engine(PG_TEST_URL, poolclass=pool.NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield base.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(autouse=True)
def _pg_truncate_between_tests():
    yield
    if not PG_TEST_URL:
        return
    from sqlalchemy.engine import Engine
    from app.db.database import engine

    # A test that monkeypatches database.engine to a fake for its own body
    # (test_pool_status_single_pool.py, test_seed_boot_lock.py, e.g.) has not
    # necessarily reverted it yet: monkeypatch's own teardown runs after this
    # fixture's (pytest orders this fixture ahead of monkeypatch here because
    # another autouse fixture, _each_test_starts_with_a_reachable_database,
    # depends on monkeypatch and is itself ordered ahead of this one). Such a
    # test never wrote through the real engine, so there is nothing of its to
    # truncate — skip rather than crash the whole run on a stale fake.
    if not isinstance(engine, Engine):
        return

    # Only truncate tables that actually hold rows — a test that wrote nothing
    # needs no cleanup. CASCADE still pulls in any FK-referencing table, so the
    # post-condition (every written row gone, identities reset) is identical to
    # truncating the whole set, just without the per-empty-table lock+rewrite cost.
    tables = _pg_nonempty_tables(engine)
    if not tables:
        return
    _pg_fixture_truncate(engine, tables)


@pytest.fixture(autouse=True)
def _each_test_starts_with_no_tenant_bound():
    """Every test starts with no tenant, as every production request does.

    ``get_db`` clears these context vars in its ``finally``
    (app/db/database.py:419-433). A test that calls a dependency such as
    ``get_current_clinic_id`` directly has no such teardown; the clinic it bound
    (22, tests/api/test_auth_session_context_http.py) leaked into
    test_worker_binds_the_tenant_to_its_own_session in full-suite order.
    """
    from app.db.rls_session import (
        set_bypass_rls,
        set_current_clinic,
        set_current_user,
        set_web_scope,
    )

    set_current_clinic(None)
    set_current_user(None)
    set_bypass_rls(False)
    # get_db's finally also clears web_scope (database.py:433); without it a
    # test that sets it directly and forgets to reset (the same failure shape
    # Step 11 diagnosed for set_current_clinic) has no safety net.
    set_web_scope(False)
    yield


@pytest.fixture(autouse=True)
def _app_config_keeps_its_objects_across_tests():
    """A reload of app.core.config, or a cleared settings cache, ends with the test.

    `reload(app.core.config)` (three config test files do it) rebinds
    `settings`, `get_settings` and `Settings` to NEW objects, and every module
    that imported one of them earlier keeps the OLD one. Reloading again to
    "restore" only mints a third set. In full-suite order
    test_enqueue_rejects_unknown_patient_truthfully.py imports llm_factory,
    test_env_file_is_hermetic.py then reloads, and
    test_fixture_mode_runs_the_candidate_offline.py's
    `monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", True)` lands on an
    object llm_factory's `get_settings()` never returns: it went to the
    database for provider rows instead. Putting the original names back heals
    every early binding at once. `get_settings.cache_clear()` splits the same
    pair from the other side, so it fails here, at the test that did it.
    """
    import app.core.config as cfg

    namespace = dict(vars(cfg))
    yield
    vars(cfg).update(namespace)
    assert cfg.get_settings() is cfg.settings, (
        "this test left get_settings() returning a different object from "
        "app.core.config.settings (a get_settings.cache_clear()?); patch the "
        "live settings object with monkeypatch instead"
    )


@pytest.fixture(autouse=True)
def _alembic_op_keeps_its_proxy_functions():
    """No test may leave alembic's shared `op` module rebound.

    A migration file does `from alembic import op`, so `migration.op` in a
    test is the process-wide `alembic.op` module. Seven migration tests once
    assigned `migration.op.get_bind = lambda: conn`: that replaced alembic's
    proxy function for the rest of the session, and in full-suite order the
    v1194 test's `Operations.context(...)` returned another test's closed
    connection ("This Connection is closed"). Bind a fresh migration module
    with `migration.op = Operations(MigrationContext.configure(conn))`, or run
    it inside `Operations.context(...)`. A rebinding is undone here and fails
    at the test that made it.
    """
    import alembic.op as op

    functions = {k: v for k, v in vars(op).items() if callable(v) and not k.startswith("_")}
    yield
    changed = sorted(k for k, v in functions.items() if vars(op).get(k) is not v)
    vars(op).update(functions)
    assert not changed, f"this test rebound alembic.op functions {changed}; bind the migration module's own op instead"


@pytest.fixture(autouse=True)
def _each_test_starts_with_a_reachable_database(monkeypatch):
    """The worker's memory of database trouble is per process, as in production.

    A test that fails a heartbeat, a poll or a sweep leaves `_LAST_DB_FAILURE_AT`
    set, and the orphan sweep then waits out a full staleness window (180 s)
    in every later test; a crashed row sits out its idle interval likewise.
    Each test runs as a long-lived process that has seen the database. The
    worker is not imported here: a test that never loads it has nothing to reset.

    The outage retry's delays are zeroed, its attempts kept. An SQLite
    OperationalError carries no SQLSTATE, so it reads as an outage, and would
    otherwise wait out the real minute before failing.
    """
    from app.core import db_retry

    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0.0,) * len(db_retry._OUTAGE_DELAYS_S))
    worker = sys.modules.get("app.features.plan_generation.jobs.worker")
    if worker is not None:
        worker._LAST_DB_FAILURE_AT = None
        worker._LAST_CRASH_TRACEBACK_AT = None
        worker._CRASHED_UNTIL.clear()
        worker._DB_ERROR_CRASHES = 0
    yield


@pytest.fixture(autouse=True)
def _encryptor_is_rebuilt_per_test():
    """Never let one test's encryption key leak into the next.

    `app.core.encryption` caches the FieldEncryption instance in a module
    global, keyed on nothing. Several tests monkeypatch ENCRYPTION_KEY_V1 —
    the rotation tests deliberately, others incidentally — and monkeypatch
    restores the ENVIRONMENT VARIABLE while the built instance keeps the
    throwaway key for the rest of the session.

    That is not a theoretical leak. It made
    tests/migrations/test_v1060_diagnosis_encryption.py fail with
    `cryptography.fernet.InvalidToken` in the full run and pass in isolation:
    the migration encrypted with the key its own throwaway database was set up
    with and decrypted with a rotation test's key from half an hour earlier.
    A failure that distant from its cause is the kind nobody ever chases.

    Resetting is a single assignment and the next call rebuilds lazily, so the
    cost is one Fernet construction in the tests that use encryption at all.
    """
    from app.core.encryption import reset_encryptor

    reset_encryptor()
    yield
    reset_encryptor()


# ── ZERO-WASTE NETWORK GUARD (owner rule, 2026-10-04) ───────────────────────
# A test may talk to loopback services it starts (local servers, a disposable
# PostgreSQL on localhost). Any other outbound connection — a model provider,
# PubMed, a CDN — fails the test immediately instead of spending budget or
# depending on the internet. Disposable databases reached by service name on a
# private test network are allowed through TEST_NETWORK_ALLOW (comma list).
import ipaddress as _ipaddress
import json as _json
import socket as _socket
import stat as _stat

_REAL_CONNECT = _socket.socket.connect
_REAL_GETADDRINFO = _socket.getaddrinfo
_ALLOWED_HOSTS = {"localhost", _socket.gethostname()} | {
    h.strip() for h in os.environ.get("TEST_NETWORK_ALLOW", "").split(",") if h.strip()
}
_PG_FAULT_DECLARED = _json.loads(
    (Path(__file__).parent / "gate-pg-fault-contract.json").read_text(encoding="utf-8")
)


class ExternalRequestInTest(RuntimeError):
    """An offline test attempted an external network connection."""


# Every refused attempt is also recorded, so a client that catches the exception and retries (every
# provider SDK does) still fails the test at teardown instead of passing on a swallowed error.
_REFUSED: list[str] = []


def _refuse_offline_target(target, operation="connection"):
    _REFUSED.append(target)
    raise ExternalRequestInTest(f"external {operation} to {target} attempted in an offline test")


def _declared_pg_fault_socket(address):
    """One mounted local capability, never arbitrary Unix/Docker socket access."""
    declared = _PG_FAULT_DECLARED
    if not isinstance(address, str) or address != declared["UZCURE_GATE_PG_FAULT_SOCKET"]:
        return False
    if any(os.environ.get(key) != value for key, value in declared.items()):
        return False
    try:
        scope = Path(declared["UZCURE_GATE_PG_FAULT_SCOPE"]).lstat().st_mode
        token = Path(declared["UZCURE_GATE_PG_FAULT_TOKEN"]).lstat().st_mode
        channel = Path(address).lstat().st_mode
    except OSError:
        return False
    return (
        _stat.S_ISREG(scope) and _stat.S_ISREG(token) and _stat.S_ISSOCK(channel)
        and _stat.S_IMODE(token) == 0o600 and _stat.S_IMODE(channel) == 0o600
    )


def _guarded_connect(sock, address, *args, **kwargs):
    family = getattr(sock, "family", None)
    unix = getattr(_socket, "AF_UNIX", None)
    if unix is not None and family == unix:
        if _declared_pg_fault_socket(address):
            return _REAL_CONNECT(sock, address, *args, **kwargs)
        _refuse_offline_target("[undeclared Unix socket]")
    if family not in {_socket.AF_INET, _socket.AF_INET6}:
        _refuse_offline_target("[unsupported socket family]")
    if not isinstance(address, tuple) or not address:
        _refuse_offline_target("[unsupported network address]")
    host = address[0]
    if isinstance(host, bytes):
        try:
            host = host.decode("utf-8")
        except UnicodeError:
            _refuse_offline_target("[invalid network host]")
    if not isinstance(host, str):
        _refuse_offline_target("[unsupported network host]")
    if host not in _ALLOWED_HOSTS:
        try:
            external = not _ipaddress.ip_address(host).is_loopback
        except ValueError:
            external = True
        if external:
            _refuse_offline_target(host)
    return _REAL_CONNECT(sock, address, *args, **kwargs)


def _guarded_getaddrinfo(host, *args, **kwargs):
    # A DNS lookup is outbound traffic of its own, and when it fails connect() is never reached: refuse the
    # lookup itself. IP literals resolve locally and are judged by _guarded_connect.
    try:
        name = host.decode("utf-8") if isinstance(host, bytes) else host
    except UnicodeError:
        _refuse_offline_target("[invalid DNS name]", "name lookup")
    if isinstance(name, str) and name and name not in _ALLOWED_HOSTS:
        try:
            _ipaddress.ip_address(name.split("%", 1)[0])
        except ValueError:
            _REFUSED.append(name)
            raise ExternalRequestInTest(f"external name lookup for {name} attempted in an offline test")
    return _REAL_GETADDRINFO(host, *args, **kwargs)


@pytest.fixture(autouse=True)
def _no_external_network(monkeypatch, request):
    _REFUSED.clear()
    monkeypatch.setattr(_socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(_socket, "getaddrinfo", _guarded_getaddrinfo)
    yield
    refused, _REFUSED[:] = list(_REFUSED), []
    if refused and not request.node.get_closest_marker("expects_refused_connection"):
        pytest.fail(f"offline test attempted external connections: {sorted(set(refused))}", pytrace=False)


# ── ENGINE-ONLY SCOPE (v2) ────────────────────────────────────────────────────
# tests/v2_non_engine_tests.txt names, one per line with its reason, the tests that exercise files outside
# the engine closure (deploy scripts, seeds, other API endpoints, non-engine services). They are deselected,
# never skipped silently: the count is printed in the terminal summary.
_NON_ENGINE = {
    line.split("	", 1)[0]
    for line in (Path(__file__).parent / "v2_non_engine_tests.txt").read_text(encoding="utf-8").splitlines()
    if line and not line.startswith("#")
}


def pytest_collection_modifyitems(config, items):
    deselected = [item for item in items if item.nodeid in _NON_ENGINE]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = [item for item in items if item.nodeid not in _NON_ENGINE]


# ── THE TEST'S CLOCK IS READ WHEN THE TEST RUNS ───────────────────────────────
# A module-level `TODAY = clinic_today()` / `NOW = datetime.now(...)` is evaluated when pytest
# IMPORTS the module (collection), not when the test runs. The complete suite collects minutes to
# hours before it executes a given test: the full gate of 2026-10-08 collected at 23:43 Asia/Tashkent
# and ran tests/integration after 00:00, so the fixtures built yesterday's tasks while
# task_service checked the real today and refused them (409 "Only a task scheduled for today can
# be executed."), and the patient-history contract drifted. Every test that needs the current time
# takes it from these fixtures: read once when the test starts, so the value is consistent inside
# the test and never older than the test. tests/unit/test_no_clock_is_read_at_import.py fails the
# suite if any tests/**/*.py reads the clock at import time again.
@pytest.fixture
def clinic_day():
    """The clinic's calendar day (Asia/Tashkent), from the same authority the services read."""
    from app.core.clinic_time import clinic_today

    return clinic_today()


@pytest.fixture
def now_utc():
    """The current instant (timezone-aware UTC), read once when the test starts."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
