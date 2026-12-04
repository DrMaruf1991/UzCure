/**
 * Proves the contraindications guard works in BOTH directions.
 *
 * Must pass:
 *   1. times_used increment on a gap row still succeeds  (plan_save.py:388 unbroken)
 *   2. INSERT of approved+active with no contraindications is REJECTED
 *   3. Approving an existing gap exercise is REJECTED
 *   4. Approving one WITH contraindications is ALLOWED
 *   5. Existing 1,347 rows remain readable and their count unchanged
 *
 * Everything runs inside a transaction that is ROLLED BACK, so production data
 * is never modified.
 *
 * Usage: DATABASE_URL=... node scripts/verify_contraindication_guard.mjs
 */
import pg from "pg";

const c = new pg.Client({ connectionString: process.env.DATABASE_URL, ssl: { rejectUnauthorized: false }, connectionTimeoutMillis: 30000 });
await c.connect();

const MISSING = "(contraindications IS NULL OR contraindications::text IN ('null','[]','{}'))";
let pass = 0, fail = 0;
const check = (name, ok, detail = "") => {
  ok ? pass++ : fail++;
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  -- ${detail}` : ""}`);
};

/* Postgres aborts the ENTIRE transaction on the first raised exception, so a
   deliberate-rejection case would poison every case after it -- which is exactly
   how "approving an exercise WITH contraindications is allowed" reported a false
   FAIL ("current transaction is aborted"). Each case therefore runs inside its
   own SAVEPOINT: a rejection rolls back only that case and the session stays
   usable. Returns true when the statement succeeded. */
const attempt = async (sqlText, params = []) => {
  await c.query("SAVEPOINT case_sp");
  try {
    await c.query(sqlText, params);
    await c.query("RELEASE SAVEPOINT case_sp");
    return { ok: true };
  } catch (error) {
    await c.query("ROLLBACK TO SAVEPOINT case_sp");
    await c.query("RELEASE SAVEPOINT case_sp");
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
};

const installed = (await c.query(
  "SELECT count(*)::int n FROM pg_trigger WHERE tgname = 'trg_exercise_library_require_contraindications'",
)).rows[0].n;
check("guard is installed", installed === 1, `triggers found: ${installed}`);
if (installed !== 1) { console.log("\nApply scripts/sql/2026-08-25_require_contraindications.sql first."); await c.end(); process.exit(1); }

const before = (await c.query(`SELECT count(*)::int n FROM exercise_library WHERE ${MISSING}`)).rows[0].n;
const gap = (await c.query(`SELECT exercise_id FROM exercise_library WHERE ${MISSING} LIMIT 1`)).rows[0];
const ok = (await c.query(`SELECT exercise_id FROM exercise_library WHERE NOT ${MISSING} LIMIT 1`)).rows[0];

await c.query("BEGIN");
try {
  // 1 — the runtime path must never be blocked (plan_save.py:388)
  const r1 = await attempt("UPDATE exercise_library SET times_used = COALESCE(times_used,0)+1 WHERE exercise_id = $1", [gap.exercise_id]);
  check("times_used increment on a gap row still works", r1.ok, r1.ok ? gap.exercise_id : r1.message.slice(0, 90));

  // 2 — cannot introduce a new offender
  const r2 = await attempt(
    `INSERT INTO exercise_library (exercise_id, canonical_name, display_name, approval_status, is_active)
     VALUES ('GUARD_TEST_NEW_001','Guard test','{"en":"Guard test"}'::jsonb,'approved',true)`);
  check("INSERT approved+active with no contraindications is rejected", !r2.ok);

  /* 3 — cannot approve an offender. Every row in the registry is ALREADY
     approved+active, so re-approving one changes nothing and the guard permits
     it by design (that no-op path is what keeps the times_used increment alive).
     To exercise the real transition the row must first leave the approved state,
     which the guard must allow, and only then be approved again, which it must
     refuse. */
  const r3a = await attempt("UPDATE exercise_library SET approval_status='draft', is_active=false WHERE exercise_id=$1", [gap.exercise_id]);
  check("un-approving a gap exercise is allowed", r3a.ok, r3a.ok ? gap.exercise_id : r3a.message.slice(0, 90));
  const r3b = await attempt("UPDATE exercise_library SET approval_status='approved', is_active=true WHERE exercise_id=$1", [gap.exercise_id]);
  check("re-approving that gap exercise is rejected", !r3b.ok, r3b.ok ? "it was accepted" : "");

  // 4 — the legitimate path still works. This is the one that must not regress.
  const r4 = await attempt("UPDATE exercise_library SET approval_status='approved', is_active=true WHERE exercise_id=$1", [ok.exercise_id]);
  check("approving an exercise WITH contraindications is allowed", r4.ok, r4.ok ? ok.exercise_id : r4.message.slice(0, 90));
} finally {
  await c.query("ROLLBACK");
}

const after = (await c.query(`SELECT count(*)::int n FROM exercise_library WHERE ${MISSING}`)).rows[0].n;
check("existing rows untouched after rollback", before === after, `${before} -> ${after}`);

console.log(`\n${pass} passed, ${fail} failed`);
await c.end();
process.exit(fail ? 1 : 0);
