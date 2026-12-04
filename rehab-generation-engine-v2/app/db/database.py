import functools
import logging
import os
import threading
from typing import Dict, Generator, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from app.core.config import settings
from app.core.db_thread import SCHEDULER_DB_EXECUTOR, SCHEDULER_DB_THREADS, hop_executor

logger = logging.getLogger(__name__)

DATABASE_URL = settings.DATABASE_URL

_sslmode = settings.DB_SSLMODE


def build_connect_args(database_url: str, sslmode: str) -> Dict[str, str]:
    """libpq connect_args for the engine.

    For Postgres (esp. Azure Flexible Server behind its gateway, which silently
    drops idle TCP), set:
      * connect_timeout — cap how long a dead host can hang the connect (the
        exact failure mode that makes an unreachable DB stall the process),
      * TCP keepalives — proactively detect half-open connections rather than
        only catching them at pool checkout via pool_pre_ping.
    Deliberately does NOT set a server-side statement_timeout here: this same
    engine runs migrations/seeds/create_missing_tables at startup, and a blind
    ceiling could abort a long-but-legitimate DDL/seed. A runtime statement
    timeout belongs on the app (least-priv) engine and should be validated live.
    Non-Postgres (SQLite in tests) → no args.
    """
    if not database_url.startswith("postgresql"):
        return {}
    return {
        "sslmode": sslmode,
        "connect_timeout": "10",
        "keepalives": "1",
        "keepalives_idle": "30",
        "keepalives_interval": "10",
        "keepalives_count": "3",
    }


_connect_args: Dict[str, str] = build_connect_args(DATABASE_URL, _sslmode)


# RUNTIME CEILINGS (R13). The API's and the scheduler's sessions run as the
# least-privilege runtime role (APP_DATABASE_URL); measured 2026-10-09 on
# staging and preview, statement_timeout and idle_in_transaction_session_timeout
# were 0 (unbounded) for every role. A runaway statement or a transaction left
# open held its locks and its pooled connection forever.
#
# The values come from measurement, not taste:
# * statement: the slowest runtime-role statement on staging since 2026-09-14
#   (pg_stat_statements, 9.39M calls) was 4.35 s -- the registry vector search
#   (mean 3.78 s); every other runtime statement stayed under 0.84 s. 30 s is
#   about 7x the slowest legitimate statement.
# * idle in transaction: a generation never holds a transaction across a
#   provider call (tests/integration/test_no_idle_in_transaction_pg.py, F2), so
#   a legitimate idle gap is in-process work between two statements of one
#   transaction; see RUNTIME_IDLE_IN_TRANSACTION_TIMEOUT_MS for its measurement.
#
# Only the runtime role gets them. Migrations, bootstrap and seeds run on the
# admin URL (DATABASE_URL) and must not inherit a ceiling that could abort a
# long but legitimate DDL. An operator script that needs longer sets the env
# value (0 disables) for that run.
RUNTIME_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_RUNTIME_STATEMENT_TIMEOUT_MS", "30000"))
RUNTIME_IDLE_IN_TRANSACTION_TIMEOUT_MS = int(
    os.getenv("DB_RUNTIME_IDLE_IN_TRANSACTION_TIMEOUT_MS", "60000")
)


def runtime_connect_args(database_url: str, sslmode: str) -> Dict[str, str]:
    """`build_connect_args` plus the runtime role's server-side ceilings."""
    args = build_connect_args(database_url, sslmode)
    if not args:
        return args
    args["options"] = (
        f"-c statement_timeout={RUNTIME_STATEMENT_TIMEOUT_MS}"
        f" -c idle_in_transaction_session_timeout={RUNTIME_IDLE_IN_TRANSACTION_TIMEOUT_MS}"
    )
    return args

# ---------------------------------------------------------------------------
# Connection pool sized from an explicit BUDGET, not a constant (DB-003)
# ---------------------------------------------------------------------------
# The pool was hardcoded pool_size=20 / max_overflow=10 with no relationship to
# the database's own connection ceiling or to how many processes run. That
# cannot be correct across a scale change, and it broke the moment one happened.
#
# MEASURED on production 2026-07-26. myrehab-pg has max_connections = 50.
# Scaling myrehab-api to 2 instances (x2 gunicorn workers = 4 processes) put the
# demand at 4 x (20 + 10) = 120 connections against that ceiling of 50, plus the
# rate-limit pool. A 10-clinician load test returned 26 x HTTP 500 out of 240
# (10.8%), steady-state, not a boot transient. It was ALREADY over-committed at
# one instance (2 x 30 = 60 > 50) and survived only because pools fill lazily
# under light load.
#
# The budget is therefore derived and asserted:
#
#   per_process_total = (DB_MAX_CONNECTIONS - DB_RESERVED_CONNECTIONS)
#                       / (DB_EXPECTED_INSTANCES * WEB_CONCURRENCY)
#
# Reserved connections keep headroom for `alembic upgrade` at boot, the seed
# lock, psql/admin sessions and the Azure monitoring agent — all of which need a
# connection precisely when the app is busiest (a deploy under load).
#
# Raising DB_EXPECTED_INSTANCES is what makes scaling out safe: the pools shrink
# to fit, instead of silently exceeding the server and returning 500s.
#
# The scheduler's pool (scheduler_engine) is reserved ONCE, before the division:
# one process in the fleet runs the scheduler, and every process computes the
# same budget whether or not it is that one (P2-T18 follow-up). Not counted:
# each process that boots with SCHEDULER_ENABLED briefly opens one connection
# on that pool to try the leader lock, and a process that loses closes it at
# once (background_scheduler._take_leader_lock). DB_RESERVED_CONNECTIONS, the
# headroom kept for boot-time work, covers it.
# ---------------------------------------------------------------------------

# One connection per scheduler thread, plus two held beside a thread's hop: the
# leader lock's, and the audit chainer's DistributedLock's (its second
# connection while it chains).
SCHEDULER_POOL_SIZE = SCHEDULER_DB_THREADS + 2


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("%s=%r is not an integer; using %s", name, raw, default)
        return default


def _optional_positive_int_env(name: str) -> Optional[int]:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not a positive integer; ignoring override", name, raw)
        return None
    if value <= 0:
        logger.warning("%s=%r is not positive; ignoring override", name, raw)
        return None
    return value


def _scheduler_share() -> int:
    """The connections the budget reserves for the scheduler's pool.

    DB_SCHEDULER_CONNECTIONS may raise it, never lower it below the pool that
    scheduler_engine() opens: a smaller share would make the budget, and
    /health, understate what the leader really holds.
    """
    share = _int_env("DB_SCHEDULER_CONNECTIONS", SCHEDULER_POOL_SIZE)
    if share < SCHEDULER_POOL_SIZE:
        _warn_scheduler_share_clamped(share)
    return max(SCHEDULER_POOL_SIZE, share)


@functools.lru_cache(maxsize=None)
def _warn_scheduler_share_clamped(share: int) -> None:
    # Once per value: the budget is recomputed on every /health and dispatch.
    logger.warning(
        "DB_SCHEDULER_CONNECTIONS=%s is below the scheduler's pool of %s; reserving %s",
        share,
        SCHEDULER_POOL_SIZE,
        SCHEDULER_POOL_SIZE,
    )


def compute_pool_budget() -> Dict[str, int | str]:
    """Derive per-process pool sizes that cannot exceed the server ceiling.

    Returns pool_size / max_overflow / and the arithmetic behind them so
    `/health` can state the condition instead of leaving it to be discovered by
    a 500 under load.
    """
    max_conn = _int_env("DB_MAX_CONNECTIONS", 50)
    operational_headroom = _int_env("DB_RESERVED_CONNECTIONS", 8)
    server_reserved = _optional_positive_int_env("DB_SERVER_RESERVED_CONNECTIONS") or 0
    reserved = operational_headroom + server_reserved
    instances = _int_env("DB_EXPECTED_INSTANCES", 1)
    workers = _int_env("WEB_CONCURRENCY", 2)
    # The rate-limit storage keeps its own small pool per process when
    # RATE_LIMIT_BACKEND=postgres; it must come out of the same budget or the
    # two together overshoot.
    rate_limit_reserve = (
        _int_env("DB_RATE_LIMIT_CONNECTIONS", 2)
        if (os.getenv("RATE_LIMIT_BACKEND") or "").strip().lower()
        in {
            "postgres",
            "postgresql",
        }
        else 0
    )

    # What ONE process actually needs. The budget is a CEILING, not a target:
    # dividing the whole ceiling among processes made a bigger server produce
    # absurd pools — on max_connections=859 it derived pool_size=140/process
    # (840 total, 98% of the server) when the app had run fine on 20. Every open
    # connection costs ~5-10 MB of database RAM, so filling the ceiling just
    # moves the failure from "too many connections" to "out of memory".
    need = _int_env("DB_POOL_MAX_PER_PROCESS", 20)

    fleet_processes = _optional_positive_int_env("DB_EXPECTED_PROCESSES")
    processes = fleet_processes or max(1, instances * workers)
    process_source = "fleet_override" if fleet_processes else "instances_times_workers"
    configured_database = os.getenv("DATABASE_URL") or DATABASE_URL
    separate_admin = bool(
        os.getenv("APP_DATABASE_URL") and os.getenv("APP_DATABASE_URL") != configured_database
    )
    admin_total = _int_env("DB_ADMIN_POOL_CONNECTIONS", 1) if separate_admin else 0
    scheduler_total = _scheduler_share()
    affordable = (
        (max_conn - reserved - scheduler_total) // processes - rate_limit_reserve - admin_total
    )
    per_process = max(1, min(need, affordable))
    # Two thirds baseline, one third burst — keeps a burst headroom without
    # letting overflow double the footprint.
    pool_size = max(1, (per_process * 2) // 3)
    max_overflow = max(0, per_process - pool_size)
    return {
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "per_process_total": pool_size + max_overflow,
        "processes": processes,
        "process_source": process_source,
        # Reported separately so a consumer can recompute demand at a DIFFERENT
        # instance count than the one the pool was sized for. Without these,
        # `processes` cannot be decomposed and scale-out drift is invisible
        # until it arrives as 500s under load (RC-45).
        "instances": instances,
        "workers": workers,
        "max_connections": max_conn,
        "reserved": reserved,
        "operational_headroom": operational_headroom,
        "server_reserved_connections": server_reserved,
        "admin_pool_total": admin_total,
        "rate_limit_reserve": rate_limit_reserve,
        "scheduler_connections": scheduler_total,
        "per_process_need": need,
        "per_process_affordable": affordable,
        "worst_case_total": (pool_size + max_overflow + rate_limit_reserve + admin_total)
        * processes
        + scheduler_total,
    }


def read_server_connection_capacity(connection, runtime_role: str | None) -> dict:
    """Read the serving server and the actual runtime role, not admin privileges."""
    row = (
        connection.execute(
            text("""
        SELECT current_setting('max_connections')::int AS maximum,
               current_setting('superuser_reserved_connections')::int AS super_reserved,
               COALESCE(current_setting('reserved_connections', true), '0')::int AS role_reserved,
               (SELECT rolsuper FROM pg_roles WHERE rolname = COALESCE(:role, current_user)) AS runtime_superuser,
               EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pg_use_reserved_connections'
                       AND pg_has_role(COALESCE(:role, current_user), oid, 'USAGE')) AS runtime_reserved_access
    """),
            {"role": runtime_role},
        )
        .mappings()
        .one()
    )
    if row["runtime_superuser"] is None:
        raise ValueError("runtime database role is not present on the serving server")
    inaccessible = (
        0
        if row["runtime_superuser"]
        else row["super_reserved"] + (0 if row["runtime_reserved_access"] else row["role_reserved"])
    )
    return {
        **dict(row),
        "inaccessible_reserved_connections": inaccessible,
        "runtime_connection_ceiling": row["maximum"] - inaccessible,
    }


def evaluate_pool_budget_against_server(
    budget: Dict[str, int | str],
    actual_max_connections: int,
    observed_instances: Optional[int] = None,
    server_capacity: Optional[dict] = None,
) -> Dict[str, int | bool | str]:
    """Evaluate REAL demand against PostgreSQL's running ceiling.

    Two assumptions can drift from reality, and both are checked here because
    both are only otherwise discovered as HTTP 500s under load:

    ``max_connections`` is non-dynamic. Azure and the app setting can therefore
    advertise a new value before PostgreSQL has restarted and applied it.

    ``DB_EXPECTED_INSTANCES`` is hand-set, and the pool is sized from it. Adding
    an App Service instance doubles real demand while the app still believes it
    is alone: at the 2026-08-31 production shape (50 connections, 4 workers,
    5+3 pools) one instance needs 40 of 50 and a second needs 80. Passing the
    live count from `_observed_instances()` makes the platform state that
    condition on every request instead of waiting for the failure (RC-45).

    ``observed_instances`` of 0 or None means "unknown" -- the shared counter
    was unreachable -- and is never treated as a fault, because that is exactly
    when the platform is least able to act on one. A count BELOW the configured
    scale never relaxes the verdict either: a configuration that does not fit at
    its own declared scale is still wrong.
    """
    actual = max(1, int(actual_max_connections))
    configured = int(budget["max_connections"])
    configured_server_reserve = int(budget.get("server_reserved_connections", 0))
    measured_server_reserve = int(
        (server_capacity or {}).get("inaccessible_reserved_connections", configured_server_reserve)
    )
    headroom = int(budget.get("operational_headroom", budget["reserved"]))
    reserved = headroom + max(configured_server_reserve, measured_server_reserve)
    worst_case = int(budget["worst_case_total"])

    configured_instances = max(1, int(budget.get("instances", 1)))
    workers = max(1, int(budget.get("workers", 1)))
    per_process = (
        int(budget["per_process_total"])
        + int(budget["rate_limit_reserve"])
        + int(budget.get("admin_pool_total", 0))
    )

    observed = int(observed_instances or 0)
    understates = observed > configured_instances
    extra_processes = max(
        0,
        int(budget.get("processes", configured_instances * workers))
        - configured_instances * workers,
    )
    # More instances add their processes, not another scheduler.
    worst_case_observed = (
        per_process * (workers * observed + extra_processes)
        + int(budget.get("scheduler_connections", 0))
        if understates
        else worst_case
    )

    return {
        **budget,
        "configured_max_connections": configured,
        "actual_max_connections": actual,
        "effective_reserved_connections": reserved,
        "runtime_connection_ceiling": actual - measured_server_reserve,
        "server_capacity": server_capacity,
        "configuration_matches_server": configured == actual,
        "overstates_capacity": configured > actual,
        "observed_instances": observed,
        "understates_instances": understates,
        "worst_case_at_observed_scale": worst_case_observed,
        # The strictest of the two demands decides, so neither drift can be
        # masked by the other looking healthy.
        "fits": max(worst_case, worst_case_observed) + reserved <= actual,
    }


from app.core.database_metrics import InstrumentedQueuePool, install_query_metrics


_POOL = compute_pool_budget()
if _POOL["worst_case_total"] + _POOL["reserved"] > _POOL["max_connections"]:
    # Loud, not silent: exceeding the ceiling shows up as 500s under load, which
    # is the hardest possible way to learn about it.
    logger.error(
        "db_pool_budget_exceeds_server_ceiling worst_case=%s reserved=%s max_connections=%s "
        "processes=%s — raise DB_MAX_CONNECTIONS or lower DB_EXPECTED_INSTANCES/WEB_CONCURRENCY",
        _POOL["worst_case_total"],
        _POOL["reserved"],
        _POOL["max_connections"],
        _POOL["processes"],
    )
else:
    logger.info(
        "db_pool_budget pool_size=%s max_overflow=%s processes=%s worst_case=%s of %s",
        _POOL["pool_size"],
        _POOL["max_overflow"],
        _POOL["processes"],
        _POOL["worst_case_total"],
        _POOL["max_connections"],
    )
engine = create_engine(
    DATABASE_URL,
    poolclass=InstrumentedQueuePool,
    pool_pre_ping=True,
    pool_size=_POOL["admin_pool_total"] or _POOL["pool_size"],
    max_overflow=0 if _POOL["admin_pool_total"] else _POOL["max_overflow"],
    pool_timeout=30,
    pool_recycle=1800,
    connect_args=_connect_args,
)


install_query_metrics(engine)


# ---------------------------------------------------------------------------
# Pool event listeners — log overflow and exhaustion warnings
# ---------------------------------------------------------------------------
@event.listens_for(engine, "checkout")
def _on_checkout(dbapi_conn, connection_record, connection_proxy) -> None:  # type: ignore[no-untyped-def]
    """Log when connections are checked out (useful for pool exhaustion debugging)."""
    pool = engine.pool
    if pool.overflow() > 0:
        logger.debug(
            "DB pool overflow active: checked_out=%d overflow=%d size=%d",
            pool.checkedout(),
            pool.overflow(),
            pool.size(),
        )


# ---------------------------------------------------------------------------
# Runtime engine (RLS): the app serves requests/jobs as a least-privilege role
# so Row-Level Security actually applies. Schema ops, health probes, and
# alembic upgrade (start.sh) keep using the admin engine above (DATABASE_URL).
# If APP_DATABASE_URL is unset, this reuses the admin engine -> identical to today.
# ---------------------------------------------------------------------------
_app_database_url = os.getenv("APP_DATABASE_URL") or DATABASE_URL
if _app_database_url == DATABASE_URL:
    app_engine = engine
else:
    _app_connect_args: Dict[str, str] = runtime_connect_args(_app_database_url, _sslmode)
    app_engine = create_engine(
        _app_database_url,
        poolclass=InstrumentedQueuePool,
        pool_pre_ping=True,
        pool_size=_POOL["pool_size"],
        max_overflow=_POOL["max_overflow"],
        pool_timeout=30,
        pool_recycle=1800,
        connect_args=_app_connect_args,
    )

    install_query_metrics(app_engine)

    @event.listens_for(app_engine, "checkout")
    def _on_app_checkout(dbapi_conn, connection_record, connection_proxy) -> None:  # type: ignore[no-untyped-def]
        pool = app_engine.pool
        if pool.overflow() > 0:
            logger.debug(
                "DB(app) pool overflow active: checked_out=%d overflow=%d size=%d",
                pool.checkedout(),
                pool.overflow(),
                pool.size(),
            )


# ---------------------------------------------------------------------------
# The scheduler's pool (P2-T18 follow-up). The leader ran its scheduled jobs'
# hops and the leader lock out of the same pool as its web requests: at a
# per-process total of 3 that left nothing for requests, and a busy request
# load left the five-minute tick waiting out pool_timeout. Extra max_overflow
# does not fix it, since every process's requests would use it too.
#
# So sessions opened in the scheduler's context use an engine of their own:
# SCHEDULER_POOL_SIZE connections, no overflow, reserved once in
# compute_pool_budget. It is created on first use, which only the process that
# starts the scheduler reaches.
# ---------------------------------------------------------------------------
_scheduler_engine = None
_scheduler_engine_lock = threading.Lock()


def scheduler_engine():
    """The scheduler's engine, on the runtime role's URL, created on first use."""
    global _scheduler_engine
    with _scheduler_engine_lock:
        if _scheduler_engine is None:
            _scheduler_engine = create_engine(
                app_engine.url,
                poolclass=InstrumentedQueuePool,
                pool_pre_ping=True,
                pool_size=SCHEDULER_POOL_SIZE,
                max_overflow=0,
                pool_timeout=30,
                pool_recycle=1800,
                # The scheduler is runtime work: the runtime ceilings apply when
                # the runtime role is its own URL; one shared admin URL gets none.
                connect_args=(
                    build_connect_args(str(app_engine.url), _sslmode)
                    if app_engine is engine
                    else runtime_connect_args(str(app_engine.url), _sslmode)
                ),
            )
            install_query_metrics(_scheduler_engine)
            _install_assignment_guard(_scheduler_engine)
        return _scheduler_engine


def dispose_scheduler_engine() -> None:
    """Close the scheduler's pool: a process that does not lead keeps none."""
    global _scheduler_engine
    with _scheduler_engine_lock:
        if _scheduler_engine is not None:
            _scheduler_engine.dispose()
            _scheduler_engine = None


class _RoutingSession(Session):
    """Binds to the scheduler's engine in the scheduler's context.

    That context is the hop_executor ContextVar start_on_scheduler_threads sets:
    every job runs in it and every hop copies it, so the job bodies keep
    calling SessionLocal(). A session given another bind keeps it.
    """

    def get_bind(self, mapper=None, **kw):
        if (
            kw.get("bind") is None
            and self.bind is app_engine
            and hop_executor.get() is SCHEDULER_DB_EXECUTOR
        ):
            return scheduler_engine()
        return super().get_bind(mapper, **kw)


SessionLocal = sessionmaker(
    class_=_RoutingSession,
    autocommit=False,
    autoflush=False,
    bind=app_engine,
    # Request dependencies legitimately commit audit/session state before
    # returning already-loaded ORM identities to downstream route dependencies.
    # The default (True) expires every attribute on commit; if request teardown
    # then detaches the object during an overlapped container recycle, even
    # reading ``current_user.id`` attempts an impossible refresh and raises
    # DetachedInstanceError.  Retain loaded state across commits. Explicit
    # ``refresh()`` calls still fetch database-generated values where required.
    expire_on_commit=False,
)

# RLS Stage 2: register the per-transaction tenant-variable setter on
# SessionLocal. It is a no-op while the `rls_tenant_isolation` flag is off (the
# default), so this changes nothing until the flag is enabled.
from app.core.assignment_guard import install as _install_assignment_guard  # noqa: E402
from app.db.rls_session import install_rls_session_listener  # noqa: E402

# Observe every executed statement that touches `doctor_patient`, so the
# condition of ~90 authorization filters is a fact the running system reports
# rather than a conclusion from reading code. Observe-only; never blocks.
_install_assignment_guard(engine)
try:
    _install_assignment_guard(app_engine)
except NameError:  # app_engine is conditional
    pass

install_rls_session_listener(SessionLocal)

Base = declarative_base()


def get_db() -> Generator[Session, None, None]:
    """Dependency for getting database session.

    This is the only way a web request obtains a session, which makes it the
    place to mark one. Under the strict (fail-closed) RLS policy an unset
    app.clinic_id denies rather than allows, so a session with no clinic has to
    declare whether it is a web request that lost its tenant (deny) or a trusted
    background/seed/script session (bypass).

    Marking it HERE rather than at each caller means the ~35 SessionLocal sites
    across schedulers, seeds and maintenance scripts need no edits, and a job
    added later is covered without its author knowing this exists. Missing one
    of those sites individually would have silently made that job see nothing.
    """
    from app.db.rls_session import mark_web_session, reset_web_scope, set_web_scope

    scope_token = set_web_scope(True)
    db = SessionLocal()
    # The mark that counts is on the session: FastAPI runs this sync generator
    # in a threadpool context copy that it discards, so the ContextVar above is
    # not visible to the route or to the after_begin listener (DA-5).
    mark_web_session(db)
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
        # RLS Stage 2: clear the per-request clinic so a pooled worker thread
        # never carries a stale tenant into the next request. No-op when unset.
        from app.db.rls_session import (
            reset_bypass_rls,
            set_bypass_rls,
            set_current_clinic,
            set_current_user,
        )

        set_current_clinic(None)
        set_current_user(None)
        # Same reasoning for the bypass marker: a request that legitimately set
        # it must not leave it set for whatever the worker handles next.
        reset_bypass_rls(set_bypass_rls(False))
        reset_web_scope(scope_token)


def get_pool_status() -> Dict[str, int]:
    """Return current connection pool statistics for health checks.

    Returns a dict with:
      pool_size      — configured base pool size
      checked_in     — idle connections available in pool
      checked_out    — connections currently in use
      overflow       — extra connections beyond pool_size (0 = healthy)
      max_overflow   — configured overflow limit
      scheduler_*    — the scheduler's separate pool, named as such
    """
    # Report ALL fields from ONE pool. Previously size/checked_*/overflow came
    # from the admin `engine` while max_overflow came from `app_engine` — when
    # APP_DATABASE_URL differs these are two distinct pools, so the health view
    # conflated them. Use the runtime app_engine pool (the one that actually
    # serves requests/jobs, so its exhaustion is what matters operationally).
    pool = app_engine.pool
    scheduler = _scheduler_engine  # only in the process that runs the scheduler
    return {
        "pool_size": pool.size(),
        "checked_in": pool.checkedin(),
        "checked_out": pool.checkedout(),
        "overflow": pool.overflow(),
        "max_overflow": pool._max_overflow,  # type: ignore[attr-defined]
        # Where the scheduler runs: the pool it opened, and what that holds now.
        # Elsewhere: the share the budget reserves for it, and 0.
        "scheduler_connections": (
            scheduler.pool.size() if scheduler is not None else int(_POOL["scheduler_connections"])
        ),
        "scheduler_checked_out": scheduler.pool.checkedout() if scheduler is not None else 0,
    }
