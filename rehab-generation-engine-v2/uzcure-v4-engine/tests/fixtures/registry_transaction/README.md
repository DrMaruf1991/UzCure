# PostgreSQL transaction fixture

`schema.sql` contains structural definitions captured from the production
PostgreSQL 16.15 exercise table and its existing revision trigger, plus the
v1259 relationship and synchronization tables. It contains no production rows,
database address, credentials, workstation paths, or database dump envelope.
`rows.json` supplies two entirely synthetic rows with all 54 table columns.

Run `tests/test_registry_correction_transaction.py` with `V4_TEST_PG_URL` pointing
to an isolated loopback PostgreSQL cluster. The initial database name must be
`registry_test`, `registry_backend_test`, `test_*`, or `v4_test_*`. The test role
requires superuser/CREATEDB privileges because tests deliberately bypass or
disable revision triggers to reproduce stale-source failures. Use the backend
runtime's existing `psycopg2` package, or install the sibling test requirements.

The harness refuses non-loopback hosts/hostaddr overrides and clusters containing
production-named databases. It creates one UUID-named `registry_atomic_*`
database, runs real typed SQL and the captured trigger there, closes its
connection and drops only that database in class cleanup. It never modifies
the initial database. Without `V4_TEST_PG_URL`, the tests are explicitly skipped.

The sixteen tests cover the original thirteen operational invariants and add
deferred cross-row trigger effects, mixed before/after states, and another
release's identical after-content. The protected-field test exercises all
eleven workflow-owned fields through both manifest generation and execution.
These are transaction correctness tests, not clinical approval of registry data.
