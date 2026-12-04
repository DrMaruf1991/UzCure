#!/usr/bin/env bash
# Rehearse the boot of the assembled backend (host 6a240767 + v2 COMMIT) twice, never touching the
# staging database, API or mobile: own internal network, own throwaway database container, removed
# at the end. Builds the candidate image from the assembled tarball (build only, no deploy).
#   A. a restore of today's staging dump: migrations -> provision -> metadata -> seeds -> integrity gate;
#      expected: gate pass, 0 errors (8ae9713's root: the gate refused 22 rows here at 04479cb).
#   B. an EMPTY database rebuilt by the same boot: the provisioner writes every row from the CSV names
#      and the catalogue instructions after the migrations. Provisioning never approves, so the gate
#      reports canonical_exercise_not_active_approved (expected, by design); the text kinds
#      (name_differs_from_reviewed_catalogue, instruction_differs_from_reviewed_catalogue,
#      uzbek_scripts_diverge, missing_or_invalid_translation) must be 0.
# Usage on uzcure-prod: copy api-v2-<sha12>.tgz to /srv/myrehab/tmp/, then  bash v2-rehearse-catalogue.sh
set -uo pipefail
COMMIT=${COMMIT:-2446b3d1d3ca5c49d3480da5b0f0411157ed4abe}
ROOT=/srv/myrehab; NET=v2rehearse-net; DBC=v2rehearse-db; DBE=v2rehearse-db-empty
TAG=myrehab-api:v2-${COMMIT:0:12}; TGZ=$ROOT/tmp/api-v2-${COMMIT:0:12}.tgz; SRC=$ROOT/src/api-v2-${COMMIT:0:12}
PGIMG=$(docker inspect -f '{{.Config.Image}}' myrehab-staging-postgres-1)
DUMP=$(ls -t $ROOT/backups/staging/dumps/myrehab_staging-*.dump | head -1)
GLOBALS=$(ls -t $ROOT/backups/staging/dumps/globals-*.sql | head -1)
say(){ echo "[$(date -u +%T)] $*"; }
cleanup(){ docker rm -f $DBC $DBE >/dev/null 2>&1; docker network rm $NET >/dev/null 2>&1; }
trap cleanup EXIT
cleanup

say "candidate $COMMIT from $TGZ"
sha256sum "$TGZ"
rm -rf "$SRC"; mkdir -p "$SRC"; tar -xzf "$TGZ" -C "$SRC"
grep -q "v2_commit=$COMMIT" "$SRC/ASSEMBLY.txt" || { echo "ASSEMBLY.txt does not name $COMMIT"; exit 1; }
cat "$SRC/ASSEMBLY.txt"
say "registry CSV sha256 (gate pins f4d4d8e0...): $(sha256sum "$SRC/data/registry-import/exercise_registry_v5_2461.csv" | cut -c1-64)"
docker image inspect "$TAG" >/dev/null 2>&1 || { say "building $TAG"; docker build -q --build-arg GIT_COMMIT_SHA="$COMMIT" -t "$TAG" "$SRC" >/dev/null || exit 1; }
say "image $(docker image inspect -f '{{.Id}}' "$TAG")"

docker network create --internal $NET >/dev/null
start_db(){ docker run -d --name "$1" --network $NET -e POSTGRES_PASSWORD=rehearse -e POSTGRES_DB=myrehab_staging "$PGIMG" >/dev/null
  for _ in $(seq 1 60); do docker exec "$1" pg_isready -U postgres -q && break; sleep 2; done
  docker exec -i "$1" psql -U postgres -q < "$GLOBALS" >/dev/null 2>&1; }
q(){ docker exec "$1" psql -U postgres -d myrehab_staging -Atc "$2"; }
run(){ local db=$1 label=$2; shift 2; local url=postgresql://postgres:rehearse@$db:5432/myrehab_staging
  docker run --rm --network $NET --env-file $ROOT/env/staging/app.env \
    -e DATABASE_URL=$url -e APP_DATABASE_URL=$([ $db = $DBE ] || echo $url) -e RATE_LIMIT_DATABASE_URL=$url -e DB_SSLMODE=disable \
    -e REAL_API_GATE=off -e OPENAI_API_KEY= -e REDIS_URL= -e API_DATABASE_CONTEXT_GUARD=false \
    --entrypoint python $TAG "$@" > /tmp/v2rehearse-$db-$label.log 2>&1
  local ec=$?; echo "   $label ec=$ec | $(tail -1 /tmp/v2rehearse-$db-$label.log | cut -c1-220)"; return $ec; }
boot(){ local db=$1
  run $db cleanup -m app.scripts.cleanup_duplicate_current_plans --apply
  run $db alembic -m alembic upgrade heads || { tail -30 /tmp/v2rehearse-$db-alembic.log; return 1; }
  say "after: revision $(q $db 'select version_num from alembic_version')"
  run $db create -m app.scripts.create_missing_tables || return 1
  run $db provision -m app.scripts.provision_canonical_registry --bootstrap-empty || return 1
  run $db metadata -m app.services.registry_clinical_metadata --apply || return 1
  run $db seeds -m app.seeds.run_all || return 1
  run $db integrity -m app.scripts.check_canonical_registry_integrity
  python3 - "/tmp/v2rehearse-$db-integrity.log" <<'PY'
import collections, json, sys
d = json.loads(open(sys.argv[1]).read().strip().splitlines()[-1])
kinds = collections.Counter(e["kind"] for e in d["errors"])
# Approval and video kinds are not about text; every other kind is (reviewed-text, name parity and
# completeness kinds from app.core.exercise_locale, missing translations or instructions).
NOT_TEXT = {"canonical_exercise_not_active_approved", "duplicate_identity", "missing_exercise", "missing_https_video_base",
            "orphan_video_mapping", "unplayable_internal_video", "unreachable_internal_video",
            "unrecovered_video_marked_playable", "video_both_mapped_and_unrecovered", "video_mapping_mismatch"}
text = {k: n for k, n in kinds.items() if k not in NOT_TEXT}
print("   integrity pass", d["pass"], "errors", len(d["errors"]), dict(kinds))
print("   text-kind errors", sum(text.values()), text, [e for e in d["errors"] if e["kind"] in text][:8])
PY
  say "registry rows $(q $db 'select count(*) from exercise_library')"
  q $db "select exercise_id, display_name->>'ru', display_name->>'uz-Latn', display_name->>'uz-Cyrl' from exercise_library where exercise_id in ('PD_BOXING_001','PD_PWR_MOVES_001') order by 1"; }

[ "${ONLY_B:-}" = 1 ] || {
say "== A: restore of $DUMP"
sha256sum -c "$DUMP.sha256" >/dev/null && say "dump checksum ok"
start_db $DBC
docker exec -i $DBC pg_restore -U postgres -d myrehab_staging --no-owner --role=postgres < "$DUMP" 2> /tmp/v2rehearse-restore.err
say "restore stderr lines: $(wc -l < /tmp/v2rehearse-restore.err)"; head -5 /tmp/v2rehearse-restore.err
say "before: revision $(q $DBC 'select version_num from alembic_version') registry $(q $DBC 'select count(*) from exercise_library') jobs $(q $DBC 'select count(*) from plan_generation_jobs')"
boot $DBC
say "jobs $(q $DBC 'select count(*) from plan_generation_jobs') plans $(q $DBC 'select count(*) from rehab_plans')"

}
say "== B: empty database rebuilt by the boot"
start_db $DBE
boot $DBE
echo REHEARSAL-END
