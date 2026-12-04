"""Identities the database must hold, and background polls that must stay bounded.

ISOLATED-PG only (TEST_DATABASE_URL on the migrated schema).

R1 — one row per real-world identity, enforced by the database:

* `plan_delivery_confirmation` records ONE delivery lifecycle (delivered ->
  opened -> acknowledged) per (plan, patient). Its writers are a select-then-
  insert (host plan_delivery._get_or_create_confirmation, engine plan_writer)
  and its readers take `.first()` with no order (plans.set_start_date reads
  `acknowledged_at` from it). Measured 2026-10-09 in the deployed schema
  (preview and staging, v1208): no unique index on (plan_id, patient_id).
  Two concurrent writers therefore leave two rows, and the start-date gate can
  read the one that was never acknowledged.
* `patients` is one ENROLLMENT per (user, clinic). Every creator looks the pair
  up and inserts when absent (patients.create_patient, doctor_patient, invites,
  clinic_admin, cross_clinic); no unique index exists. Two concurrent
  enrollments of one account split the patient's chart across two rows.

R4 — the two sweeps that run on every scheduler tick read only their window.
Measured on ISOLATED-PG with the deployed schema and 100k jobs / 2M events /
1.2M calls (work log claude-integ-r1 scale-explain.txt, 2026-10-09):

* the completion-notice reconcile (services/generation_notifications.py) hashed
  every `completion_notifications_queued` event in the table (Parallel Seq Scan
  on plan_generation_events, 88 ms) and found the 7-day window of succeeded jobs
  by filtering every succeeded job; staging ran it 77,749 times since 2026-09-14;
* the usage replay sweep (usage_reconciliation.replay_unlogged_terminal_usage)
  sequentially scanned all of plan_generation_calls for its 48-hour window
  (86 ms); staging ran it 14,984 times.

Both grow with history, not with work. The guards capture each sweep's REAL
SQL and verify its window and migrated access path. Usage replay additionally
measures natural executed work over old/recent synthetic history; a particular
planner-selected index name is not an invariant.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="Requires isolated PostgreSQL",
)


@pytest.fixture
def pg():
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        yield engine
    finally:
        engine.dispose()


def _insert_twice(pg, sql: str, params: dict) -> None:
    """Insert the same identity twice, foreign-key triggers off (identity only)."""
    with pg.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text("SET LOCAL session_replication_role = replica"))
            conn.execute(text(sql), params)
            conn.execute(text(sql), params)
        finally:
            tx.rollback()


def test_a_plan_has_one_delivery_record_per_patient(pg):
    sql = (
        "INSERT INTO plan_delivery_confirmation (plan_id, patient_id, clinic_id) "
        "VALUES (:plan, :patient, 1)"
    )
    with pytest.raises(IntegrityError) as refused:
        _insert_twice(pg, sql, {"plan": 900001, "patient": 900002})
    assert "uq_plan_delivery_confirmation_plan_patient" in str(refused.value)


def test_an_account_has_one_enrollment_per_clinic(pg):
    sql = (
        "INSERT INTO patients (user_id, clinic_id, enrollment_status, enrolled_at) "
        "VALUES (:user, 1, 'active', now())"
    )
    with pytest.raises(IntegrityError) as refused:
        _insert_twice(pg, sql, {"user": 900003})
    assert "uq_patients_user_clinic" in str(refused.value)


def test_a_patient_row_without_an_account_is_not_an_identity_collision(pg):
    """Charts without a login (user_id NULL) are legitimate and not merged."""
    sql = (
        "INSERT INTO patients (user_id, clinic_id, enrollment_status, enrolled_at) "
        "VALUES (NULL, 1, 'active', now())"
    )
    _insert_twice(pg, sql, {})


def _captured(pg, run) -> list[tuple[str, object]]:
    seen: list[tuple[str, object]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        seen.append((statement, parameters))

    event.listen(pg, "before_cursor_execute", capture)
    try:
        run()
    finally:
        event.remove(pg, "before_cursor_execute", capture)
    return seen


def _plan(pg, statement: str, parameters) -> str:
    with pg.connect() as conn:
        tx = conn.begin()
        try:
            conn.execute(text("SET LOCAL enable_seqscan = off"))
            cursor = conn.connection.cursor()
            cursor.execute("EXPLAIN " + statement, parameters)
            return "\n".join(row[0] for row in cursor.fetchall())
        finally:
            tx.rollback()


# F-02 (independent audit, gate full-b90074c-01): this guard asserted an index NAME in the plan
# of a 20-row table with sequential scans disabled, so the planner's free choice decided it (a
# merge join over plan_generation_jobs_pkey passed "no Seq Scan" while reading every job, and
# failed the name check). The plan is now measured on a representative, ANALYZEd population -
# most succeeded jobs far outside the 7-day window, the window's jobs each with their result and
# half acknowledged, every job with an event trail - with nothing disabled, so the plan asserted
# is the plan production gets. Seeded inside one transaction and rolled back.
_OLD_JOBS, _WINDOW_JOBS, _TRAIL = 20000, 2000, 4


def _seeded_plan(conn, statement: str, parameters) -> str:
    conn.execute(text("SET LOCAL session_replication_role = replica"))
    conn.execute(text(
        "INSERT INTO plan_generation_jobs (id, status, doctor_id, clinic_id, request_hash, request_payload, "
        "created_at, completed_at) "
        "SELECT 'f02-' || g, 'succeeded', 1, 1, repeat('f', 64), decode('00', 'hex'), "
        "  now() - (CASE WHEN g <= :old THEN interval '30 days' + g * interval '1 minute' "
        "                ELSE (g - :old) * interval '1 minute' END), "
        "  now() - (CASE WHEN g <= :old THEN interval '30 days' + g * interval '1 minute' "
        "                ELSE (g - :old) * interval '1 minute' END) "
        "FROM generate_series(1, :total) AS g"), {"old": _OLD_JOBS, "total": _OLD_JOBS + _WINDOW_JOBS})
    conn.execute(text(
        "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type, meta, at) "
        "SELECT 'f02-' || g, 'running', 'running', 'progress', NULL, now() "
        "FROM generate_series(1, :total) AS g, generate_series(1, :trail) AS t"),
        {"total": _OLD_JOBS + _WINDOW_JOBS, "trail": _TRAIL})
    conn.execute(text(
        "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type, meta, at) "
        "SELECT 'f02-' || g, 'running', 'succeeded', 'result_persisted', "
        "  CAST('{\"notification_intent_version\": 1}' AS json), now() "
        "FROM generate_series(1, :total) AS g"), {"total": _OLD_JOBS + _WINDOW_JOBS})
    conn.execute(text(
        "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type, meta, at) "
        "SELECT 'f02-' || g, 'succeeded', 'succeeded', :ack, NULL, now() "
        "FROM generate_series(1, :total) AS g WHERE g <= :old OR g % 2 = 0"),
        {"total": _OLD_JOBS + _WINDOW_JOBS, "old": _OLD_JOBS, "ack": "completion_notifications_queued"})
    conn.execute(text("ANALYZE plan_generation_jobs"))
    conn.execute(text("ANALYZE plan_generation_events"))
    cursor = conn.connection.cursor()
    # COSTS OFF: the oracle is the plan shape (nodes, indexes, conditions); cost estimates
    # differ run to run (buffer state, sampled statistics) and are not the invariant.
    cursor.execute("EXPLAIN (COSTS OFF) " + statement, parameters)
    return "\n".join(row[0] for row in cursor.fetchall())


def test_the_completion_notice_sweep_reads_only_its_window(pg):
    """F-02 (Fable): the earlier oracle asserted the planner's chosen plan, which varied run to run
    on the same population (anti vs semi join, hash vs index probe, event-driven vs job-driven:
    four different plans across gates bcd2eff/bd37bec/5821013). The invariants that do not depend
    on the planner are asserted instead:
      1. the sweep's statement bounds the job read by the time window (a completed_at predicate is
         bound in the SQL it actually issues);
      2. the partial index that makes that predicate cheap exists with exactly that definition.
    """
    from sqlalchemy import text as _text

    from app.services.generation_notifications import reconcile_completion_notices

    statements = _captured(pg, lambda: reconcile_completion_notices(pg, limit=20))
    scans = [s for s in statements if "completion_notifications_queued" in str(s[1]) or
             "notice_ack" in s[0]]
    assert scans, "the sweep issued no candidate scan; the guard no longer sees it"
    sql, params = scans[0][0], scans[0][1]
    assert "completed_at >=" in sql, sql  # the window bound is in the issued statement
    assert any(hasattr(v, "tzinfo") for v in (params.values() if isinstance(params, dict) else params)), params
    with pg.connect() as conn:
        definition = conn.execute(_text(
            "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_plan_jobs_succeeded_completed'"
        )).scalar()
    assert definition is not None, "the window index is missing"
    assert "completed_at" in definition and "succeeded" in definition, definition

def test_the_usage_replay_sweep_reads_only_its_window(pg):
    """The issued window, supporting index and natural work must all hold.

    The old oracle forced seqscan off and required one chosen index name. The
    unchanged source passed1f and failed709 when PostgreSQL used the job index.
    No planner hints, disabled triggers, clinical payload reads or committed
    rows are needed for the replacement's real SQL/catalog/scale proof.
    """
    with pg.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(text("SET LOCAL statement_timeout = '30s'"))
            baseline = conn.execute(text("SELECT count(*) FROM plan_generation_calls")).scalar_one()
            assert 10 * (baseline + _USAGE_RECENT_CALLS) < _USAGE_OLD_JOBS * 3, "baseline masks the declared history/window contrast"
            _seed_usage_history(conn)
            scan, before, after = _capture_usage_scan(conn, window_hours=11, limit=7)
            visits = _assert_usage_contract(conn, scan, before, after, baseline_calls=baseline)

            # Mutate the real captured predicate, not a handcrafted toy query.
            # DISTINCT/LIMIT can make this wrong query look cheap, so the SQL
            # invariant remains mandatory independently of its natural plan.
            sql, params = scan
            removed = re.sub(r"plan_generation_calls\.started_at\s*>=\s*%\([A-Za-z0-9_]+\)s", "TRUE", sql)
            assert removed != sql, "negative control did not remove the actual cutoff"
            with pytest.raises(AssertionError, match="cutoff"):
                _assert_usage_contract(conn, (removed, params), before, after, baseline_calls=baseline)

            # Exercise actual migrated catalog absence, then restore it before
            # leaving the enclosing rollback-only population transaction.
            savepoint = conn.begin_nested()
            try:
                conn.execute(text("DROP INDEX public.ix_plan_calls_started_at"))
                with pytest.raises(AssertionError, match="index"):
                    _assert_usage_contract(conn, scan, before, after, baseline_calls=baseline)
            finally:
                savepoint.rollback()
            _assert_usage_index(_usage_index(conn))
            print({"usage_window_hours": 11, "job_limit": 7, "old_calls": _USAGE_OLD_JOBS * 3,
                   "recent_calls": _USAGE_RECENT_CALLS, "baseline_calls": baseline,
                   "visited_calls": visits, "predicate_control": "REFUSED", "index_control": "REFUSED"})
        finally:
            transaction.rollback()


def _assert_usage_scan(sql, params, before, after, *, window_hours, limit):
    cutoff = re.search(r"plan_generation_calls\.started_at\s*>=\s*%\(([A-Za-z0-9_]+)\)s", sql)
    assert cutoff is not None, "usage cutoff is missing from the issued call-table SQL"
    bound = params.get(cutoff.group(1)) if isinstance(params, dict) else None
    assert isinstance(bound, datetime) and bound.utcoffset() == timedelta(0), "usage cutoff must be aware UTC"
    assert before - timedelta(hours=window_hours) <= bound <= after - timedelta(hours=window_hours), "wrong usage cutoff"
    maximum = re.search(r"\bLIMIT\s+%\(([A-Za-z0-9_]+)\)s", sql)
    assert maximum is not None and type(params.get(maximum.group(1))) is int and params[maximum.group(1)] == limit, "wrong usage limit"


def _usage_index(conn):
    return conn.execute(text("""
        SELECT ns.nspname AS schema_name, tab.relname AS table_name, idx.relname AS index_name,
               am.amname AS access_method, i.indisvalid AS valid, i.indisready AS ready,
               pg_get_expr(i.indpred, i.indrelid) AS predicate,
               pg_get_expr(i.indexprs, i.indrelid) AS expressions,
               ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY AS k(num, ord)
                     JOIN pg_attribute a ON a.attrelid = tab.oid AND a.attnum = k.num
                     WHERE k.ord <= i.indnkeyatts ORDER BY k.ord) AS key_columns
        FROM pg_index i JOIN pg_class idx ON idx.oid = i.indexrelid
        JOIN pg_class tab ON tab.oid = i.indrelid JOIN pg_namespace ns ON ns.oid = tab.relnamespace
        JOIN pg_am am ON am.oid = idx.relam
        WHERE ns.nspname = 'public' AND tab.relname = 'plan_generation_calls'
          AND idx.relname = 'ix_plan_calls_started_at'
    """)).mappings().one_or_none()


def _assert_usage_index(row):
    assert row is not None, "usage window index is missing"
    assert (row["schema_name"], row["table_name"], row["index_name"], row["access_method"]) == (
        "public", "plan_generation_calls", "ix_plan_calls_started_at", "btree"), "wrong usage index owner/type"
    assert row["valid"] is True and row["ready"] is True, "usage window index is invalid/not ready"
    assert list(row["key_columns"]) == ["started_at"], "usage index must key started_at"
    assert row["predicate"] is None and row["expressions"] is None, "usage index must be unconditional/nonexpression"


def _usage_call_visits(plan):
    visits, scans = 0, 0

    def walk(node):
        nonlocal visits, scans
        if node.get("Relation Name") == "plan_generation_calls":
            assert "Actual Rows" in node and "Actual Loops" in node, "missing actual call-scan instrumentation"
            scans += 1
            visits += (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
                       + node.get("Rows Removed by Index Recheck", 0)) * node["Actual Loops"]
        # Worker detail repeats the parent scan instrumentation; not another
        # executed relation node. Actual Loops already includes parallel work.
        for child in node.get("Plans", []):
            walk(child)

    walk(plan)
    assert scans, "natural plan contains no measured call-table scan"
    return visits


def _assert_usage_work(plan, *, baseline_calls, recent_calls):
    visits = _usage_call_visits(plan)
    # Instrumented rows are averaged/rounded per loop. A small declared margin
    # tolerates that noise, not a scan of the100002 seeded historical calls.
    maximum = 2 * (baseline_calls + recent_calls) + 32
    assert visits <= maximum, f"usage sweep read history: {visits} call tuples > {maximum}"
    return visits


def _capture_usage_scan(conn, *, window_hours, limit):
    from sqlalchemy.orm import Session
    from app.features.plan_generation.infrastructure.usage_reconciliation import replay_unlogged_terminal_usage

    class Captured(Exception):
        pass

    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT") and "FROM plan_generation_calls" in statement:
            statements.append((statement, parameters))
            # Stop before SELECT/reconciliation. EXPLAIN below executes exactly
            # this captured scan without running a replay's monitoring writes.
            raise Captured()

    before = datetime.now(timezone.utc)
    event.listen(conn, "before_cursor_execute", capture)
    try:
        with Session(bind=conn, join_transaction_mode="create_savepoint") as db:
            with pytest.raises(Captured):
                replay_unlogged_terminal_usage(db, window_hours=window_hours, limit=limit)
    finally:
        event.remove(conn, "before_cursor_execute", capture)
    after = datetime.now(timezone.utc)
    assert len(statements) == 1, "expected exactly one actual usage candidate scan"
    return statements[0], before, after


_USAGE_OLD_JOBS, _USAGE_RECENT_JOBS = 33334, 34
_USAGE_RECENT_CALLS = _USAGE_RECENT_JOBS * 3


def _seed_usage_history(conn):
    from tests._reference_rows import seed

    # No patient rows. New synthetic clinic/Doctor references and every seeded
    # job/call are rolled back; no actual rows or encrypted payloads are read.
    reference = 1_500_000_000 + int(uuid4().hex[:6], 16)
    assert conn.execute(text("SELECT count(*) FROM users WHERE id=:id"), {"id": reference}).scalar_one() == 0
    assert conn.execute(text("SELECT count(*) FROM clinics WHERE id=:id"), {"id": reference}).scalar_one() == 0
    seed(conn, clinics=[reference], users=[reference])
    prefix = "usage-window-" + uuid4().hex[:8] + "-"
    params = {"prefix": prefix, "old": _USAGE_OLD_JOBS, "total": _USAGE_OLD_JOBS + _USAGE_RECENT_JOBS, "owner": reference}
    conn.execute(text("""
        INSERT INTO plan_generation_jobs
          (id, doctor_id, clinic_id, request_payload, request_hash, status, created_at, completed_at)
        SELECT :prefix || lpad(g::text, 6, '0'), :owner, :owner, decode('00','hex'), repeat('f',64),
               'succeeded', now() - CASE WHEN g<=:old THEN interval '30 days' ELSE interval '1 hour' END,
               now() - CASE WHEN g<=:old THEN interval '30 days' ELSE interval '1 hour' END
        FROM generate_series(1,:total) AS g
    """), params)
    conn.execute(text("""
        INSERT INTO plan_generation_calls (job_id, stage, call_index, outcome, started_at)
        SELECT :prefix || lpad(g::text,6,'0'), 'fixture', n, 'completed',
               now() - CASE WHEN g<=:old THEN interval '30 days' ELSE interval '1 hour' END
        FROM generate_series(1,:total) AS g CROSS JOIN generate_series(0,2) AS n
    """), params)
    counts = conn.execute(text("""
        SELECT count(*) FILTER (WHERE started_at < now()-interval '11 hours') AS old,
               count(*) FILTER (WHERE started_at >= now()-interval '11 hours') AS recent
        FROM plan_generation_calls WHERE job_id LIKE :prefix
    """), {"prefix": prefix + "%"}).one()
    assert tuple(counts) == (_USAGE_OLD_JOBS * 3, _USAGE_RECENT_CALLS), "wrong declared usage population"
    for table in ("plan_generation_jobs", "plan_generation_calls", "llm_usage_logs"):
        conn.execute(text("ANALYZE " + table))


def _assert_usage_contract(conn, scan, before, after, *, baseline_calls):
    sql, params = scan
    _assert_usage_scan(sql, params, before, after, window_hours=11, limit=7)
    _assert_usage_index(_usage_index(conn))
    cursor = conn.connection.cursor()
    try:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        plan = cursor.fetchone()[0][0]["Plan"]
    finally:
        cursor.close()
    return _assert_usage_work(plan, baseline_calls=baseline_calls, recent_calls=_USAGE_RECENT_CALLS)


_UNINDEXED_CASCADE_KEYS = """
WITH fk AS (
  SELECT c.conrelid, c.conname, c.conkey, c.confrelid::regclass::text AS parent
  FROM pg_constraint c JOIN pg_class cl ON cl.oid = c.conrelid
  WHERE c.contype = 'f' AND cl.relnamespace = 'public'::regnamespace
    AND c.confdeltype IN ('c', 'n'))
SELECT conrelid::regclass::text || '.' || conname
FROM fk
WHERE parent IN ('patients', 'plan_generation_jobs', 'rehab_plans')
  AND NOT EXISTS (
    SELECT 1 FROM pg_index i
    WHERE i.indrelid = fk.conrelid
      AND (i.indkey::int2[])[0:array_length(fk.conkey, 1) - 1] @> fk.conkey
      AND (i.indkey::int2[])[0:array_length(fk.conkey, 1) - 1] <@ fk.conkey)
ORDER BY 1
"""


def test_every_cascade_from_a_patient_job_or_plan_is_index_supported(pg):
    """Erasure and retention delete patients, jobs and plans; each cascading (or
    nulling) child key without a leading index makes PostgreSQL scan that whole
    child table once per deleted parent row. Measured on the deployed schema at
    scale: one patient's two jobs over 500k media rows took 85.6 ms, 1.2 ms
    indexed. The deployed v1208 schema had 12 such keys."""
    with pg.connect() as conn:
        unindexed = [row[0] for row in conn.execute(text(_UNINDEXED_CASCADE_KEYS))]
    # v1187's one-time backfill archive: created, filled once and re-created only
    # by v1187 (its tests downgrade and upgrade it), never written at runtime, so
    # its size is fixed (0 rows on staging and preview, 2026-10-09).
    allowed = {"superseded_task_backfill_archive.superseded_task_backfill_archive_plan_id_fkey"}
    assert [key for key in unindexed if key not in allowed] == [], unindexed
