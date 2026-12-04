/**
 * Applies scripts/sql/2026-08-25_require_contraindications.sql.
 *
 * Exists because this machine has no psql client, and the guard must be
 * appliable without one. Reads the .sql file verbatim and executes it in a
 * single transaction, so a partial apply is impossible.
 *
 * Usage: DATABASE_URL=... node scripts/apply_contraindication_guard.mjs
 */
import pg from "pg";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const sqlPath = join(here, "sql", "2026-08-25_require_contraindications.sql");
const sql = readFileSync(sqlPath, "utf8");

const dsn = process.env.DATABASE_URL;
if (!dsn) { console.error("DATABASE_URL is not set."); process.exit(2); }

const c = new pg.Client({ connectionString: dsn, ssl: { rejectUnauthorized: false }, connectionTimeoutMillis: 30000 });
await c.connect();
console.log(`connected to ${(await c.query("SELECT current_database() d")).rows[0].d}`);

try {
  await c.query("BEGIN");
  await c.query(sql);
  await c.query("COMMIT");
  console.log("applied:", sqlPath);
} catch (error) {
  await c.query("ROLLBACK");
  console.error("FAILED, rolled back:", error instanceof Error ? error.message : error);
  await c.end();
  process.exit(1);
}

const n = (await c.query(
  "SELECT count(*)::int n FROM pg_trigger WHERE tgname = 'trg_exercise_library_require_contraindications'",
)).rows[0].n;
console.log(`trigger present: ${n === 1 ? "YES" : "NO"}`);
await c.end();
process.exit(n === 1 ? 0 : 1);
