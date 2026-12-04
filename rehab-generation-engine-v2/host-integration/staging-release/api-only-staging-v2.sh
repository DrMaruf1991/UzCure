#!/usr/bin/env bash
# API-only staging release of the v2 rehab-generation engine (assembled: host 6a240767 + v2 90eef86).
# Mirrors /srv/myrehab/tmp/api-only-staging.sh: mobile keeps its image and is never recreated.
# Adds: unpack the assembled tree; open the declared paid-call gate in app.env (staging keeps
# ENVIRONMENT=development for its demo sign-in and draft policy); restore app.env on rollback.
set -euo pipefail
ROOT=/srv/myrehab; INFRA=$ROOT/infra; ENVN=staging; STACK=$ROOT/env/$ENVN/stack.env; APPENV=$ROOT/env/$ENVN/app.env
COMMIT=90eef86d4f0b11dc59cfada9c424eac6bbb9ff8b; SRC=$ROOT/src/api-v2-90eef86d4f0b; TAG=myrehab-api:v2-${COMMIT:0:12}
TGZ=$ROOT/tmp/api-v2-90eef86d4f0b.tgz
say(){ echo "[$(date -u +%FT%TZ)] $*"; }
compose(){ docker compose --env-file "$STACK" -f "$INFRA/compose/app.yml" "$@"; }
die(){ echo "api-only-staging: $*" >&2; exit 1; }
# A deploy never cuts an admitted plan generation (RC-027): the host's one implementation,
# rsynced to $INFRA/deploy with the compose file (host >= 96ee5074, minimum-host-commit).
compose_stack(){ compose "$@"; }
source "$INFRA/deploy/stop-budget.sh"
probe(){ curl -sk --max-time 20 -o /dev/null -w '%{http_code}' --resolve "$1:443:127.0.0.1" "https://$1$2"; }
MOBILE_BEFORE=$(docker inspect -f '{{.Image}} {{.State.StartedAt}}' myrehab-staging-mobile-1)
say "unpacking $TGZ to $SRC"; rm -rf "$SRC"; mkdir -p "$SRC"; tar -xzf "$TGZ" -C "$SRC"
grep -q "v2_commit=$COMMIT" "$SRC/ASSEMBLY.txt"
say "building $TAG"; docker build -q --build-arg GIT_COMMIT_SHA="$COMMIT" -t "$TAG" "$SRC" >/dev/null
check_image_stop_budget api "$TAG"  # before backup, database steps or any container change
cp -p "$STACK" "$STACK.prev"; cp -p "$APPENV" "$APPENV.prev"
say "backup"; $INFRA/backup/myrehab-backup staging diff >/dev/null
# Pre-switch: boot the candidate on a copy of the live database taken now, with live owners and
# roles (myrehabadmin migrates, myrehab_app serves) after the operator ownership step; every boot
# step must succeed and the registry gate must pass with 0 errors (precheck-faithful.sh).
say "pre-switch: faithful boot on a copy of live staging"
TAG=$TAG ALIGN=1 bash $ROOT/tmp/precheck-faithful.sh | grep -vE '^(BEGIN|COMMIT|ALTER)'
[[ ${PIPESTATUS[0]} == 0 ]] || { say "pre-switch boot failed; staging untouched"; exit 1; }
PSQL(){ docker exec -i myrehab-staging-postgres-1 psql -U postgres -d myrehab_staging -v ON_ERROR_STOP=1 -q "$@"; }
say "operator step on live: guard objects to the migration role (align-guard-ownership.sql)"
PSQL < $ROOT/tmp/align-guard-ownership.sql
# The declared paid-call gate (v2 real_api_gate): staging runs ENVIRONMENT=development.
sed -i -e '/^REAL_API_GATE=/d' -e '/^REAL_API_PURPOSE=/d' -e '/^REAL_API_RUN_ID=/d' -e '/^REAL_API_EXPECTED=/d' -e '/^REAL_API_WHY_NOT_OFFLINE=/d' "$APPENV"
cat >> "$APPENV" <<'EOF'
REAL_API_GATE=on
REAL_API_PURPOSE=staging rehab generation (v2 engine) for doctors' review
REAL_API_RUN_ID=staging-v2-90eef86
REAL_API_EXPECTED=3 generation calls per plan and registry or case embeddings
REAL_API_WHY_NOT_OFFLINE=the deployed staging site generates real plans from live doctor input
EOF
sed -i "s|^API_IMAGE=.*|API_IMAGE=$TAG|" "$STACK"
ok=1
say "starting api $TAG (boot migrates v1149 -> v1185 as myrehabadmin)"; service_up api "$TAG" || ok=0
if (( ok )); then
  for ((i=0;i<1200;i+=5)); do s=$(docker inspect -f '{{.State.Health.Status}}' myrehab-staging-api-1); [[ $s == healthy ]] && break; [[ $s == unhealthy ]] && { ok=0; break; }; sleep 5; done
  [[ $s == healthy ]] || ok=0
fi
(( ok )) && { [[ $(probe api-staging.uzcure.com /health/live) == 200 ]] || ok=0; }
(( ok )) && { docker exec -i myrehab-staging-api-1 python -m app.scripts.check_canonical_registry_integrity --check-media > /tmp/v2-live-gate.json || ok=0; tail -c 300 /tmp/v2-live-gate.json; }
if (( ! ok )); then
  say "FAILED; rolling back api and app.env"; docker logs --tail 80 myrehab-staging-api-1 2>&1 | tail -80
  if [[ $(PSQL -At -c 'select version_num from alembic_version') == v1149_settlement_authority ]]; then
    say "database still at v1149: restoring guard ownership"; PSQL < $ROOT/tmp/restore-guard-ownership.sql
  fi
  cp -p "$STACK.prev" "$STACK"; cp -p "$APPENV.prev" "$APPENV"; service_up api "$(grep '^API_IMAGE=' "$STACK" | cut -d= -f2)" || true
  echo "$(date -u +%FT%TZ) staging api-only FAILED v2-${COMMIT:0:12} (rolled back; database migrated forward, restore from the backup taken above if needed)" >> $ROOT/status/deploys.log; exit 1
fi
echo "$(date -u +%FT%TZ) staging api-only ok v2-${COMMIT:0:12} (v2 engine, host 6a240767) api=$TAG mobile unchanged" >> $ROOT/status/deploys.log
MOBILE_AFTER=$(docker inspect -f '{{.Image}} {{.State.StartedAt}}' myrehab-staging-mobile-1)
say "api running $TAG"; say "mobile before: $MOBILE_BEFORE"; say "mobile after:  $MOBILE_AFTER"
curl -sk --resolve api-staging.uzcure.com:443:127.0.0.1 https://api-staging.uzcure.com/health; echo
