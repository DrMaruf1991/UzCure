#!/usr/bin/env bash
# The production database role model, in one environment's Postgres
# (docs/runbooks/MOBILE_DATABASE_ROLE.md, docs/DB_Disaster_Recovery_Runbook.md):
#
#   myrehabadmin        owns the schema; the api runs alembic as this role at boot
#   myrehab_app         the api's runtime role: DML only, never BYPASSRLS
#   myrehab_mobile_app  the mobile API's runtime role: the same grants
#
# `postgres` stays the cluster superuser for backups and administration only.
# Passwords are generated once into /srv/myrehab/env/<env>/roles.env (0600) and
# passed to psql on stdin, so they never appear in a process list or a log.
#
#   bash db-roles.sh <env> [--create-db]
# --create-db creates the database owned by myrehabadmin when it does not exist.
# Re-running is safe: it re-applies the grants and keeps the passwords.
set -euo pipefail
ENV=${1:?env}; CREATE_DB=${2:-}
ROOT=/srv/myrehab; E=$ROOT/env/$ENV; PG=myrehab-$ENV-postgres-1
umask 077
set -a; . "$E/db.env"; set +a
DB=$POSTGRES_DB

gen() { openssl rand -base64 48 | tr -d '/+=\n' | cut -c1-40; }
if [[ ! -f $E/roles.env ]]; then
  printf 'OWNER_PASSWORD=%s\nAPP_PASSWORD=%s\nMOBILE_PASSWORD=%s\n' "$(gen)" "$(gen)" "$(gen)" > "$E/roles.env"
fi
set -a; . "$E/roles.env"; set +a

sql() { docker exec -i -u postgres "$PG" psql -v ON_ERROR_STOP=1 -X -q -U postgres -d "$1"; }

sql postgres <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'myrehabadmin') THEN CREATE ROLE myrehabadmin LOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'myrehab_app') THEN CREATE ROLE myrehab_app LOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'myrehab_mobile_app') THEN CREATE ROLE myrehab_mobile_app LOGIN; END IF;
END \$\$;
ALTER ROLE myrehabadmin       LOGIN NOSUPERUSER CREATEDB   NOCREATEROLE           NOBYPASSRLS PASSWORD '$OWNER_PASSWORD';
ALTER ROLE myrehab_app        LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD '$APP_PASSWORD';
ALTER ROLE myrehab_mobile_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD '$MOBILE_PASSWORD';
SQL

if [[ $CREATE_DB == --create-db ]] && ! docker exec -u postgres "$PG" psql -Atqc "select 1 from pg_database where datname = '$DB'" | grep -q 1; then
  docker exec -u postgres "$PG" createdb -O myrehabadmin "$DB"
fi

sql "$DB" <<SQL
-- pgvector is not a trusted extension, so the superuser creates it for the owner.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
ALTER SCHEMA public OWNER TO myrehabadmin;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE "$DB" TO myrehab_app, myrehab_mobile_app;
GRANT USAGE ON SCHEMA public TO myrehab_app, myrehab_mobile_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO myrehab_app, myrehab_mobile_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO myrehab_app, myrehab_mobile_app;
ALTER DEFAULT PRIVILEGES FOR ROLE myrehabadmin IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO myrehab_app, myrehab_mobile_app;
ALTER DEFAULT PRIVILEGES FOR ROLE myrehabadmin IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO myrehab_app, myrehab_mobile_app;
DO \$\$ BEGIN
  IF to_regclass('public.alembic_version') IS NOT NULL THEN
    REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM myrehab_app, myrehab_mobile_app;
  END IF;
END \$\$;
-- Permission authority/history is append-only. Re-running this bootstrap must
-- not undo the v1197 restrictions after the broad grants above. Existing
-- clinical/mobile tables retain their established permissions.
DO \$\$
DECLARE permission_table text;
BEGIN
  FOREACH permission_table IN ARRAY ARRAY[
    'source_permission_resources', 'source_permission_grants',
    'source_permission_revisions', 'source_permission_events',
    'source_permission_usage', 'source_permission_dependencies'
  ] LOOP
    IF to_regclass(format('public.%I', permission_table)) IS NOT NULL THEN
      EXECUTE format('REVOKE DELETE, TRUNCATE ON public.%I FROM myrehab_app, myrehab_mobile_app', permission_table);
      IF permission_table <> 'source_permission_grants' THEN
        EXECUTE format('REVOKE UPDATE ON public.%I FROM myrehab_app, myrehab_mobile_app', permission_table);
      END IF;
    END IF;
  END LOOP;
END \$\$;
-- The security audit trail (audit_logs) is append-only for the runtime roles (F-08: staging lost
-- audit_logs ids 1783-1786 and 1788-1791 and the hash chain broke). The broad grant above would
-- otherwise give DELETE/UPDATE back on every re-run. The single-writer chainer still stamps a new
-- row's hash, so UPDATE stays on exactly (prev_hash, record_hash). Engine alembic
-- v1214_audit_logs_append_only states the same on every migrated database.
DO \$\$
DECLARE runtime_role text;
BEGIN
  IF to_regclass('public.audit_logs') IS NOT NULL THEN
    FOREACH runtime_role IN ARRAY ARRAY['myrehab_app', 'myrehab_mobile_app'] LOOP
      EXECUTE format('REVOKE DELETE, TRUNCATE, UPDATE ON public.audit_logs FROM %I', runtime_role);
      EXECUTE format('GRANT UPDATE (prev_hash, record_hash) ON public.audit_logs TO %I', runtime_role);
    END LOOP;
    REVOKE DELETE, TRUNCATE, UPDATE ON public.audit_logs FROM PUBLIC;
  END IF;
END \$\$;
SQL
echo "roles ready in $ENV/$DB (passwords in $E/roles.env, not shown)"
