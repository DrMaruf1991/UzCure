#!/usr/bin/env bash
# The engine suite on a migrated PostgreSQL, reproducibly (deploy gate).
#
#   scripts/gate/pg-suite.sh [pytest args...]      default: the whole suite
#
# Builds a throwaway pgvector/pgvector:pg16 container with the live role model
# (myrehabadmin migrates, NOSUPERUSER/NOBYPASSRLS; myrehab_app and
# myrehab_mobile_app are the API roles), runs `alembic upgrade head` as
# myrehabadmin, then pytest with TEST_SCHEMA_SOURCE=migrated. Test-only keys,
# no network, no provider call. The container is removed on exit.
# Output: gate-logs/pg-suite.log and the pytest summary line; exit = pytest's.
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
NAME=${GATE_PG_NAME:-gate-pg-$$}
PORT=${GATE_PG_PORT:-55499}
SUPER_PW=gate-super-pw
ADMIN_PW=gate-admin-pw
DB=myrehab_gate_test
LOGDIR="$ROOT/gate-logs"; mkdir -p "$LOGDIR"; LOG="$LOGDIR/pg-suite.log"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$NAME" -e POSTGRES_PASSWORD=$SUPER_PW -p 127.0.0.1:$PORT:5432 \
  pgvector/pgvector:pg16 >/dev/null || { echo "gate: cannot start PostgreSQL"; exit 90; }
for _ in $(seq 1 60); do docker exec "$NAME" pg_isready -U postgres -q && break; sleep 1; done

docker exec -i "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q <<SQL || { echo "gate: role/database setup failed"; exit 91; }
CREATE ROLE myrehabadmin LOGIN PASSWORD '$ADMIN_PW' NOSUPERUSER CREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE myrehab_app LOGIN PASSWORD 'gate-app-pw' NOSUPERUSER NOINHERIT NOBYPASSRLS;
CREATE ROLE myrehab_mobile_app LOGIN PASSWORD 'gate-mobile-pw' NOSUPERUSER NOINHERIT NOBYPASSRLS;
CREATE DATABASE $DB OWNER myrehabadmin;
\c $DB
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
ALTER SCHEMA public OWNER TO myrehabadmin;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE $DB TO myrehab_app, myrehab_mobile_app;
GRANT USAGE ON SCHEMA public TO myrehab_app, myrehab_mobile_app;
ALTER DEFAULT PRIVILEGES FOR ROLE myrehabadmin IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO myrehab_app, myrehab_mobile_app;
ALTER DEFAULT PRIVILEGES FOR ROLE myrehabadmin IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO myrehab_app, myrehab_mobile_app;
SQL

# Test-only secrets, generated per run (never a deployed value).
gen() { python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"; }
export ENVIRONMENT=test PYTHONIOENCODING=utf-8 DB_SSLMODE=disable
export SECRET_KEY="gate-$(gen)" MYREHAB_SIGNING_KEY_V1="gate-$(gen)" CRON_SECRET="gate-$(gen)"
export ENCRYPTION_KEY_V1="$(gen)" BLIND_INDEX_KEY_V1="$(gen)"
export PLAN_GENERATION_ADMISSION_GLOBAL_LIMIT=1024 PLAN_GENERATION_ADMISSION_CLINIC_LIMIT=256

cd "$ROOT"
DATABASE_URL="postgresql://myrehabadmin:$ADMIN_PW@127.0.0.1:$PORT/$DB" python -m alembic upgrade head \
  > "$LOGDIR/pg-alembic.log" 2>&1 || { echo "gate: alembic upgrade head failed (see gate-logs/pg-alembic.log)"; exit 92; }

export TEST_DATABASE_URL="postgresql://postgres:$SUPER_PW@127.0.0.1:$PORT/$DB" TEST_SCHEMA_SOURCE=migrated
python -m pytest -p no:cacheprovider -q -rfE -o console_output_style=classic --junitxml="$LOGDIR/pg-suite.xml" "${@:-tests}" > "$LOG" 2>&1
ec=$?
# Counts from the JUnit report: the console summary line does not appear under -q here.
summary=$(python - "$LOGDIR/pg-suite.xml" <<'PY' 2>/dev/null || echo "no junit report"
import sys, xml.etree.ElementTree as E
root = E.parse(sys.argv[1]).getroot()
s = root if root.tag == "testsuite" else root[0]
t, f, e, k = (int(s.get(a, 0)) for a in ("tests", "failures", "errors", "skipped"))
print(f"{t - f - e - k} passed, {f} failed, {e} errors, {k} skipped")
PY
)
echo "pg-suite exit=$ec | $summary"
exit $ec
