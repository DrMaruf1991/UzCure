#!/usr/bin/env bash
# Faithful pre-switch boot of a candidate on a copy of the live staging database taken now:
# original object owners kept (no --no-owner), the boot runs as the live roles (myrehabadmin migrates,
# myrehab_app is the API role), on a throwaway database on an internal network. ALIGN=1 first runs
# the operator ownership step (align-guard-ownership.sql) as postgres, as the deploy will.
# Exit 0 only when every boot step succeeds and the registry gate passes with 0 errors.
set -uo pipefail
TAG=${TAG:?candidate image}; ALIGN=${ALIGN:-0}; APPENV=/srv/myrehab/env/staging/app.env
NET=v2faithful-net; DBC=v2faithful-db; PGIMG=$(docker inspect -f '{{.Config.Image}}' myrehab-staging-postgres-1)
say(){ echo "[$(date -u +%T)] $*"; }
cleanup(){ docker rm -f $DBC >/dev/null 2>&1; docker network rm $NET >/dev/null 2>&1; rm -f /tmp/v2faithful.dump; }
cleanup; trap cleanup EXIT
docker exec myrehab-staging-postgres-1 pg_dump -U postgres -Fc myrehab_staging > /tmp/v2faithful.dump || exit 1
docker network create --internal $NET >/dev/null
docker run -d --name $DBC --network $NET -e POSTGRES_PASSWORD=faithful -e POSTGRES_DB=myrehab_staging "$PGIMG" >/dev/null
for _ in $(seq 1 60); do docker exec $DBC pg_isready -U postgres -q && break; sleep 2; done
docker exec myrehab-staging-postgres-1 pg_dumpall -U postgres --globals-only --no-role-passwords \
  | grep -v '^ALTER ROLE postgres ' | docker exec -i $DBC psql -U postgres -q >/dev/null 2>&1
docker exec -i $DBC pg_restore -U postgres -d myrehab_staging < /tmp/v2faithful.dump 2>/tmp/v2faithful-restore.err
say "restore stderr lines $(wc -l < /tmp/v2faithful-restore.err)"
Q(){ docker exec -i $DBC psql -U postgres -d myrehab_staging -v ON_ERROR_STOP=1 -At "$@"; }
Q -q -c "ALTER ROLE myrehabadmin PASSWORD 'faithful'" -c "ALTER ROLE myrehab_app PASSWORD 'faithful'"
# Database-level owner and grants as live (pg_restore without --create does not carry them).
LIVE_DB=$(docker exec myrehab-staging-postgres-1 psql -U postgres -d myrehab_staging -At -c "select pg_get_userbyid(datdba)||' '||coalesce(datacl::text,'') from pg_database where datname='myrehab_staging'")
Q -q -c "ALTER DATABASE myrehab_staging OWNER TO ${LIVE_DB%% *}" -c "GRANT CONNECT ON DATABASE myrehab_staging TO myrehab_app, myrehab_mobile_app"
say "database owner/acl copy: $(Q -c "select pg_get_userbyid(datdba)||' '||datacl::text from pg_database where datname='myrehab_staging'") | live: $LIVE_DB"
say "copy at $(Q -c 'select version_num from alembic_version'); owners: $(Q -c "select string_agg(p.proname||'='||pg_get_userbyid(p.proowner), ' ' order by 1) from pg_proc p where proname in ('check_generation_admission','generation_admission_configuration','enforce_generation_settlement_authority')")"
if [ "$ALIGN" = 1 ]; then
  say "operator step: align-guard-ownership.sql (as postgres)"
  Q < /srv/myrehab/tmp/align-guard-ownership.sql || exit 1
  say "owners now: $(Q -c "select string_agg(p.proname||'='||pg_get_userbyid(p.proowner), ' ' order by 1) from pg_proc p where proname in ('check_generation_admission','generation_admission_configuration','enforce_generation_settlement_authority')") schema=$(Q -c "select pg_get_userbyid(nspowner) from pg_namespace where nspname='generation_operations'")"
fi
OWN=postgresql://myrehabadmin:faithful@$DBC:5432/myrehab_staging; APP=postgresql://myrehab_app:faithful@$DBC:5432/myrehab_staging
run(){ local label=$1; shift
  docker run --rm --network $NET --env-file "$APPENV" -e DATABASE_URL=$OWN -e APP_DATABASE_URL=$APP -e RATE_LIMIT_DATABASE_URL=$OWN \
    -e DB_SSLMODE=disable -e REAL_API_GATE=off -e OPENAI_API_KEY= -e REDIS_URL= --entrypoint python "$TAG" "$@" > /tmp/v2faithful-$label.log 2>&1
  local ec=$?; echo "   $label ec=$ec | $(grep -E 'Error|error' /tmp/v2faithful-$label.log | tail -1 | cut -c1-200)"; return $ec; }
run cleanup -m app.scripts.cleanup_duplicate_current_plans --apply || exit 1
run alembic -m alembic upgrade heads || exit 1
say "migrated to $(Q -c 'select version_num from alembic_version')"
run create -m app.scripts.create_missing_tables || exit 1
run provision -m app.scripts.provision_canonical_registry --bootstrap-empty || exit 1
run metadata -m app.services.registry_clinical_metadata --apply || exit 1
run seeds -m app.seeds.run_all || exit 1
run integrity -m app.scripts.check_canonical_registry_integrity
tail -1 /tmp/v2faithful-integrity.log | python3 -c 'import json,sys,collections; d=json.loads(sys.stdin.read()); print("   gate pass", d["pass"], "errors", len(d["errors"]), dict(collections.Counter(e["kind"] for e in d["errors"]))); sys.exit(0 if d["pass"] and not d["errors"] else 1)' || exit 1
say "admission guard as the API role: $(Q -c "select pg_get_userbyid(proowner)||' cfg='||(select count(*) from generation_operations.admission_config) from pg_proc where proname='generation_admission_counts'")"
echo FAITHFUL-PASS
