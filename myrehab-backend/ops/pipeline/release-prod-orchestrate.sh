#!/bin/bash
# Production-only rollout orchestration for latest v1259+v1260 backend & direct-PG engine release.
# Review: release-final-orchestration-review.md
#
# CRITICAL INVARIANTS:
# 1. Production-only: NEVER touches staging, preview, or mobile; NEVER retags shared base tags.
# 2. Correct order: preflight -> backup -> backend-barrier (v1259 adopt + v1260 migration in recovery)
#                   -> cache-provision (format-3 vectors + BOTH immutable legacy snapshots + strict
#                      binding manifest) -> engine (V4_LEGACY_REGISTRY_BINDINGS_FILE, old/new job
#                      read compatibility verified) -> barrier-off.
# 3. Reversible backend rollback via proven minimal rescue image (`backend-rescue`):
#    Unpatched old API (head v1258) cannot boot on live v1259/v1260. A verified minimal rescue image
#    on exact BASE_API_ID with ONLY adopted v1259, frozen v1259 SQL, v1260, and alembic/HEAD (0 app
#    changes) boots cleanly on v1259 or v1260 with 0 registry writes and NO DB downgrade.
#    - On candidate backend failure in `backend-barrier`, script automatically recovers to the
#      verified rescue image under the recovery barrier.
#    - Manual `backend-rollback` switches to the verified rescue image under recovery barrier and
#      restores the kept old engine container if candidate engine was started.
#    - `barrier-off` ONLY lifts the barrier when an explicit compatible pair is verified healthy:
#      (candidate-api + candidate-engine) OR (rescue-api + old-engine) OR unmutated state.
# 4. Multi-epoch / per-job verified legacy binding (engine-legacy-binding-contract.md):
#    NEVER assigns a single V4_LEGACY_REGISTRY_HASH to all 36 pre-registry_hash jobs. Provisions
#    BOTH immutable snapshots (2,326-row 032a7004... and 8,259-row 439b6e1e...) plus strict version-1
#    manifest (V4_LEGACY_REGISTRY_BINDINGS_FILE), and verifies actual old/new job read compatibility
#    (without printing patient data or mutating plans/jobs) before barrier-off.
# 5. Truthful image identity: verifies component, base-image, base-git-revision, overlay-revision,
#    component-content-sha256, non-stale org.opencontainers.image.revision, and runtime image IDs.
# 6. No retired backfills: NEVER runs old alignment_v3 or v1259_registry_source_enrichment.
#
# Phases:
#   preflight -> backup -> backend-barrier -> cache-provision -> engine -> barrier-off
# Recovery / Inspection:
#   status | engine-rollback | backend-rollback
set -euo pipefail

PHASE=${1:?phase required}
RELEASE=${RELEASE:?RELEASE (bundle id) required}
[[ ${CONFIRM:-} == "$RELEASE" ]] || { echo "CONFIRM must equal RELEASE; nothing done" >&2; exit 2; }

# ---- production-only & test-harness isolation guard ------------------------------------------------------
case "${RELEASE,,}" in
  *staging*|*preview*) echo "REFUSED: staging/preview release id '$RELEASE' is forbidden" >&2; exit 2 ;;
esac

if [[ ${ORCH_ISOLATED_TEST_MODE:-0} == 1 ]]; then
  ROOT=${ORCH_ROOT:?ORCH_ROOT required in ORCH_ISOLATED_TEST_MODE=1}
  [[ $ROOT != /srv/myrehab && $ROOT != /srv/myrehab/* ]] || { echo "REFUSED: test mode cannot target /srv/myrehab" >&2; exit 2; }
  DOCKER=${ORCH_DOCKER:-docker}
  CURL=${ORCH_CURL:-curl}
  PGREP=${ORCH_PGREP:-pgrep}
  BACKUP_BIN=${ORCH_BACKUP_BIN:-$ROOT/infra/backup/myrehab-backup}
  DRAIN_POLL_S=${ORCH_DRAIN_POLL_S:-1}
  DRAIN_MAX_POLLS=${ORCH_DRAIN_MAX_POLLS:-5}
  HEALTH_POLL_S=${ORCH_HEALTH_POLL_S:-1}
  HEALTH_MAX_WAIT_S=${ORCH_HEALTH_MAX_WAIT_S:-10}
  ENGINE_HEALTH_WAIT_S=${ORCH_ENGINE_HEALTH_WAIT_S:-10}
else
  for _v in ORCH_ROOT ORCH_DOCKER ORCH_CURL ORCH_PGREP ORCH_BACKUP_BIN ORCH_DRAIN_POLL_S ORCH_DRAIN_MAX_POLLS ORCH_HEALTH_POLL_S ORCH_HEALTH_MAX_WAIT_S ORCH_ENGINE_HEALTH_WAIT_S; do
    [[ -z ${!_v:-} ]] || { echo "REFUSED: $_v requires ORCH_ISOLATED_TEST_MODE=1" >&2; exit 2; }
  done
  ROOT=/srv/myrehab
  DOCKER=docker
  CURL=curl
  PGREP=pgrep
  BACKUP_BIN=$ROOT/infra/backup/myrehab-backup
  DRAIN_POLL_S=15
  DRAIN_MAX_POLLS=120        # 30 min max wait for natural zero before touching anything
  HEALTH_POLL_S=5
  HEALTH_MAX_WAIT_S=900
  ENGINE_HEALTH_WAIT_S=600
fi

# ---- measured production facts (release-latest-probe-01..03, 2026-11-29) ---------------------------------
C=$ROOT/infra/compose
ENVD=$ROOT/env/prod
API=myrehab-prod-api-1
PG=myrehab-prod-postgres-1
DB=myrehab
API_HOST=api.uzcure.com
V4=uzcure-v4-prod-api
V4PG=uzcure-v4-prod-pg
V4D=$ROOT/data/prod/uzcure-v4
V4_NET=uzcure-v4-prod
PLATFORM_NET=myrehab-prod_internal
V4_DATA_VOL=uzcure-v4-prod-data

BASE_API_ID=${BASE_API_ID:-sha256:9beb59a85ce99dd42783e0714e4e4fa7af3045da3fe2d156894e5d3587fe7c25}
BASE_API_GIT_REV=${BASE_API_GIT_REV:-2668427e497310f167266de4b35e2ca41705594f}
BASE_ENGINE_ID=${BASE_ENGINE_ID:-sha256:c557607e150d68eb0cc3b8488209bcdf8b95bb3292a646abba54c8dd681e5254}
BASE_ENGINE_GIT_REV=${BASE_ENGINE_GIT_REV:-5ceb33013b1a88e7b3a76363d5c32fce2c4a8e34}
BASE_API_TAG=${BASE_API_TAG:-myrehab-api:prod-remove-education-9384a1a2}
LIVE_HEAD=${LIVE_HEAD:-v1259_clinical_exercise_knowledge_v2}
TARGET_HEAD=${TARGET_HEAD:-v1260_exercise_registry_dose_receipts}

LEGACY_OLD_HASH=${LEGACY_OLD_HASH:-032a700446cde8c9913474188cc618227d6df3880f627c246fbf6a7c9de9bc54}
LEGACY_LATEST_HASH=${LEGACY_LATEST_HASH:-439b6e1e5d6c0746aec2a5e6fa945342e46845125561c1f434e9aaf34dff548f}
LEGACY_BINDINGS_VOL_PATH=${LEGACY_BINDINGS_VOL_PATH:-/data/legacy-registry-bindings.json}
LEGACY_LATEST_JOB_ID=${LEGACY_LATEST_JOB_ID:-394c83ccfd524de9ac9ecad183e13768}
EXPECT_LEGACY_JOB_COUNT=${EXPECT_LEGACY_JOB_COUNT:-36}
MEDIA_PRINCIPAL_JOB_ID=${MEDIA_PRINCIPAL_JOB_ID:-808de5892b044293a39fdc7a2829a131}

# Separate BEFORE (preflight/backup/rescue) vs AFTER (post-cutover/engine/barrier-off) expectations.
# Never compares AFTER clinical counts in preflight. Defaults preserve v1260 baseline while allowing
# future v1261 releases to parameterize BEFORE and AFTER counts independently via RELEASE_MANIFEST_FILE.
BEFORE_EXPECT_TOTAL_ROWS=${BEFORE_EXPECT_TOTAL_ROWS:-${EXPECT_TOTAL_ROWS:-10539}}
BEFORE_EXPECT_OFFERABLE_ROWS=${BEFORE_EXPECT_OFFERABLE_ROWS:-${EXPECT_OFFERABLE_ROWS:-8259}}
BEFORE_EXPECT_VIDEO_COUNT=${BEFORE_EXPECT_VIDEO_COUNT:-${EXPECT_VIDEO_COUNT:-957}}
BEFORE_EXPECT_IDENTITY_SHA256=${BEFORE_EXPECT_IDENTITY_SHA256:-${EXPECT_IDENTITY_SHA256:-c50b278d34f92b3970d5f654427b77a25ec012cdaabbae3b7c4c4cedc003b43a}}
BEFORE_EXPECT_ROWJSON_SHA256=${BEFORE_EXPECT_ROWJSON_SHA256:-${EXPECT_ROWJSON_SHA256:-2e47e3a034346718751428fd11ca05f38472e70d9f2603d050807acd31b156c6}}
BEFORE_EXPECT_FINGERPRINT_SHA256=${BEFORE_EXPECT_FINGERPRINT_SHA256:-${EXPECT_FINGERPRINT_SHA256:-cca06b9da72b201ffea58929b78f4b57c2c5f036d7dc9d99460f425d0cac9f1f}}

AFTER_EXPECT_TOTAL_ROWS=${AFTER_EXPECT_TOTAL_ROWS:-$BEFORE_EXPECT_TOTAL_ROWS}
AFTER_EXPECT_OFFERABLE_ROWS=${AFTER_EXPECT_OFFERABLE_ROWS:-$BEFORE_EXPECT_OFFERABLE_ROWS}
AFTER_EXPECT_MIN_VIDEOS=${AFTER_EXPECT_MIN_VIDEOS:-$BEFORE_EXPECT_VIDEO_COUNT}
ALLOW_PLANNED_DATA_DELTA=${ALLOW_PLANNED_DATA_DELTA:-0}
PRIVILEGED_GRANT_TABLES=${PRIVILEGED_GRANT_TABLES:-exercise_relationships,exercise_registry_sync_state}
PRIVILEGED_GRANT_ROLE=${PRIVILEGED_GRANT_ROLE:-myrehab_app}
CORRECTIONS_DB_ROLE=${CORRECTIONS_DB_ROLE:-myrehabadmin}
PRIV_LEASE_FILE=${PRIV_LEASE_FILE:-$ROOT/locks/graph-privilege-lease.json}

# Optional immutable CI-stamped manifest loader (overrides defaults cleanly; fail-closed on non-prod).
if [[ -n ${RELEASE_MANIFEST_FILE:-} ]]; then
  [[ -f $RELEASE_MANIFEST_FILE ]] || { echo "REFUSED: RELEASE_MANIFEST_FILE not found: $RELEASE_MANIFEST_FILE" >&2; exit 2; }
  _PY_TMP=$(command -v python3 || command -v python || true)
  [[ -n $_PY_TMP ]] || { echo "python3/python required to load RELEASE_MANIFEST_FILE" >&2; exit 2; }
  eval "$("$_PY_TMP" - "$RELEASE_MANIFEST_FILE" <<'PY'
import json, shlex, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
if doc.get("target_environment") != "prod":
    raise SystemExit("REFUSED: manifest target_environment must be 'prod'")
al = doc.get("alembic") or {}
bf = doc.get("before_expectations") or {}
af = doc.get("after_expectations") or {}
mg = doc.get("media_gate") or {}
lb = doc.get("legacy_bindings") or {}
pg = doc.get("privileged_grants") or {}
bi = doc.get("base_images") or {}
pairs = {
    "LIVE_HEAD": al.get("expected_live_head"),
    "TARGET_HEAD": al.get("target_head"),
    "BASE_API_ID": bi.get("backend_base_image"),
    "BASE_API_GIT_REV": bi.get("backend_base_git_revision"),
    "BASE_API_TAG": bi.get("backend_base_tag"),
    "BASE_ENGINE_ID": bi.get("engine_base_image"),
    "BASE_ENGINE_GIT_REV": bi.get("engine_base_git_revision"),
    "BEFORE_EXPECT_TOTAL_ROWS": bf.get("total_rows"),
    "BEFORE_EXPECT_OFFERABLE_ROWS": bf.get("offerable_rows"),
    "BEFORE_EXPECT_VIDEO_COUNT": bf.get("video_count"),
    "BEFORE_EXPECT_IDENTITY_SHA256": bf.get("identity_sha256"),
    "BEFORE_EXPECT_ROWJSON_SHA256": bf.get("rowjson_sha256"),
    "BEFORE_EXPECT_FINGERPRINT_SHA256": bf.get("fingerprint_sha256"),
    "AFTER_EXPECT_TOTAL_ROWS": af.get("total_rows"),
    "AFTER_EXPECT_OFFERABLE_ROWS": af.get("offerable_rows"),
    "AFTER_EXPECT_MIN_VIDEOS": af.get("min_reviewed_videos"),
    "ALLOW_PLANNED_DATA_DELTA": 1 if af.get("allow_planned_data_delta") else 0,
    "MEDIA_PRINCIPAL_JOB_ID": mg.get("principal_job_id"),
    "EXPECT_LEGACY_JOB_COUNT": lb.get("expected_legacy_job_count"),
    "LEGACY_BINDINGS_VOL_PATH": lb.get("manifest_vol_path"),
    "PRIVILEGED_GRANT_ROLE": pg.get("runtime_role"),
    "PRIVILEGED_GRANT_TABLES": ",".join(pg.get("tables") or []) if pg.get("tables") else None,
}
for k, v in pairs.items():
    if v is not None and v != "":
        print(f"{k}={shlex.quote(str(v))}")
PY
)"
fi

API_STOP_BUDGET_S=540       # app.prod-release.yml stop_grace_period; start.sh graceful 410s / drain 380s
BUNDLE=$ROOT/registry-releases/$RELEASE
STATE=$BUNDLE/state
LOG=$STATE/orchestration.log
V4_OLD_KEEP=$V4.pre-$RELEASE
API_TAG=${API_TAG:-uzcure-registry-backend:$RELEASE}
RESCUE_API_TAG=${RESCUE_API_TAG:-uzcure-registry-backend-rescue:$RELEASE}
ENGINE_TAG=${ENGINE_TAG:-uzcure-registry-engine:$RELEASE}

case "${API_TAG,,} ${RESCUE_API_TAG,,} ${ENGINE_TAG,,}" in
  *staging*|*preview*) echo "REFUSED: staging/preview image tags are forbidden" >&2; exit 2 ;;
esac

mkdir -p "$STATE" "$ROOT/locks"
chmod 0700 "$STATE" 2>/dev/null || true
if command -v flock >/dev/null 2>&1; then
  exec 9>"$ROOT/locks/prod-registry-release.lock"
  flock -n 9 || { echo "another release run holds the lock" >&2; exit 2; }
fi

say()   { echo "[$(date -u +%FT%TZ)] $PHASE: $*" | tee -a "$LOG"; }
die()   { say "STOP: $*"; exit 1; }
done_() { date -u +%FT%TZ > "$STATE/$1.done"; say "phase $1 recorded"; }
need()  { [[ -f $STATE/$1.done ]] || die "phase '$1' has not completed"; }
not()   { [[ ! -f $STATE/$1.done ]] || die "phase '$1' already completed"; }

dc() { "$DOCKER" compose --env-file "$ENVD/stack.env" -f "$C/app.yml" -f "$C/app.prod-release.yml" "$@"; }

psql_ro() {
  "$DOCKER" exec -u postgres -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=120000' \
    "$PG" psql -d "$DB" -X -At -v ON_ERROR_STOP=1 "$@"
}
psql_ro_stdin() {
  "$DOCKER" exec -i -u postgres -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=120000' \
    "$PG" psql -d "$DB" -X -At -v ON_ERROR_STOP=1 "$@"
}
psql_priv_stdin() {
  # Existing privileged postgres superuser channel (same path as /srv/myrehab/infra/bootstrap/db-roles.sh).
  # Required for frozen v1259 postgres-owned tables & SERIAL sequences because myrehabadmin is NOSUPERUSER.
  "$DOCKER" exec -i -u postgres "$PG" psql -U postgres -d "$DB" -X -At -v ON_ERROR_STOP=1 "$@"
}
revision() { psql_ro -c "select version_num from alembic_version"; }

env_get() { sed -n "s/^$2=//p" "$1" | tail -1; }
env_set() {
  local f=$1 k=$2 v=$3 t
  [[ $(grep -c "^$k=" "$f") == 1 ]] || die "$f: $k must appear exactly once"
  t=$(mktemp "$f.XXXXXX")
  chmod --reference="$f" "$t" 2>/dev/null || true
  chown --reference="$f" "$t" 2>/dev/null || true
  sed "s|^$k=.*|$k=$v|" "$f" > "$t"
  mv "$t" "$f"
}

PY=$(command -v python3 || command -v python || true)
[[ -n $PY ]] || { echo "python3/python is required" >&2; exit 2; }

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    "$PY" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"
  fi
}

canonical_jsonl_sha256() {
  "$PY" - "$1" <<'PY'
import hashlib, json, sys
rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
if not rows:
    raise SystemExit("empty snapshot")
seen = set()
for r in rows:
    eid = r.get("exercise_id")
    if not isinstance(eid, str) or not eid.strip() or eid in seen:
        raise SystemExit(f"invalid or duplicate exercise_id: {eid!r}")
    seen.add(eid)
raw_sorted = sorted(rows, key=lambda r: r["exercise_id"])
payload = "\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in raw_sorted)
print(hashlib.sha256(payload.encode("utf-8")).hexdigest())
PY
}

validate_legacy_bindings_manifest() {
  "$PY" - "$1" "$LEGACY_OLD_HASH" "$LEGACY_LATEST_HASH" "$LEGACY_LATEST_JOB_ID" <<'PY'
import datetime as dt, json, re, sys
path, old_h, new_h, latest_job_id = sys.argv[1:5]
hex64 = re.compile(r"^[0-9a-f]{64}$")
doc = json.loads(open(path, encoding="utf-8").read())
if not isinstance(doc, dict) or doc.get("version") is not 1 or type(doc.get("version")) is not int:
    raise SystemExit("manifest version must be integer 1")
allowed_top = {"version", "jobs", "epochs", "notes"}
if set(doc.keys()) - allowed_top:
    raise SystemExit(f"unexpected top-level keys: {sorted(set(doc.keys()) - allowed_top)}")
jobs = doc.get("jobs") or []
epochs = doc.get("epochs") or []
if not isinstance(jobs, list) or not isinstance(epochs, list) or not jobs or not epochs:
    raise SystemExit("manifest must declare non-empty jobs and epochs")
seen_jobs = set()
found_latest_job = False
for j in jobs:
    if set(j.keys()) - {"job_id", "request_key", "created_at", "registry_hash", "provenance"}:
        raise SystemExit(f"unexpected job keys: {sorted(j.keys())}")
    jid = j.get("job_id")
    if not isinstance(jid, str) or not jid.strip() or jid in seen_jobs:
        raise SystemExit(f"invalid/duplicate job_id: {jid!r}")
    seen_jobs.add(jid)
    if not isinstance(j.get("request_key"), str) or not j["request_key"].strip():
        raise SystemExit(f"invalid request_key for {jid}")
    dt.datetime.fromisoformat(j["created_at"].replace("Z", "+00:00"))
    if not hex64.match(j.get("registry_hash", "")):
        raise SystemExit(f"invalid registry_hash for {jid}")
    if jid == latest_job_id:
        if j["registry_hash"] != new_h:
            raise SystemExit(f"job {latest_job_id} must bind to {new_h}, got {j['registry_hash']}")
        found_latest_job = True
if not found_latest_job:
    raise SystemExit(f"manifest missing required per-job binding for {latest_job_id}")
intervals = []
seen_epochs = set()
found_old_epoch = False
for e in epochs:
    if set(e.keys()) - {"name", "created_at_from", "created_at_to", "registry_hash", "provenance"}:
        raise SystemExit(f"unexpected epoch keys: {sorted(e.keys())}")
    name = e.get("name")
    if not isinstance(name, str) or not name.strip() or name in seen_epochs:
        raise SystemExit(f"invalid/duplicate epoch name: {name!r}")
    seen_epochs.add(name)
    t0 = dt.datetime.fromisoformat(e["created_at_from"].replace("Z", "+00:00"))
    t1 = dt.datetime.fromisoformat(e["created_at_to"].replace("Z", "+00:00"))
    if t0 > t1:
        raise SystemExit(f"epoch {name}: created_at_from > created_at_to")
    if not hex64.match(e.get("registry_hash", "")):
        raise SystemExit(f"invalid registry_hash for epoch {name}")
    if e["registry_hash"] == old_h:
        found_old_epoch = True
    intervals.append((t0, t1, name))
if not found_old_epoch:
    raise SystemExit(f"manifest missing closed epoch binding for {old_h}")
intervals.sort()
for i in range(1, len(intervals)):
    if intervals[i][0] <= intervals[i - 1][1]:
        raise SystemExit(f"overlapping epochs: {intervals[i - 1][2]} and {intervals[i][2]}")
print("ok")
PY
}

wait_healthy() {
  local c=$1 max_s=$2 s i steps
  steps=$(( max_s / HEALTH_POLL_S ))
  (( steps < 1 )) && steps=1
  for i in $(seq 1 "$steps"); do
    s=$("$DOCKER" inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null || true)
    [[ $s == healthy ]] && return 0
    [[ $s == unhealthy ]] && return 1
    sleep "$HEALTH_POLL_S"
  done
  return 1
}

probe_live() {
  "$CURL" -sk --max-time 20 -o /dev/null -w '%{http_code}' --resolve "$API_HOST:443:127.0.0.1" "https://$API_HOST/health/live"
}

api_mode() {
  "$DOCKER" exec "$API" python -c "from app.features.plan_generation.infrastructure.operational_mode import operational_mode; print(operational_mode())"
}

engine_meta() {
  "$DOCKER" exec -i "$API" python - <<'PY'
import json, urllib.request
from app.features.plan_generation.settings import get_plan_v2_settings
s = get_plan_v2_settings()
r = urllib.request.Request(s.UZCURE_V4_URL.rstrip('/') + '/v1/meta',
                           headers={'Authorization': 'Bearer ' + s.UZCURE_V4_TOKEN})
m = json.load(urllib.request.urlopen(r, timeout=20))
reg = m.get('registry') or {}
ident = m.get('identity') or {}
st = m.get('settings') or {}
ld = m.get('load') or {}
lb = reg.get('legacy_bindings') or {}
print(json.dumps({
    'in_progress': ld.get('in_progress'),
    'content_hash': reg.get('content_hash'),
    'rows': reg.get('rows'),
    'vectors_ready': reg.get('vectors_ready'),
    'integrity_ok': reg.get('integrity_ok'),
    'sync_source': reg.get('sync_source'),
    'last_sync_error': reg.get('last_sync_error'),
    'registry_source': st.get('registry_source'),
    'registry_receipt_capability': st.get('registry_receipt_capability'),
    'legacy_registry_bindings_file': st.get('legacy_registry_bindings_file'),
    'legacy_registry_hash': st.get('legacy_registry_hash'),
    'legacy_bindings_mode': lb.get('mode'),
    'legacy_bindings_error': lb.get('error'),
    'legacy_bindings_jobs': lb.get('jobs'),
    'legacy_bindings_epochs': lb.get('epochs'),
    'legacy_bindings_sha256': lb.get('sha256'),
    'image_id': ident.get('image_id'),
    'commit': ident.get('commit'),
    'engine_version': m.get('engine_version'),
}))
PY
}

jget() { "$PY" -c 'import json,sys; v=json.loads(sys.argv[1]).get(sys.argv[2]); print("" if v is None else v)' "$1" "$2"; }

zero_jobs() {
  local n m
  [[ -f $BUNDLE/release-zero-jobs-check.sql ]] || { say "missing $BUNDLE/release-zero-jobs-check.sql"; return 1; }
  n=$("$DOCKER" exec -i -u postgres "$PG" psql -d "$DB" -X -At -v ON_ERROR_STOP=1 < "$BUNDLE/release-zero-jobs-check.sql" | grep -E '^[0-9]+$' | tail -1)
  [[ $n == 0 ]] || { say "plan_generation_jobs in flight: ${n:-unreadable}"; return 1; }
  m=$(engine_meta) || { say "engine meta unreadable"; return 1; }
  [[ $(jget "$m" in_progress) == 0 ]] || { say "engine in_progress: $(jget "$m" in_progress)"; return 1; }
}

barrier_is_on() {
  [[ $(env_get "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE) == recovery && $(api_mode) == recovery ]]
}
require_barrier() {
  barrier_is_on || die "barrier is not ON in app.env AND in the running API process"
  zero_jobs || die "work in flight under the barrier"
}

layers() { "$DOCKER" image inspect -f '{{join .RootFS.Layers " "}}' "$1"; }
built_on() {
  local b n
  b=$(layers "$2")
  n=$(layers "$1")
  [[ -n $b && $n == "$b "* ]]
}

img_label() {
  "$DOCKER" image inspect -f "{{index .Config.Labels \"$2\"}}" "$1" 2>/dev/null || true
}

recreate_api() {
  dc up -d --no-deps --force-recreate api >>"$LOG" 2>&1 || return 1
  wait_healthy "$API" "$HEALTH_MAX_WAIT_S" || return 1
  [[ $("$DOCKER" inspect -f '{{.Config.StopTimeout}}' "$API") == "$API_STOP_BUDGET_S" ]] || return 1
  [[ $(probe_live) == 200 ]]
}

query_registry_digest() {
  psql_ro_stdin <<'SQL'
select 'TOTAL_ROWS=' || count(*) from exercise_library;
select 'OFFERABLE_ROWS=' || count(*) from exercise_library where is_active is true and approval_status='approved';
select 'NULL_APPROVAL=' || count(*) from exercise_library where approval_status is null;
select 'VERSION_SUM=' || coalesce(sum(version),0) from exercise_library;
select 'VIDEO_COUNT=' || count(*) from exercise_library where is_active is true and approval_status='approved' and video_managed_object_id is not null;
select 'IDENTITY_SHA256=' || encode(sha256(convert_to(string_agg(exercise_id||':'||id||':'||coalesce(version::text,'0')||':'||coalesce(updated_at::text,''), '|' order by exercise_id),'UTF8')),'hex') from exercise_library;
select 'ROWJSON_SHA256=' || encode(sha256(convert_to(string_agg(md5(row_to_json(e)::text), '' order by exercise_id),'UTF8')),'hex') from exercise_library e;
select 'FINGERPRINT_SHA256=' || encode(sha256(convert_to(string_agg(exercise_id||':'||coalesce(version::text,'0')||':'||coalesce(updated_at::text,'')||':0:', '|' order by exercise_id),'UTF8')),'hex')
  from exercise_library where is_active is true and approval_status='approved';
SQL
}

verify_registry_against() {
  local expected_file=$1 cur k exp got bad=0
  cur=$(query_registry_digest) || { say "cannot query registry digest"; return 1; }
  for k in TOTAL_ROWS OFFERABLE_ROWS NULL_APPROVAL VERSION_SUM VIDEO_COUNT IDENTITY_SHA256 ROWJSON_SHA256 FINGERPRINT_SHA256; do
    exp=$(sed -n "s/^$k=//p" "$expected_file" | tail -1)
    got=$(printf '%s\n' "$cur" | sed -n "s/^$k=//p" | tail -1)
    if [[ -z $exp || $got != "$exp" ]]; then
      say "DRIFT DETECTED on $k: expected=$exp actual=$got"
      bad=1
    fi
  done
  (( bad == 0 ))
}

verify_ro_grants() {
  local expect_receipts=$1 out
  out=$(psql_ro_stdin <<'SQL'
select 'RO_CFG=' || coalesce(array_to_string(rolconfig,';'),'') from pg_roles where rolname='uzcure_v4_registry_ro';
select 'RO_AUDIT=' || has_table_privilege('uzcure_v4_registry_ro','public.audit_logs','SELECT');
select 'RO_EX_SEL=' || has_table_privilege('uzcure_v4_registry_ro','public.exercise_library','SELECT');
select 'RO_WRITABLE=' || count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace
  where n.nspname='public' and c.relkind in ('r','p')
    and has_table_privilege('uzcure_v4_registry_ro', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE');
select 'RECEIPTS_TABLE=' || coalesce(to_regclass('public.exercise_registry_dose_receipts')::text,'<absent>');
SQL
  ) || return 1
  local cfg aud ex wr tbl rsel
  cfg=$(printf '%s\n' "$out" | sed -n 's/^RO_CFG=//p')
  aud=$(printf '%s\n' "$out" | sed -n 's/^RO_AUDIT=//p')
  ex=$(printf '%s\n' "$out" | sed -n 's/^RO_EX_SEL=//p')
  wr=$(printf '%s\n' "$out" | sed -n 's/^RO_WRITABLE=//p')
  tbl=$(printf '%s\n' "$out" | sed -n 's/^RECEIPTS_TABLE=//p')
  [[ $cfg == *default_transaction_read_only=on* ]] || { say "uzcure_v4_registry_ro missing default_transaction_read_only=on ($cfg)"; return 1; }
  # PostgreSQL boolean-to-text concatenation emits false/true; standalone psql
  # booleans (the receipt query below) instead emit f/t. Reject unknown values.
  [[ $aud == false ]] || { say "SECURITY: audit_logs SELECT absence not verified ($aud)"; return 1; }
  [[ $ex == true ]] || { say "exercise_library SELECT not verified ($ex)"; return 1; }
  [[ $wr == 0 ]] || { say "SECURITY: uzcure_v4_registry_ro has write privilege on $wr table(s)"; return 1; }
  if [[ $expect_receipts == present ]]; then
    [[ $tbl != '<absent>' ]] || { say "public.exercise_registry_dose_receipts is absent after v1260"; return 1; }
    rsel=$(psql_ro -c "select has_table_privilege('uzcure_v4_registry_ro','public.exercise_registry_dose_receipts','SELECT')")
    [[ $rsel == t ]] || { say "uzcure_v4_registry_ro lacks SELECT on exercise_registry_dose_receipts"; return 1; }
  else
    [[ $tbl == '<absent>' ]] || { say "public.exercise_registry_dose_receipts already exists before v1260 ($tbl)"; return 1; }
  fi
}

apply_v1259_privileged_grants() {
  # Idempotent, scoped postgres-superuser table (SELECT, INSERT, UPDATE) + SERIAL sequence (USAGE) grants
  # for postgres-owned v1259 tables (exercise_relationships, exercise_registry_sync_state).
  # Never uses non-owner myrehabadmin; never performs overbroad REVOKE of needed existing rights.
  local sql_payload
  sql_payload=$("$PY" - "$PRIVILEGED_GRANT_TABLES" "$PRIVILEGED_GRANT_ROLE" <<'PY'
import re, sys
ident = re.compile(r"^[a-z_][a-z0-9_]*$")
tables = [t.strip() for t in sys.argv[1].split(",") if t.strip()]
role = sys.argv[2].strip()
if not tables or not ident.match(role) or role == "postgres":
    raise SystemExit("invalid privileged grant tables or runtime role")
for t in tables:
    if not ident.match(t):
        raise SystemExit(f"invalid table identifier: {t!r}")
arr = ", ".join(f"'{t}'" for t in tables)
print(f"""DO $$
DECLARE
    tbl text;
    seq_name text;
    seq_schema text;
    seq_rel text;
BEGIN
    IF current_user <> 'postgres' THEN
        RAISE EXCEPTION 'REFUSED: privileged v1259 grants require postgres superuser, got %', current_user;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
        RAISE EXCEPTION 'REFUSED: runtime role {role} does not exist';
    END IF;
    FOREACH tbl IN ARRAY ARRAY[{arr}] LOOP
        IF to_regclass('public.' || tbl) IS NULL THEN
            RAISE EXCEPTION 'REFUSED: required v1259 table public.% does not exist', tbl;
        END IF;
        EXECUTE format('GRANT SELECT, INSERT, UPDATE ON TABLE public.%I TO %I', tbl, '{role}');
        seq_name := pg_get_serial_sequence('public.' || tbl, 'id');
        IF seq_name IS NULL THEN
            RAISE EXCEPTION 'REFUSED: SERIAL sequence for public.%.id not found', tbl;
        END IF;
        seq_schema := split_part(seq_name, '.', 1);
        seq_rel := split_part(seq_name, '.', 2);
        EXECUTE format('GRANT USAGE ON SEQUENCE %I.%I TO %I', seq_schema, seq_rel, '{role}');
    END LOOP;
END$$;
SELECT 'PRIVILEGED_GRANTS_APPLIED';""")
PY
  ) || { say "failed to render privileged grant SQL"; return 1; }
  printf '%s\n' "$sql_payload" | psql_priv_stdin >>"$LOG" 2>&1 || { say "privileged postgres grant execution failed"; return 1; }
}

verify_v1259_runtime_grants() {
  # Strictly read-only verification of runtime table (SIU) + SERIAL sequence (USAGE) privileges.
  local out
  out=$("$PY" - "$PRIVILEGED_GRANT_TABLES" "$PRIVILEGED_GRANT_ROLE" <<'PY'
import re, sys
ident = re.compile(r"^[a-z_][a-z0-9_]*$")
tables = [t.strip() for t in sys.argv[1].split(",") if t.strip()]
role = sys.argv[2].strip()
for t in tables:
    if not ident.match(t):
        raise SystemExit(f"invalid table identifier: {t!r}")
if not ident.match(role):
    raise SystemExit(f"invalid role: {role!r}")
arr = ", ".join(f"'{t}'" for t in tables)
print(f"""DO $$
DECLARE
    tbl text;
    seq_name text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[{arr}] LOOP
        IF to_regclass('public.' || tbl) IS NULL THEN
            RAISE EXCEPTION 'MISSING TABLE: public.%', tbl;
        END IF;
        IF NOT has_table_privilege('{role}', 'public.' || tbl, 'SELECT')
           OR NOT has_table_privilege('{role}', 'public.' || tbl, 'INSERT')
           OR NOT has_table_privilege('{role}', 'public.' || tbl, 'UPDATE') THEN
            RAISE EXCEPTION 'MISSING TABLE GRANT: {role} lacks SELECT/INSERT/UPDATE on public.%', tbl;
        END IF;
        seq_name := pg_get_serial_sequence('public.' || tbl, 'id');
        IF seq_name IS NULL OR NOT has_sequence_privilege('{role}', seq_name, 'USAGE') THEN
            RAISE EXCEPTION 'MISSING SEQUENCE USAGE: {role} lacks USAGE on %', coalesce(seq_name, '<null>');
        END IF;
    END LOOP;
END$$;
SELECT 'V1259_GRANTS_OK';""")
PY
  ) || return 1
  printf '%s\n' "$out" | psql_ro_stdin | grep -qx 'V1259_GRANTS_OK'
}

verify_strict_bound_media() {
  # COORDINATOR_FINAL_MEDIA_GATE.md: production has no LIBRARY_MEDIA_ACTOR; unbound --check reports
  # UNMEASURED. Resolves (doctor_id, clinic_id) read-only from synthetic MEDIA_PRINCIPAL_JOB_ID
  # (never printing principal IDs), calls deployed verify(strict=True, principal=...) directly
  # (zero monkeypatching), and asserts state=CONSISTENT + reviewed/resolvable counts.
  local out rc=0
  out=$("$DOCKER" exec -i -e PYTHONDONTWRITEBYTECODE=1 -e 'PGOPTIONS=-c default_transaction_read_only=on' "$API" python -B - "$MEDIA_PRINCIPAL_JOB_ID" <<'PY'
import sys
from sqlalchemy import text
from app.db.database import SessionLocal
from app.scripts.library_media import verify
jid = sys.argv[1]
with SessionLocal() as db:
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
    principal = tuple(db.execute(text("SELECT doctor_id, clinic_id FROM plan_generation_jobs WHERE id = :id"), {"id": jid}).one())
    db.rollback()
raise SystemExit(verify(strict=True, principal=principal))
PY
  ) || rc=$?
  printf '%s\n' "$out" >>"$LOG"
  [[ $rc == 0 ]] || { say "strict principal-bound library_media.verify exited $rc"; return 1; }
  local eval_out eval_rc=0
  eval_out=$(MEDIA_VERIFY_RAW="$out" "$PY" - "$AFTER_EXPECT_MIN_VIDEOS" <<'PY' 2>&1
import json, os, sys
min_videos = int(sys.argv[1])
records = []
for line in os.environ.get("MEDIA_VERIFY_RAW", "").splitlines():
    s = line.strip()
    if not s.startswith("{"):
        continue
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        continue
    if isinstance(obj, dict) and isinstance(obj.get("library_media_verification"), dict):
        records.append(obj["library_media_verification"])
if not records:
    raise SystemExit("media verification emitted no library_media_verification JSON record")
for r in records:
    if r.get("state") != "CONSISTENT":
        raise SystemExit(f"media verification state={r.get('state')!r} (expected CONSISTENT; UNMEASURED refused)")
    reviewed = int(r.get("reviewed_offerable", -1))
    resolvable = int(r.get("resolvable", -1))
    if reviewed < min_videos:
        raise SystemExit(f"media reviewed_offerable={reviewed} < expected minimum {min_videos}")
    if resolvable != reviewed:
        raise SystemExit(f"media resolvable={resolvable} != reviewed_offerable={reviewed}")
    if int(r.get("without_approved_association", -1)) != 0:
        raise SystemExit(f"media without_approved_association={r.get('without_approved_association')} != 0")
    if int(r.get("associations_without_object", -1)) != 0:
        raise SystemExit(f"media associations_without_object={r.get('associations_without_object')} != 0")
print("MEDIA_STRICT_BOUND_OK", records[-1]["reviewed_offerable"])
PY
  ) || eval_rc=$?
  say "media verification: $eval_out"
  [[ $eval_rc == 0 ]]
}

verify_backend_image_alembic() {
  local tag=$1
  local cand_head has_v1259 has_v1260 has_retired
  cand_head=$("$DOCKER" run --rm --entrypoint sh "$tag" -c 'cat alembic/HEAD 2>/dev/null | tr -d "[:space:]"' 2>/dev/null || true)
  [[ $cand_head == "$TARGET_HEAD" ]] || { say "$tag alembic/HEAD is '$cand_head', expected '$TARGET_HEAD'"; return 1; }
  has_v1259=$("$DOCKER" run --rm --entrypoint sh "$tag" -c 'test -f alembic/versions/v1259_clinical_exercise_knowledge_v2.py && echo yes || echo no' 2>/dev/null || echo no)
  has_v1260=$("$DOCKER" run --rm --entrypoint sh "$tag" -c 'test -f alembic/versions/v1260_exercise_registry_dose_receipts.py && echo yes || echo no' 2>/dev/null || echo no)
  has_retired=$("$DOCKER" run --rm --entrypoint sh "$tag" -c 'test -f alembic/versions/v1259_registry_source_enrichment.py && echo yes || echo no' 2>/dev/null || echo yes)
  [[ $has_v1259 == yes ]] || { say "$tag missing adopted v1259_clinical_exercise_knowledge_v2.py"; return 1; }
  [[ $has_v1260 == yes ]] || { say "$tag missing v1260_exercise_registry_dose_receipts.py"; return 1; }
  [[ $has_retired == no ]] || { say "$tag still contains retired v1259_registry_source_enrichment.py"; return 1; }
}

verify_legacy_job_read_compat() {
  # Strictly read-only, zero-DB-write compatibility verification using REAL uzcure_v4 APIs:
  # - Streams uzcure_v4_jobs.result read-only from $V4PG (PGOPTIONS='-c default_transaction_read_only=on').
  # - NEVER instantiates PostgresStore (whose recover_stale in Service.__init__ mutates jobs!).
  # - Instantiates REAL uzcure_v4.service.Service(Settings(...), _VerifiedReadOnlyRegistry(...), MemoryStore())
  #   with explicit hash-verified snapshot context in /data.
  # - Verifies ALL missing-hash legacy jobs (count == EXPECT_LEGACY_JOB_COUNT, e.g. 36) via REAL
  #   svc._resolve_job_registry(job) + REAL uzcure_v4.service._job_exercise_ids(job) (checks nested
  #   plan.phases[].exercises[].exercise_id and offered_by_need), verifying 0 missing IDs, latest job
  #   binding, and fail-closed Conflict on unlisted future jobs & missing exercise IDs.
  # - NEVER prints patient data, clinical cases, or plan bodies; zero DB or disk mutations.
  local jobs_jsonl
  jobs_jsonl=$("$DOCKER" exec -e PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=30000' \
    "$V4PG" sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -At -v ON_ERROR_STOP=1 -c "SELECT result::text FROM uzcure_v4_jobs ORDER BY created_at ASC"') \
    || { say "failed to read uzcure_v4_jobs read-only from $V4PG"; return 1; }

  printf '%s\n' "$jobs_jsonl" | "$DOCKER" exec -i "$V4" python -c '
import json, pathlib, sys
from dataclasses import dataclass
from uzcure_v4.config import Settings
from uzcure_v4.service import Conflict, Service, _job_exercise_ids, _load_verified_snapshot_rows
from uzcure_v4.store import MemoryStore

old_h, new_h, latest_jid, exp_count, bindings_path = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
snap_dir = pathlib.Path("/data")
latest_by_id = _load_verified_snapshot_rows(snap_dir / f"registry-{new_h}.jsonl", new_h)
_load_verified_snapshot_rows(snap_dir / f"registry-{old_h}.jsonl", old_h)

@dataclass(frozen=True)
class _VerifiedReadOnlyRegistry:
    data_dir: pathlib.Path
    content_hash: str
    by_id: dict
    neutral: dict

reg_ctx = _VerifiedReadOnlyRegistry(data_dir=snap_dir, content_hash=new_h, by_id=latest_by_id, neutral={})
settings = Settings(
    legacy_registry_bindings_file=bindings_path,
    legacy_registry_hash=None,
    job_store="memory",
    data_dir=str(snap_dir),
    workers=1,
)
svc = Service(settings, reg_ctx, MemoryStore())
try:
    st = svc.legacy_binding_status()
    if st.get("mode") != "manifest" or st.get("error") is not None:
        raise SystemExit(f"legacy bindings manifest invalid: {st}")
    jobs = [json.loads(line) for line in sys.stdin if line.strip()]
    legacy_jobs = [j for j in jobs if not j.get("registry_hash")]
    if len(legacy_jobs) != exp_count:
        raise SystemExit(f"expected {exp_count} missing-hash legacy jobs, found {len(legacy_jobs)}")
    by_hash = {}
    total_refs = 0
    latest_resolved = None
    for job in legacy_jobs:
        view = svc._resolve_job_registry(job)
        by_hash[view.content_hash] = by_hash.get(view.content_hash, 0) + 1
        refs = _job_exercise_ids(job)
        total_refs += len(refs)
        if any(eid not in view.by_id for eid in refs):
            raise SystemExit("legacy job has missing referenced exercise_id")
        if job.get("id") == latest_jid:
            latest_resolved = view.content_hash
    if latest_resolved != new_h:
        raise SystemExit(f"latest job {latest_jid} resolved to {latest_resolved}, expected {new_h}")
    if by_hash.get(old_h, 0) < 1:
        raise SystemExit(f"no pre-v1259 legacy job resolved to {old_h[:16]}")
    try:
        svc._resolve_job_registry({
            "id": "probe-future-unlisted-job",
            "request_key": "probe-future-unlisted-key",
            "created_at": "2099-01-01T00:00:00Z",
            "plan": {"phases": []},
            "offered_by_need": {},
        })
        raise SystemExit("SECURITY: unlisted future missing-hash job unexpectedly resolved!")
    except Conflict:
        pass
    print(json.dumps({
        "legacy_jobs_verified": len(legacy_jobs),
        "total_referenced_ids": total_refs,
        "missing_exercise_ids": 0,
        "snapshot_counts": {k[:16]: v for k, v in sorted(by_hash.items())},
        "latest_job_id": latest_jid,
        "latest_hash_prefix": new_h[:16],
        "unlisted_future_job_fail_closed": True,
        "db_writes": 0,
    }))
finally:
    svc.pool.shutdown(wait=False)
' "$LEGACY_OLD_HASH" "$LEGACY_LATEST_HASH" "$LEGACY_LATEST_JOB_ID" "$EXPECT_LEGACY_JOB_COUNT" "$LEGACY_BINDINGS_VOL_PATH"
}

write_privilege_lease_durable() {
  # Atomically write + fsync pre-grant privilege lease BEFORE issuing GRANT (crash/SIGKILL safe).
  local lease_path=$1 role=$2 table=$3 had_sel=$4 had_upd=$5 granted_csv=$6 rel=$7
  "$PY" - "$lease_path" "$role" "$table" "$had_sel" "$had_upd" "$granted_csv" "$rel" "$$" <<'PY'
import datetime as dt, hashlib, json, os, pathlib, sys, tempfile
lease_p = pathlib.Path(sys.argv[1])
role, table, had_sel, had_upd, granted_csv, rel, pid = sys.argv[2:9]
granted = [p for p in granted_csv.split(",") if p]
body = {
    "schema": "uzcure-graph-privilege-lease/1",
    "release_id": rel,
    "role": role,
    "table": table,
    "had_sel": had_sel,
    "had_upd": had_upd,
    "granted_privs": granted,
    "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "pid": int(pid),
}
canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
body["lease_sha256"] = hashlib.sha256(canonical).hexdigest()
payload = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")
lease_p.parent.mkdir(parents=True, exist_ok=True)
fd, tmp = tempfile.mkstemp(prefix=".priv-lease-", dir=str(lease_p.parent))
try:
    with os.fdopen(fd, "wb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, lease_p)
    if os.name != "nt":
        dfd = os.open(str(lease_p.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
finally:
    if os.path.exists(tmp):
        try:
            os.unlink(tmp)
        except OSError:
            pass
PY
}

recover_privilege_lease() {
  # Under release ownership lock, recover any active/crashed pre-grant privilege lease BEFORE
  # taking a new baseline or lifting the barrier. Hard-fails (NO fake green) on corrupt lease,
  # REVOKE failure, or post-revoke privilege mismatch — keeping lease file & barrier ON.
  [[ -e $PRIV_LEASE_FILE ]] || return 0
  local parsed role table had_sel had_upd granted_csv
  parsed=$("$PY" - "$PRIV_LEASE_FILE" <<'PY'
import hashlib, json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
doc = json.loads(p.read_text(encoding="utf-8"))
if doc.get("schema") != "uzcure-graph-privilege-lease/1":
    raise SystemExit("invalid lease schema")
claimed = doc.get("lease_sha256", "")
body = {k: v for k, v in doc.items() if k != "lease_sha256"}
actual = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
if actual != claimed:
    raise SystemExit("lease_sha256 mismatch (corrupt or tampered lease)")
role = doc.get("role", "")
table = doc.get("table", "")
had_sel = doc.get("had_sel", "")
had_upd = doc.get("had_upd", "")
granted = doc.get("granted_privs")
if not re.fullmatch(r"[a-z_][a-z0-9_]*", role) or table != "public.exercise_relationships":
    raise SystemExit("invalid lease role or table")
if had_sel not in ("t", "f") or had_upd not in ("t", "f"):
    raise SystemExit("invalid lease baseline flags")
if not isinstance(granted, list) or not set(granted).issubset({"SELECT", "UPDATE"}):
    raise SystemExit("invalid lease granted_privs")
print(f"{role}|{table}|{had_sel}|{had_upd}|{','.join(granted)}")
PY
  ) || { say "ERROR: corrupt or unreadable privilege lease $PRIV_LEASE_FILE; refusing fail-closed"; return 1; }

  IFS='|' read -r role table had_sel had_upd granted_csv <<< "$parsed"
  if [[ -n $granted_csv ]]; then
    if ! printf "REVOKE %s ON TABLE %s FROM %s;\n" "$granted_csv" "$table" "$role" | psql_priv_stdin >>"$LOG" 2>&1; then
      say "ERROR: REVOKE $granted_csv ON $table FROM $role failed; lease retained and barrier stays ON"
      return 1
    fi
  fi
  local post_sel post_upd
  post_sel=$(psql_ro -c "select has_table_privilege('$role','$table','SELECT')" 2>/dev/null || echo err)
  post_upd=$(psql_ro -c "select has_table_privilege('$role','$table','UPDATE')" 2>/dev/null || echo err)
  if [[ $post_sel != "$had_sel" || $post_upd != "$had_upd" ]]; then
    say "ERROR: privilege restore mismatch on $table for $role (sel=$post_sel/$had_sel upd=$post_upd/$had_upd); lease retained and barrier stays ON"
    return 1
  fi
  rm -f "$PRIV_LEASE_FILE"
  return 0
}

run_corrections_cli_in_api() {
  # Crash-safe, zero-fake-green transport + durable pre-grant privilege lease:
  # 1. Recovers any unclosed privilege lease from a prior SIGKILL/crash BEFORE reading baseline.
  # 2. Writes fsync-durable privilege lease BEFORE issuing GRANT.
  # 3. Handles SIGTERM/SIGINT/EXIT AND explicit post-exec cleanup.
  # 4. Hard-fails (non-zero return) if REVOKE fails OR post-revoke privileges mismatch baseline.
  local cli_py=$1 tx_mod=$2 payload_file=$3 subcmd=$4
  shift 4
  local need_update=0
  [[ $subcmd == apply || $subcmd == rollback ]] && need_update=1

  # CRITICAL: Recover any leaked lease from a previous SIGKILL BEFORE taking a new baseline!
  recover_privilege_lease || return 1

  local had_sel had_upd bundle_tmp rc=0 cleanup_rc=0
  had_sel=$(psql_ro -c "select has_table_privilege('$CORRECTIONS_DB_ROLE','public.exercise_relationships','SELECT')") || return 1
  had_upd=$(psql_ro -c "select has_table_privilege('$CORRECTIONS_DB_ROLE','public.exercise_relationships','UPDATE')") || return 1
  [[ $had_sel == t || $had_sel == f ]] || { say "ERROR: unreadable SELECT privilege state ($had_sel)"; return 1; }
  [[ $had_upd == t || $had_upd == f ]] || { say "ERROR: unreadable UPDATE privilege state ($had_upd)"; return 1; }

  local grant_list=()
  [[ $had_sel != t ]] && grant_list+=(SELECT)
  if (( need_update == 1 )) && [[ $had_upd != t ]]; then
    grant_list+=(UPDATE)
  fi

  bundle_tmp=$(mktemp "${TMPDIR:-/tmp}/v8-tx-bundle.XXXXXX.zip")
  _v8_signal_cleanup() {
    rm -f "$bundle_tmp"
    recover_privilege_lease || true
  }
  trap '_v8_signal_cleanup; exit 143' TERM
  trap '_v8_signal_cleanup; exit 130' INT

  if (( ${#grant_list[@]} > 0 )); then
    local gcsv
    gcsv=$(IFS=,; echo "${grant_list[*]}")
    # Durable fsync lease MUST be on disk BEFORE GRANT!
    write_privilege_lease_durable "$PRIV_LEASE_FILE" "$CORRECTIONS_DB_ROLE" "public.exercise_relationships" "$had_sel" "$had_upd" "$gcsv" "${RELEASE:-unknown}" \
      || { rm -f "$bundle_tmp"; trap - TERM INT; return 1; }
    if ! printf "GRANT %s ON TABLE public.exercise_relationships TO %s;\n" "$gcsv" "$CORRECTIONS_DB_ROLE" | psql_priv_stdin >>"$LOG" 2>&1; then
      rm -f "$bundle_tmp"
      recover_privilege_lease || true
      trap - TERM INT
      return 1
    fi
  fi

  "$PY" - "$bundle_tmp" "$cli_py" "$tx_mod" "$payload_file" <<'PY' || rc=$?
import pathlib, sys, zipfile
out_zip, cli_p, tx_p, pay_p = sys.argv[1:5]
with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5, strict_timestamps=False) as z:
    z.write(cli_p, "registry_corrections_cli.py")
    z.write(tx_p, "transaction.py")
    if pay_p:
        z.write(pay_p, "patches.jsonl")
PY
  if (( rc == 0 )); then
    local loader='import os,pathlib,runpy,shutil,sys,tempfile,zipfile
work=pathlib.Path(tempfile.mkdtemp(prefix="v8tx-",dir="/tmp"))
os.chmod(work,0o700)
try:
    zpath=work/"bundle.zip"
    zpath.write_bytes(sys.stdin.buffer.read())
    with zipfile.ZipFile(zpath) as z:
        for name in ("registry_corrections_cli.py","transaction.py","patches.jsonl"):
            if name in z.namelist():
                (work/name).write_bytes(z.read(name))
    zpath.unlink()
    argv=[]
    for a in sys.argv[1:]:
        argv.append(str(work/"transaction.py") if a=="__TX__" else (str(work/"patches.jsonl") if a=="__PATCHES__" else a))
    sys.argv=[str(work/"registry_corrections_cli.py"),*argv]
    runpy.run_path(str(work/"registry_corrections_cli.py"),run_name="__main__")
finally:
    shutil.rmtree(work,ignore_errors=True)'
    "$DOCKER" exec -i -e PYTHONDONTWRITEBYTECODE=1 "$API" python -B -c "$loader" "$subcmd" "$@" < "$bundle_tmp" || rc=$?
  fi

  rm -f "$bundle_tmp"
  trap - TERM INT
  # Explicit hard-fail cleanup: NEVER return 0 if REVOKE or restore verification fails!
  recover_privilege_lease || cleanup_rc=$?
  if (( cleanup_rc != 0 )); then
    return "$cleanup_rc"
  fi
  return "$rc"
}

verify_compatible_rescue_pair() {
  # Explicit compatible pair checks for (rescue-api + old-engine) before allowing barrier-off.
  local rev m cur preimage_sha cli_py tx_mod tx_sha
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$API") == "${RESCUE_API_IMAGE_ID:?}" ]] || { say "API is not running verified rescue image $RESCUE_API_IMAGE_ID"; return 1; }
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$V4") == "$BASE_ENGINE_ID" ]] || { say "Engine is not running compatible old base image $BASE_ENGINE_ID"; return 1; }
  rev=$(revision)
  [[ $rev == "$LIVE_HEAD" || $rev == "$TARGET_HEAD" ]] || { say "unexpected DB revision '$rev' under rescue pair"; return 1; }
  if [[ -f $STATE/data-mutation-attempted.marker ]]; then
    [[ -f $STATE/clinical-rollback-verified.done && -s $STATE/preimage-clinical.sha256 ]] || {
      say "REFUSED: clinical data mutation attempted ($STATE/data-mutation-attempted.marker) without verified inverse clinical rollback & pre-image digest; old engine cannot safely serve potentially mutated data"
      return 1
    }
    preimage_sha=$(tr -d '[:space:]' < "$STATE/preimage-clinical.sha256")
    cli_py=${CORRECTIONS_CLI_PY:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/registry_corrections_cli.py}
    tx_mod=${TX_MODULE_FILE:?TX_MODULE_FILE required to verify live full-table clinical pre-image digest}
    tx_sha=${TX_MODULE_SHA256:?TX_MODULE_SHA256 required}
    run_corrections_cli_in_api "$cli_py" "$tx_mod" "" verify-preimage \
      --tx-module __TX__ --expected-tx-sha256 "$tx_sha" --expected-preimage-sha256 "$preimage_sha" >>"$LOG" 2>&1 \
      || { say "REFUSED: live full-table clinical digest does NOT match preimage $preimage_sha"; return 1; }
    cur=$(query_registry_digest) || { say "cannot query registry digest under restored rescue pair"; return 1; }
    [[ $(printf '%s\n' "$cur" | sed -n 's/^TOTAL_ROWS=//p') == "$BEFORE_EXPECT_TOTAL_ROWS" ]] || { say "restored TOTAL_ROWS != $BEFORE_EXPECT_TOTAL_ROWS"; return 1; }
    [[ $(printf '%s\n' "$cur" | sed -n 's/^OFFERABLE_ROWS=//p') == "$BEFORE_EXPECT_OFFERABLE_ROWS" ]] || { say "restored OFFERABLE_ROWS != $BEFORE_EXPECT_OFFERABLE_ROWS"; return 1; }
    [[ $(printf '%s\n' "$cur" | sed -n 's/^NULL_APPROVAL=//p') == 0 ]] || { say "restored NULL_APPROVAL != 0"; return 1; }
    [[ $(printf '%s\n' "$cur" | sed -n 's/^VIDEO_COUNT=//p') == "$BEFORE_EXPECT_VIDEO_COUNT" ]] || { say "restored VIDEO_COUNT != $BEFORE_EXPECT_VIDEO_COUNT"; return 1; }
  else
    verify_registry_against "$STATE/metadata-baseline.env" || { say "registry drifted under rescue pair"; return 1; }
  fi
  [[ $(probe_live) == 200 ]] || { say "rescue API /health/live != 200"; return 1; }
  # Read-only ORM check via rescue API (uses BEFORE_EXPECT_OFFERABLE_ROWS; no patient data printed)
  "$DOCKER" exec "$API" python -c "from app.db.database import SessionLocal; from app.models.exercise_library import ExerciseLibrary; db=SessionLocal(); n=db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active.is_(True), ExerciseLibrary.approval_status=='approved').count(); db.close(); assert n==int('$BEFORE_EXPECT_OFFERABLE_ROWS'), n; print('rescue_orm_read_ok', n)" >>"$LOG" 2>&1 \
    || { say "rescue API ORM read check failed"; return 1; }
  m=$(engine_meta) || { say "rescue API cannot reach old engine /v1/meta"; return 1; }
  [[ $(jget "$m" rows) == "$BEFORE_EXPECT_OFFERABLE_ROWS" && $(jget "$m" vectors_ready) == True && $(jget "$m" sync_source) == postgres && $(jget "$m" in_progress) == 0 ]] \
    || { say "old engine health/read check failed under rescue pair: $m"; return 1; }
}

preflight() {
  local f=0 m cur
  local exp_api_rev exp_rescue_rev exp_eng_commit exp_api_overlay_rev
  local exp_api_csha exp_rescue_csha exp_eng_csha
  bad() { say "GATE FAILED: $*"; f=1; }

  # 0. Recover any unclosed privilege lease from a prior SIGKILL before preflight
  recover_privilege_lease || bad "unclosed or corrupt privilege lease $PRIV_LEASE_FILE could not be recovered"
  # Refuse deprecated single-hash legacy fallback and superseded single_llm override (USER_LATEST_ENGINE_SCOPE.md)
  [[ -z ${LEGACY_REGISTRY_HASH:-} ]] || bad "REFUSED: single LEGACY_REGISTRY_HASH is forbidden; use LEGACY_BINDINGS_FILE + both immutable snapshots"
  [[ -z $(env_get "$V4D/v4.env" V4_LEGACY_REGISTRY_HASH) ]] || bad "REFUSED: v4.env must not set V4_LEGACY_REGISTRY_HASH"
  [[ $(env_get "$ENVD/app.env" PLAN_GENERATION_STRATEGY) != single_llm ]] || bad "REFUSED: app.env must not enable single_llm (USER_LATEST_ENGINE_SCOPE.md)"
  [[ $(env_get "$V4D/v4.env" V4_ENABLE_SINGLE_LLM) != true ]] || bad "REFUSED: v4.env must not enable V4_ENABLE_SINGLE_LLM (USER_LATEST_ENGINE_SCOPE.md)"

  # 1. No competing/foreign release process
  "$PGREP" -af 'agy-v1259|resume_gates|deploy_v12|v1259_clinical|v1260_remed' >/dev/null 2>&1 && bad "a foreign release process is running"

  # 2. Live DB revision and running container identities
  [[ $(revision) == "$LIVE_HEAD" ]] || bad "alembic_version is $(revision), expected $LIVE_HEAD"
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$API") == "$BASE_API_ID" ]] || bad "API container is not on live base image $BASE_API_ID"
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$V4") == "$BASE_ENGINE_ID" ]] || bad "Engine container is not on live base image $BASE_ENGINE_ID"

  # 3. Candidate, Rescue, and Engine images exist, match exact IDs, strictly layered on live bases, truthful identity labels
  [[ $("$DOCKER" image inspect -f '{{.Id}}' "$API_TAG" 2>/dev/null || true) == "${API_IMAGE_ID:?API_IMAGE_ID required}" ]] || bad "$API_TAG does not match API_IMAGE_ID"
  [[ $("$DOCKER" image inspect -f '{{.Id}}' "$RESCUE_API_TAG" 2>/dev/null || true) == "${RESCUE_API_IMAGE_ID:?RESCUE_API_IMAGE_ID required}" ]] || bad "$RESCUE_API_TAG does not match RESCUE_API_IMAGE_ID"
  [[ $("$DOCKER" image inspect -f '{{.Id}}' "$ENGINE_TAG" 2>/dev/null || true) == "${ENGINE_IMAGE_ID:?ENGINE_IMAGE_ID required}" ]] || bad "$ENGINE_TAG does not match ENGINE_IMAGE_ID"
  built_on "$API_TAG" "$BASE_API_ID" || bad "$API_TAG is not strictly layered on $BASE_API_ID"
  built_on "$RESCUE_API_TAG" "$BASE_API_ID" || bad "$RESCUE_API_TAG is not strictly layered on $BASE_API_ID"
  built_on "$ENGINE_TAG" "$BASE_ENGINE_ID" || bad "$ENGINE_TAG is not strictly layered on $BASE_ENGINE_ID"

  exp_api_overlay_rev=${EXPECT_API_OVERLAY_REV:?EXPECT_API_OVERLAY_REV (40-hex) required}
  exp_api_rev=${EXPECT_API_REVISION:?EXPECT_API_REVISION required}
  exp_rescue_rev=${EXPECT_RESCUE_REVISION:?EXPECT_RESCUE_REVISION required}
  exp_eng_commit=${EXPECT_ENGINE_COMMIT:?EXPECT_ENGINE_COMMIT (40-hex) required}
  exp_api_csha=${EXPECT_API_CONTENT_SHA256:?EXPECT_API_CONTENT_SHA256 (64-hex) required}
  exp_rescue_csha=${EXPECT_RESCUE_CONTENT_SHA256:?EXPECT_RESCUE_CONTENT_SHA256 (64-hex) required}
  exp_eng_csha=${EXPECT_ENGINE_CONTENT_SHA256:?EXPECT_ENGINE_CONTENT_SHA256 (64-hex) required}

  [[ $exp_api_overlay_rev =~ ^[0-9a-f]{40}$ && $exp_api_overlay_rev != "$BASE_API_GIT_REV" ]] || bad "EXPECT_API_OVERLAY_REV invalid or stale base commit: $exp_api_overlay_rev"
  [[ $exp_eng_commit =~ ^[0-9a-f]{40}$ && $exp_eng_commit != "$BASE_ENGINE_GIT_REV" ]] || bad "EXPECT_ENGINE_COMMIT invalid or stale base commit: $exp_eng_commit"
  [[ $exp_api_rev != "$BASE_API_GIT_REV" && $exp_rescue_rev != "$BASE_API_GIT_REV" ]] || bad "backend/rescue revision cannot reuse stale base commit $BASE_API_GIT_REV"
  [[ $exp_api_csha =~ ^[0-9a-f]{64}$ && $exp_rescue_csha =~ ^[0-9a-f]{64}$ && $exp_eng_csha =~ ^[0-9a-f]{64}$ ]] || bad "component content SHA-256 values must be 64 lowercase hex"

  # Verify truthful labels on backend
  [[ $(img_label "$API_TAG" "com.uzcure.registry-repair") == "$RELEASE" ]] || bad "$API_TAG missing com.uzcure.registry-repair=$RELEASE"
  [[ $(img_label "$API_TAG" "com.uzcure.component") == "backend" ]] || bad "$API_TAG com.uzcure.component != backend"
  [[ $(img_label "$API_TAG" "com.uzcure.base-image") == "$BASE_API_ID" ]] || bad "$API_TAG com.uzcure.base-image != $BASE_API_ID"
  [[ $(img_label "$API_TAG" "com.uzcure.base-git-revision") == "$BASE_API_GIT_REV" ]] || bad "$API_TAG com.uzcure.base-git-revision != $BASE_API_GIT_REV"
  [[ $(img_label "$API_TAG" "com.uzcure.overlay-revision") == "$exp_api_overlay_rev" ]] || bad "$API_TAG com.uzcure.overlay-revision != $exp_api_overlay_rev"
  [[ $(img_label "$API_TAG" "com.uzcure.component-content-sha256") == "$exp_api_csha" ]] || bad "$API_TAG com.uzcure.component-content-sha256 mismatch"
  [[ $(img_label "$API_TAG" "org.opencontainers.image.revision") == "$exp_api_rev" ]] || bad "$API_TAG org.opencontainers.image.revision != $exp_api_rev"

  # Verify truthful labels on backend-rescue
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.registry-repair") == "$RELEASE" ]] || bad "$RESCUE_API_TAG missing com.uzcure.registry-repair=$RELEASE"
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.component") == "backend-rescue" ]] || bad "$RESCUE_API_TAG com.uzcure.component != backend-rescue"
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.base-image") == "$BASE_API_ID" ]] || bad "$RESCUE_API_TAG com.uzcure.base-image != $BASE_API_ID"
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.base-git-revision") == "$BASE_API_GIT_REV" ]] || bad "$RESCUE_API_TAG com.uzcure.base-git-revision != $BASE_API_GIT_REV"
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.overlay-revision") == "$exp_api_overlay_rev" ]] || bad "$RESCUE_API_TAG com.uzcure.overlay-revision != $exp_api_overlay_rev"
  [[ $(img_label "$RESCUE_API_TAG" "com.uzcure.component-content-sha256") == "$exp_rescue_csha" ]] || bad "$RESCUE_API_TAG com.uzcure.component-content-sha256 mismatch"
  [[ $(img_label "$RESCUE_API_TAG" "org.opencontainers.image.revision") == "$exp_rescue_rev" ]] || bad "$RESCUE_API_TAG org.opencontainers.image.revision != $exp_rescue_rev"

  # Verify truthful labels on engine
  [[ $(img_label "$ENGINE_TAG" "com.uzcure.registry-repair") == "$RELEASE" ]] || bad "$ENGINE_TAG missing com.uzcure.registry-repair=$RELEASE"
  [[ $(img_label "$ENGINE_TAG" "com.uzcure.component") == "engine" ]] || bad "$ENGINE_TAG com.uzcure.component != engine"
  [[ $(img_label "$ENGINE_TAG" "com.uzcure.base-image") == "$BASE_ENGINE_ID" ]] || bad "$ENGINE_TAG com.uzcure.base-image != $BASE_ENGINE_ID"
  [[ $(img_label "$ENGINE_TAG" "com.uzcure.base-git-revision") == "$BASE_ENGINE_GIT_REV" ]] || bad "$ENGINE_TAG com.uzcure.base-git-revision != $BASE_ENGINE_GIT_REV"
  [[ $(img_label "$ENGINE_TAG" "com.uzcure.component-content-sha256") == "$exp_eng_csha" ]] || bad "$ENGINE_TAG com.uzcure.component-content-sha256 mismatch"
  [[ $(img_label "$ENGINE_TAG" "org.opencontainers.image.revision") == "$exp_eng_commit" ]] || bad "$ENGINE_TAG org.opencontainers.image.revision != $exp_eng_commit"

  # 4. Candidate AND Rescue backend migration graphs: adopted v1259 + v1260, NO retired v1259_registry_source_enrichment
  verify_backend_image_alembic "$API_TAG" || bad "$API_TAG migration graph check failed"
  verify_backend_image_alembic "$RESCUE_API_TAG" || bad "$RESCUE_API_TAG migration graph check failed"

  # 5. Compose config hashes & env files
  local s
  for s in api postgres redis clamav; do
    [[ $(dc config --hash "$s" | awk '{print $2}') == $("$DOCKER" inspect -f '{{index .Config.Labels "com.docker.compose.config-hash"}}' "myrehab-prod-$s-1") ]] \
      || bad "compose config hash for '$s' does not match running container"
  done
  [[ $(env_get "$ENVD/stack.env" API_IMAGE) == "$BASE_API_TAG" ]] || bad "stack.env API_IMAGE is not $BASE_API_TAG"
  [[ $(env_get "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE) == normal && $(api_mode) == normal ]] || bad "operational mode is not normal/normal"
  [[ $(env_get "$V4D/v4.env" V4_REGISTRY_SOURCE) == postgres ]] || bad "v4.env V4_REGISTRY_SOURCE is not postgres"
  [[ $(env_get "$V4D/v4.env" V4_JOB_STORE) == postgres ]] || bad "v4.env V4_JOB_STORE is not postgres"
  [[ $(env_get "$V4D/v4.env" V4_REGISTRY_SNAPSHOT_FILE) == /data/registry-snapshot.jsonl ]] || bad "v4.env V4_REGISTRY_SNAPSHOT_FILE changed"
  [[ $(env_get "$V4D/v4.env" DATABASE_URL) == *uzcure_v4_registry_ro* ]] || bad "v4.env DATABASE_URL does not use uzcure_v4_registry_ro"

  # 6. Registry BEFORE-cutover version/row hash drift & read-only role grants (NEVER compares AFTER counts in preflight)
  cur=$(query_registry_digest) || bad "cannot query registry digest"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^TOTAL_ROWS=//p') == "$BEFORE_EXPECT_TOTAL_ROWS" ]] || bad "exercise_library BEFORE total rows != $BEFORE_EXPECT_TOTAL_ROWS"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^OFFERABLE_ROWS=//p') == "$BEFORE_EXPECT_OFFERABLE_ROWS" ]] || bad "BEFORE offerable rows != $BEFORE_EXPECT_OFFERABLE_ROWS"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^NULL_APPROVAL=//p') == 0 ]] || bad "exercise_library has NULL approval_status rows"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^VIDEO_COUNT=//p') == "$BEFORE_EXPECT_VIDEO_COUNT" ]] || bad "BEFORE verified video count != $BEFORE_EXPECT_VIDEO_COUNT"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^IDENTITY_SHA256=//p') == "$BEFORE_EXPECT_IDENTITY_SHA256" ]] || bad "registry identity_sha256 drifted from BEFORE capture"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^ROWJSON_SHA256=//p') == "$BEFORE_EXPECT_ROWJSON_SHA256" ]] || bad "registry rowjson_sha256 drifted from BEFORE capture"
  [[ $(printf '%s\n' "$cur" | sed -n 's/^FINGERPRINT_SHA256=//p') == "$BEFORE_EXPECT_FINGERPRINT_SHA256" ]] || bad "registry contract fingerprint drifted from BEFORE capture"
  verify_ro_grants absent || bad "uzcure_v4_registry_ro preflight grant check failed"

  # 7. Live engine readiness & bundle/cache/multi-epoch legacy snapshot + binding manifest artifacts
  m=$(engine_meta) && [[ $(jget "$m" rows) == "$BEFORE_EXPECT_OFFERABLE_ROWS" && $(jget "$m" vectors_ready) == True && $(jget "$m" sync_source) == postgres ]] \
    || bad "live engine is not serving $BEFORE_EXPECT_OFFERABLE_ROWS BEFORE rows from postgres with vectors ready"
  [[ -f $BUNDLE/release-zero-jobs-check.sql ]] || bad "bundle missing release-zero-jobs-check.sql"
  [[ -f ${VECTOR_CACHE_FILE:?VECTOR_CACHE_FILE required} ]] || bad "VECTOR_CACHE_FILE not found: $VECTOR_CACHE_FILE"
  [[ $(sha256_file "$VECTOR_CACHE_FILE") == "${VECTOR_CACHE_SHA256:?VECTOR_CACHE_SHA256 required}" ]] || bad "VECTOR_CACHE_FILE sha256 mismatch"

  [[ -f ${LEGACY_OLD_SNAPSHOT_FILE:?LEGACY_OLD_SNAPSHOT_FILE (2326-row snapshot) required} ]] || bad "LEGACY_OLD_SNAPSHOT_FILE not found"
  [[ $(canonical_jsonl_sha256 "$LEGACY_OLD_SNAPSHOT_FILE") == "$LEGACY_OLD_HASH" ]] || bad "LEGACY_OLD_SNAPSHOT_FILE canonical sha256 != $LEGACY_OLD_HASH"
  [[ -f ${LEGACY_LATEST_SNAPSHOT_FILE:?LEGACY_LATEST_SNAPSHOT_FILE (8259-row snapshot) required} ]] || bad "LEGACY_LATEST_SNAPSHOT_FILE not found"
  [[ $(canonical_jsonl_sha256 "$LEGACY_LATEST_SNAPSHOT_FILE") == "$LEGACY_LATEST_HASH" ]] || bad "LEGACY_LATEST_SNAPSHOT_FILE canonical sha256 != $LEGACY_LATEST_HASH"
  [[ -f ${LEGACY_BINDINGS_FILE:?LEGACY_BINDINGS_FILE required} ]] || bad "LEGACY_BINDINGS_FILE not found"
  [[ $(sha256_file "$LEGACY_BINDINGS_FILE") == "${LEGACY_BINDINGS_SHA256:?LEGACY_BINDINGS_SHA256 required}" ]] || bad "LEGACY_BINDINGS_FILE sha256 mismatch"
  validate_legacy_bindings_manifest "$LEGACY_BINDINGS_FILE" >/dev/null 2>&1 || bad "LEGACY_BINDINGS_FILE failed strict schema/epoch validation"

  "$DOCKER" ps -a --format '{{.Names}}' | grep -qx "$V4_OLD_KEEP" && bad "$V4_OLD_KEEP already exists"

  (( f == 0 )) || die "preflight failed; nothing was changed"
  done_ preflight
}

backup() {
  need preflight; not backup
  [[ $(revision) == "$LIVE_HEAD" ]] || die "database revision moved before backup"
  "$BACKUP_BIN" prod diff >>"$LOG" 2>&1 || die "pgBackRest diff failed; nothing changed"

  # Logical backup of primary myrehab DB
  "$DOCKER" exec -u postgres "$PG" pg_dump -U postgres --format=custom --compress=zstd:3 "$DB" > "$STATE/predeploy-$DB.dump.part"
  mv "$STATE/predeploy-$DB.dump.part" "$STATE/predeploy-$DB.dump"
  "$DOCKER" exec -i -u postgres "$PG" pg_restore --list < "$STATE/predeploy-$DB.dump" >/dev/null || die "myrehab dump unreadable"

  # Logical backup of engine job store DB (preserves historical uzcure_v4_jobs)
  "$DOCKER" exec "$V4PG" sh -c 'pg_dump -U "$POSTGRES_USER" --format=custom --compress=zstd:3 "$POSTGRES_DB"' > "$STATE/predeploy-uzcure_v4.dump.part"
  mv "$STATE/predeploy-uzcure_v4.dump.part" "$STATE/predeploy-uzcure_v4.dump"
  "$DOCKER" exec -i "$V4PG" pg_restore --list < "$STATE/predeploy-uzcure_v4.dump" >/dev/null || die "uzcure_v4 dump unreadable"

  # Metadata-aware baseline capture (used for strict drift detection across phases)
  {
    echo "CAPTURED_AT=$(date -u +%FT%TZ)"
    echo "REVISION_BEFORE=$(revision)"
    query_registry_digest
    psql_ro -c "select 'AUDIT_TOTAL=' || count(*) || E'\nAUDIT_MAX_ID=' || coalesce(max(id),0) from audit_logs"
    "$DOCKER" exec "$V4PG" sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -Atc "select '\''V4_JOBS_TOTAL='\''||count(*)||E'\''\nV4_JOBS_DONE='\''||count(*) filter (where status='\''done'\'') from uzcure_v4_jobs"'
  } > "$STATE/metadata-baseline.env"
  sha256_file "$STATE/metadata-baseline.env" > "$STATE/metadata-baseline.env.sha256"

  cp -p "$ENVD/app.env" "$STATE/app.env.before"
  cp -p "$ENVD/stack.env" "$STATE/stack.env.before"
  cp -p "$V4D/v4.env" "$STATE/v4.env.before"
  "$DOCKER" inspect "$API" > "$STATE/api-container.before.json"
  "$DOCKER" inspect "$V4" > "$STATE/engine-container.before.json"
  "$DOCKER" exec "$V4" sh -c 'ls -la /data' > "$STATE/engine-data-dir.before.txt"
  chmod 600 "$STATE"/*.before "$STATE"/*.json 2>/dev/null || true
  done_ backup
}

backend_rescue_recover_now() {
  say "recovering API to verified minimal rescue image $RESCUE_API_TAG under recovery barrier (NO DB downgrade)"
  env_set "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE recovery
  env_set "$ENVD/app.env" GIT_COMMIT_SHA "${EXPECT_RESCUE_REVISION:?EXPECT_RESCUE_REVISION required}"
  env_set "$ENVD/stack.env" API_IMAGE "$RESCUE_API_TAG"
  recreate_api || die "RESCUE API FAILED TO BECOME HEALTHY - barrier stays ON; operator attention now"
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$API") == "${RESCUE_API_IMAGE_ID:?}" ]] || die "rescue API image ID mismatch after recreate"
  [[ $(api_mode) == recovery && $(env_get "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE) == recovery ]] || die "barrier is NOT active after rescue recreate"
  if [[ -f $STATE/data-mutation-attempted.marker ]]; then
    # A verified inverse preserves clinical content but advances row revisions.
    # The compatible-pair check below re-verifies the full clinical preimage;
    # original VERSION_SUM/ROWJSON are therefore not valid post-inverse guards.
    [[ -f $STATE/clinical-rollback-verified.done && -s $STATE/preimage-clinical.sha256 ]] \
      || die "clinical rollback has not been verified; barrier stays ON"
  else
    verify_registry_against "$STATE/metadata-baseline.env" || die "registry drifted during rescue recovery"
  fi
  # If candidate engine was already started (kept old engine exists), restore old engine so pair is compatible
  if "$DOCKER" ps -a --format '{{.Names}}' | grep -qx "$V4_OLD_KEEP"; then
    say "restoring kept old engine container $V4_OLD_KEEP for compatible (rescue-api + old-engine) pair"
    engine_rollback_now
    rm -f "$STATE/engine.done"
  fi
  verify_compatible_rescue_pair || die "compatible (rescue-api + old-engine) pair verification failed; barrier stays ON"
  rm -f "$STATE/backend-barrier.done"
  done_ backend-rescue
  say "verified rescue pair (rescue-api + old-engine) is healthy under recovery barrier"
}

privileged_grants() {
  need backup; not privileged-grants
  [[ $(revision) == "$LIVE_HEAD" || $(revision) == "$TARGET_HEAD" ]] || die "unexpected DB revision $(revision) before privileged-grants"
  say "applying scoped postgres-owned v1259 table (SIU) + SERIAL sequence (USAGE) grants via privileged postgres channel"
  apply_v1259_privileged_grants || die "privileged v1259 grant reconciliation failed"
  verify_v1259_runtime_grants || die "post-grant read-only v1259 privilege verification failed"
  done_ privileged-grants
}

backend_barrier() {
  need backup; not backend-barrier
  local entry_revision
  entry_revision=$(revision)
  # This release may have committed its migration before candidate startup failed.
  # Backup/not-done, exact registry baseline and runtime grants still gate resumption.
  [[ $entry_revision == "$LIVE_HEAD" || $entry_revision == "$TARGET_HEAD" ]] \
    || die "database revision is neither captured baseline nor this release target: $entry_revision"
  verify_registry_against "$STATE/metadata-baseline.env" || die "registry drifted since backup; nothing changed"

  # Ensure scoped postgres-owned v1259 table + SERIAL sequence grants are reconciled before candidate API boots.
  if [[ ! -f $STATE/privileged-grants.done ]]; then
    privileged_grants
  else
    verify_v1259_runtime_grants || die "v1259 runtime grants missing before backend-barrier"
  fi

  # Wait for natural zero BEFORE mutating any env file or container
  local i n m
  n=1
  for i in $(seq 1 "$DRAIN_MAX_POLLS"); do
    n=$(psql_ro -c "select count(*) from plan_generation_jobs where status in ('queued','running','approving')")
    m=$(engine_meta) || die "engine meta unreadable while waiting for natural zero"
    if [[ $n == 0 && $(jget "$m" in_progress) == 0 ]]; then
      break
    fi
    say "waiting for natural zero (db_inflight=$n engine_in_progress=$(jget "$m" in_progress); poll $i/$DRAIN_MAX_POLLS)"
    sleep "$DRAIN_POLL_S"
  done
  [[ $n == 0 && $(jget "$m" in_progress) == 0 ]] || die "jobs still in flight after drain wait (db=$n engine=$(jget "$m" in_progress)); nothing changed"

  # Stage BOTH recovery mode AND candidate API image atomically before a single drained replacement.
  env_set "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE recovery
  env_set "$ENVD/app.env" GIT_COMMIT_SHA "${EXPECT_API_REVISION:?EXPECT_API_REVISION required}"
  env_set "$ENVD/stack.env" API_IMAGE "$API_TAG"

  say "replacing API with candidate $API_TAG in recovery mode (draining old API up to ${API_STOP_BUDGET_S}s; migrating $LIVE_HEAD -> $TARGET_HEAD)"
  local failed=0
  if ! recreate_api; then
    say "candidate API failed to become healthy in recovery mode"
    failed=1
  else
    [[ $("$DOCKER" inspect -f '{{.Image}}' "$API") == "${API_IMAGE_ID:?}" ]] || { say "API image mismatch after recreate"; failed=1; }
    [[ $(api_mode) == recovery && $(env_get "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE) == recovery ]] || { say "barrier is NOT active after recreate"; failed=1; }
    [[ $(revision) == "$TARGET_HEAD" ]] || { say "alembic_version is $(revision), expected $TARGET_HEAD"; failed=1; }
    zero_jobs || { say "work in flight after backend-barrier"; failed=1; }
    if [[ ${ALLOW_PLANNED_DATA_DELTA:-0} == 1 ]]; then
      local post_cur
      post_cur=$(query_registry_digest) || { say "cannot query post-cutover registry digest"; failed=1; }
      [[ $(printf '%s\n' "$post_cur" | sed -n 's/^TOTAL_ROWS=//p') == "$AFTER_EXPECT_TOTAL_ROWS" ]] || { say "post-cutover TOTAL_ROWS != $AFTER_EXPECT_TOTAL_ROWS"; failed=1; }
      [[ $(printf '%s\n' "$post_cur" | sed -n 's/^OFFERABLE_ROWS=//p') == "$AFTER_EXPECT_OFFERABLE_ROWS" ]] || { say "post-cutover OFFERABLE_ROWS != $AFTER_EXPECT_OFFERABLE_ROWS"; failed=1; }
      [[ $(printf '%s\n' "$post_cur" | sed -n 's/^NULL_APPROVAL=//p') == 0 ]] || { say "post-cutover NULL_APPROVAL != 0"; failed=1; }
    else
      verify_registry_against "$STATE/metadata-baseline.env" || { say "registry drifted during backend-barrier"; failed=1; }
    fi
    verify_ro_grants present || { say "post-v1260 read-only role grants failed"; failed=1; }
    verify_v1259_runtime_grants || { say "post-cutover v1259 runtime table+sequence grants failed"; failed=1; }
    "$DOCKER" exec "$API" python -m app.services.registry_dose_receipt_projection --check --strict >>"$LOG" 2>&1 || { say "dose receipt projection --check --strict failed"; failed=1; }
    verify_strict_bound_media || { say "strict principal-bound library_media verification failed"; failed=1; }
  fi

  if (( failed != 0 )); then
    say "candidate backend failed; triggering automatic recovery to verified rescue image under recovery barrier"
    backend_rescue_recover_now
    die "candidate backend failed and was automatically recovered to verified rescue image $RESCUE_API_TAG under recovery barrier (NO DB downgrade). Verify pair before barrier-off or fix forward"
  fi
  rm -f "$STATE/backend-rescue.done"
  done_ backend-barrier
}

provision_immutable_snapshot() {
  local sfile=$1 shash=$2 sname exists_ok
  sname="registry-${shash}.jsonl"
  [[ $(canonical_jsonl_sha256 "$sfile") == "$shash" ]] || die "snapshot canonical sha256 mismatch for $sfile"
  exists_ok=$("$DOCKER" run --rm -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import os,sys; print('yes' if os.path.exists('/data/'+sys.argv[1]) else 'no')" "$sname")
  if [[ $exists_ok == no ]]; then
    "$DOCKER" run --rm -i -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
      python -c "import os,sys; p='/data/' + sys.argv[1]; t=p + '.part'; open(t,'wb').write(sys.stdin.buffer.read()); os.replace(t,p)" \
      "$sname" < "$sfile" >>"$LOG" 2>&1 || die "failed to write $sname into $V4_DATA_VOL"
  fi
  "$DOCKER" run --rm -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import pathlib,sys; from uzcure_v4.service import _load_verified_snapshot_rows; _load_verified_snapshot_rows(pathlib.Path('/data/'+sys.argv[1]), sys.argv[2]); print('ok')" \
    "$sname" "$shash" >>"$LOG" 2>&1 || die "immutable snapshot verification failed for $sname in $V4_DATA_VOL"
}

registry_corrections() {
  need backend-barrier; not registry-corrections; require_barrier
  [[ -n ${CORRECTIONS_PATCHES_FILE:-} ]] || {
    say "no CORRECTIONS_PATCHES_FILE configured; skipping data corrections (code-only release)"
    done_ registry-corrections
    return
  }
  local tx_mod=${TX_MODULE_FILE:?TX_MODULE_FILE required when CORRECTIONS_PATCHES_FILE is set}
  local tx_sha=${TX_MODULE_SHA256:?TX_MODULE_SHA256 required}
  local p_file=$CORRECTIONS_PATCHES_FILE
  local p_sha=${CORRECTIONS_PATCHES_SHA256:?CORRECTIONS_PATCHES_SHA256 required}
  local corr_rel=${CORRECTIONS_RELEASE_ID:-$RELEASE}
  local cli_py=${CORRECTIONS_CLI_PY:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/registry_corrections_cli.py}

  [[ -f $tx_mod && -f $p_file && -f $cli_py ]] || die "missing tx_module, patches file, or registry_corrections_cli.py"
  [[ $(sha256_file "$p_file") == "$p_sha" ]] || die "CORRECTIONS_PATCHES_FILE sha256 mismatch"
  zero_jobs || die "work in flight before registry-corrections"

  # 1. Capture full-table clinical pre-image digest BEFORE dispatching any write.
  if [[ ! -s $STATE/preimage-clinical.sha256 ]]; then
    local pre_json pre_sha
    pre_json=$(run_corrections_cli_in_api "$cli_py" "$tx_mod" "" preimage-digest \
      --tx-module __TX__ --expected-tx-sha256 "$tx_sha") || die "failed to capture pre-image clinical digest"
    pre_sha=$(jget "$pre_json" clinical_sha256)
    [[ $pre_sha =~ ^[0-9a-f]{64}$ ]] || die "invalid pre-image clinical_sha256: $pre_sha"
    printf '%s\n' "$pre_sha" > "$STATE/preimage-clinical.sha256"
    say "captured full-table clinical pre-image digest: $pre_sha"
  fi

  # 2. Write DURABLE attempt marker BEFORE dispatching apply (closes commit/ack ambiguity gap).
  printf 'attempted_at=%s\nrelease_id=%s\npatches_sha256=%s\npreimage_clinical_sha256=%s\n' \
    "$(date -u +%FT%TZ)" "$corr_rel" "$p_sha" "$(tr -d '[:space:]' < "$STATE/preimage-clinical.sha256")" \
    > "$STATE/data-mutation-attempted.marker"
  rm -f "$STATE/clinical-rollback-verified.done"

  # 3. Dispatch exact named-flag CLI via streamed zip transport into $API.
  local -a cli_args=(
    --tx-module __TX__
    --expected-tx-sha256 "$tx_sha"
    --patches __PATCHES__
    --expected-patches-sha256 "$p_sha"
    --release-id "$corr_rel"
  )
  [[ -n ${CORRECTIONS_EXPECTED_CHANGED:-} ]] && cli_args+=(--expected-changed "$CORRECTIONS_EXPECTED_CHANGED")
  [[ -n ${AFTER_EXPECT_TOTAL_ROWS:-} ]] && cli_args+=(--expected-total-rows "$AFTER_EXPECT_TOTAL_ROWS")
  [[ -n ${EXPECT_PENDING_REVIEW:-} ]] && cli_args+=(--expected-pending-review "$EXPECT_PENDING_REVIEW")
  [[ -n ${AFTER_EXPECT_MIN_VIDEOS:-} ]] && cli_args+=(--expected-verified-videos "$AFTER_EXPECT_MIN_VIDEOS")
  [[ -n ${EXPECT_GRAPH_ROWS:-} ]] && cli_args+=(--expected-graph-rows "$EXPECT_GRAPH_ROWS")

  say "dispatching atomic PostgreSQL registry corrections (release=$corr_rel, patches_sha=${p_sha:0:16})"
  local out rc=0
  out=$(run_corrections_cli_in_api "$cli_py" "$tx_mod" "$p_file" apply "${cli_args[@]}") || rc=$?
  printf '%s\n' "$out" >>"$LOG"
  if [[ $rc != 0 ]]; then
    die "registry-corrections exited rc=$rc; state is AMBIGUOUS/POTENTIALLY COMMITTED (data-mutation-attempted.marker retained; barrier stays ON; run clinical-rollback to verify never_applied or execute inverse rollback)"
  fi

  printf '%s\n' "$out" > "$STATE/registry-corrections-result.json"
  verify_strict_bound_media || die "post-corrections strict principal-bound media verification failed (data committed; barrier stays ON)"
  verify_v1259_runtime_grants || die "post-corrections v1259 runtime grants verification failed (data committed; barrier stays ON)"
  done_ registry-corrections
}

clinical_rollback() {
  # Permitted whenever data-mutation-attempted.marker exists, EVEN IF registry-corrections.done is ABSENT!
  require_barrier
  [[ -f $STATE/data-mutation-attempted.marker && -s $STATE/preimage-clinical.sha256 ]] \
    || die "no data-mutation-attempted.marker or preimage-clinical.sha256 present"
  local tx_mod=${TX_MODULE_FILE:?TX_MODULE_FILE required}
  local tx_sha=${TX_MODULE_SHA256:?TX_MODULE_SHA256 required}
  local inv_file=${INVERSE_PATCHES_FILE:?INVERSE_PATCHES_FILE required for guarded clinical rollback}
  local inv_sha=${INVERSE_PATCHES_SHA256:?INVERSE_PATCHES_SHA256 required}
  local fwd_rel=${CORRECTIONS_RELEASE_ID:-$RELEASE}
  local rb_rel=${INVERSE_ROLLBACK_RELEASE_ID:-${fwd_rel}-rollback}
  local cli_py=${CORRECTIONS_CLI_PY:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/registry_corrections_cli.py}
  local preimage_sha
  preimage_sha=$(tr -d '[:space:]' < "$STATE/preimage-clinical.sha256")

  [[ -f $tx_mod && -f $inv_file && -f $cli_py ]] || die "missing tx_module, INVERSE_PATCHES_FILE, or registry_corrections_cli.py; barrier stays ON"
  [[ $(sha256_file "$inv_file") == "$inv_sha" ]] || die "INVERSE_PATCHES_FILE sha256 mismatch; barrier stays ON"

  local -a cli_args=(
    --tx-module __TX__
    --expected-tx-sha256 "$tx_sha"
    --inverse-patches __PATCHES__
    --expected-inverse-sha256 "$inv_sha"
    --forward-release-id "$fwd_rel"
    --rollback-release-id "$rb_rel"
    --expected-preimage-sha256 "$preimage_sha"
  )
  [[ -n ${EXPECT_GRAPH_ROWS:-} ]] && cli_args+=(--expected-graph-rows "$EXPECT_GRAPH_ROWS")

  say "executing guarded clinical rollback ($fwd_rel -> $rb_rel; handles never_applied or committed_forward->version+2; fails closed on mixed/concurrent)"
  local out rc=0
  out=$(run_corrections_cli_in_api "$cli_py" "$tx_mod" "$inv_file" rollback "${cli_args[@]}") || rc=$?
  printf '%s\n' "$out" >>"$LOG"
  [[ $rc == 0 ]] || die "guarded clinical rollback FAILED (rc=$rc); barrier stays ON (no fake green)"

  printf '%s\n' "$out" > "$STATE/clinical-rollback-verified.done"
  say "guarded clinical rollback verified full-table clinical pre-image digest $preimage_sha; recorded $STATE/clinical-rollback-verified.done"
}

cache_provision() {
  if [[ -n ${CORRECTIONS_PATCHES_FILE:-} ]]; then
    need registry-corrections
  else
    need backend-barrier
  fi
  not cache-provision; require_barrier
  local vbase vsha got_vsha mbase msha got_msha
  vbase=$(basename "${VECTOR_CACHE_FILE:?VECTOR_CACHE_FILE required}")
  vsha=${VECTOR_CACHE_SHA256:?VECTOR_CACHE_SHA256 required}
  [[ $(sha256_file "$VECTOR_CACHE_FILE") == "$vsha" ]] || die "VECTOR_CACHE_FILE sha256 changed"

  # 1. Provision format-3 vector cache atomically without deleting any existing files
  "$DOCKER" run --rm -i -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import os,sys; p='/data/' + sys.argv[1]; t=p + '.part'; open(t,'wb').write(sys.stdin.buffer.read()); os.replace(t,p)" \
    "$vbase" < "$VECTOR_CACHE_FILE" >>"$LOG" 2>&1 || die "failed to write vector cache into $V4_DATA_VOL"
  got_vsha=$("$DOCKER" run --rm -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import hashlib,sys; print(hashlib.sha256(open('/data/'+sys.argv[1],'rb').read()).hexdigest())" "$vbase")
  [[ $got_vsha == "$vsha" ]] || die "provisioned vector cache sha256 mismatch ($got_vsha != $vsha)"

  # 2. Provision BOTH immutable legacy snapshots (2,326-row old baseline + 8,259-row latest snapshot)
  provision_immutable_snapshot "${LEGACY_OLD_SNAPSHOT_FILE:?}" "$LEGACY_OLD_HASH"
  provision_immutable_snapshot "${LEGACY_LATEST_SNAPSHOT_FILE:?}" "$LEGACY_LATEST_HASH"

  # 3. Provision strict read-only legacy bindings manifest
  mbase=$(basename "$LEGACY_BINDINGS_VOL_PATH")
  msha=${LEGACY_BINDINGS_SHA256:?LEGACY_BINDINGS_SHA256 required}
  [[ $(sha256_file "${LEGACY_BINDINGS_FILE:?}") == "$msha" ]] || die "LEGACY_BINDINGS_FILE sha256 changed"
  validate_legacy_bindings_manifest "$LEGACY_BINDINGS_FILE" >/dev/null || die "LEGACY_BINDINGS_FILE failed validation"
  "$DOCKER" run --rm -i -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import os,sys; p='/data/' + sys.argv[1]; t=p + '.part'; open(t,'wb').write(sys.stdin.buffer.read()); os.chmod(t, 0o444); os.replace(t,p)" \
    "$mbase" < "$LEGACY_BINDINGS_FILE" >>"$LOG" 2>&1 || die "failed to write $mbase into $V4_DATA_VOL"
  got_msha=$("$DOCKER" run --rm -v "$V4_DATA_VOL:/data" "$ENGINE_TAG" \
    python -c "import hashlib,sys; print(hashlib.sha256(open('/data/'+sys.argv[1],'rb').read()).hexdigest())" "$mbase")
  [[ $got_msha == "$msha" ]] || die "provisioned legacy bindings manifest sha256 mismatch ($got_msha != $msha)"

  done_ cache-provision
}

engine_start() {
  local img=$1; shift
  "$DOCKER" run -d --name "$V4" --network "$V4_NET" --restart unless-stopped \
    --env-file "$V4D/v4.env" \
    -v "$V4_DATA_VOL:/data" \
    "$@" "$img" >/dev/null || return 1
  "$DOCKER" network connect --alias "$V4" "$PLATFORM_NET" "$V4" || return 1
  wait_healthy "$V4" "$ENGINE_HEALTH_WAIT_S"
}

engine_verify() {
  local m mounts chash
  [[ $("$DOCKER" inspect -f '{{.Image}}' "$V4") == "${ENGINE_IMAGE_ID:?}" ]] || { say "engine image mismatch"; return 1; }
  mounts=$("$DOCKER" inspect -f '{{range .Mounts}}{{.Type}}|{{.Source}}|{{.Name}}|{{.Destination}}|{{.RW}} {{end}}' "$V4")
  [[ $mounts == *"|$V4_DATA_VOL|/data|true"* ]] || { say "engine data volume mount wrong: $mounts"; return 1; }
  [[ $("$DOCKER" inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$V4") == *"$PLATFORM_NET"* ]] || { say "engine missing $PLATFORM_NET"; return 1; }
  [[ $("$DOCKER" inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$V4") == *"$V4_NET"* ]] || { say "engine missing $V4_NET"; return 1; }

  m=$(engine_meta) || { say "API cannot read engine meta"; return 1; }
  say "engine meta: $m"
  [[ $(jget "$m" rows) == "$AFTER_EXPECT_OFFERABLE_ROWS" ]] || { say "engine rows != $AFTER_EXPECT_OFFERABLE_ROWS"; return 1; }
  [[ $(jget "$m" vectors_ready) == True ]] || { say "engine vectors_ready != True"; return 1; }
  [[ $(jget "$m" integrity_ok) == True ]] || { say "engine integrity_ok != True"; return 1; }
  [[ $(jget "$m" sync_source) == postgres ]] || { say "engine sync_source != postgres"; return 1; }
  [[ $(jget "$m" registry_receipt_capability) == postgres_receipt_projection ]] || { say "engine registry_receipt_capability != postgres_receipt_projection"; return 1; }
  [[ $(jget "$m" image_id) == "$ENGINE_IMAGE_ID" ]] || { say "engine identity.image_id != $ENGINE_IMAGE_ID"; return 1; }
  [[ $(jget "$m" commit) == "${EXPECT_ENGINE_COMMIT:?}" ]] || { say "engine identity.commit != $EXPECT_ENGINE_COMMIT"; return 1; }
  [[ $(jget "$m" in_progress) == 0 ]] || { say "engine in_progress != 0"; return 1; }
  [[ -z $(jget "$m" last_sync_error) ]] || { say "engine last_sync_error non-empty: $(jget "$m" last_sync_error)"; return 1; }

  # Verify strict legacy binding manifest active & single-hash unset
  [[ $(jget "$m" legacy_registry_bindings_file) == "$LEGACY_BINDINGS_VOL_PATH" ]] || { say "engine legacy_registry_bindings_file mismatch"; return 1; }
  [[ -z $(jget "$m" legacy_registry_hash) ]] || { say "engine legacy_registry_hash must be unset"; return 1; }
  [[ $(jget "$m" legacy_bindings_mode) == manifest ]] || { say "engine legacy_bindings.mode != manifest"; return 1; }
  [[ -z $(jget "$m" legacy_bindings_error) ]] || { say "engine legacy_bindings.error non-empty: $(jget "$m" legacy_bindings_error)"; return 1; }
  [[ $(jget "$m" legacy_bindings_sha256) == "${LEGACY_BINDINGS_SHA256:?}" ]] || { say "engine legacy_bindings.sha256 mismatch"; return 1; }

  # Verify immutable snapshots for current served registry + BOTH legacy snapshots
  chash=$(jget "$m" content_hash)
  [[ -n $chash ]] || { say "engine content_hash empty"; return 1; }
  "$DOCKER" exec "$V4" python -c "import pathlib,sys; from uzcure_v4.service import _load_verified_snapshot_rows; p=next(pathlib.Path('/data').glob(f'registry-{sys.argv[1]}*.jsonl')); h=p.stem.split('registry-',1)[1]; _load_verified_snapshot_rows(p,h); print(h)" "$chash" >>"$LOG" 2>&1 \
    || { say "current registry snapshot missing or corrupt for $chash"; return 1; }
  "$DOCKER" exec "$V4" python -c "import pathlib,sys; from uzcure_v4.service import _load_verified_snapshot_rows; _load_verified_snapshot_rows(pathlib.Path('/data/registry-'+sys.argv[1]+'.jsonl'), sys.argv[1]); print('ok')" "$LEGACY_OLD_HASH" >>"$LOG" 2>&1 \
    || { say "legacy old (2326) snapshot verification failed inside running engine"; return 1; }
  "$DOCKER" exec "$V4" python -c "import pathlib,sys; from uzcure_v4.service import _load_verified_snapshot_rows; _load_verified_snapshot_rows(pathlib.Path('/data/registry-'+sys.argv[1]+'.jsonl'), sys.argv[1]); print('ok')" "$LEGACY_LATEST_HASH" >>"$LOG" 2>&1 \
    || { say "legacy latest (8259) snapshot verification failed inside running engine"; return 1; }

  # Verify actual old/new job read compatibility (read-only, no patient data printed)
  local compat_out
  compat_out=$(verify_legacy_job_read_compat) || { say "legacy old/new job read compatibility check failed"; return 1; }
  say "legacy job read compatibility verified: $compat_out"
}

engine_rollback_now() {
  "$DOCKER" ps -a --format '{{.Names}}' | grep -qx "$V4_OLD_KEEP" || die "kept engine container $V4_OLD_KEEP not found; manual recovery required ($STATE/engine-container.before.json)"
  "$DOCKER" stop -t 30 "$V4" >>"$LOG" 2>&1 || true
  "$DOCKER" rm "$V4" >>"$LOG" 2>&1 || true
  "$DOCKER" rename "$V4_OLD_KEEP" "$V4"
  "$DOCKER" start "$V4" >/dev/null
  wait_healthy "$V4" "$ENGINE_HEALTH_WAIT_S" || die "OLD ENGINE NOT HEALTHY - barrier stays ON; operator attention now"
  say "old engine container restored: $(engine_meta || echo unreadable)"
}

engine() {
  need cache-provision; not engine; require_barrier
  [[ $(revision) == "$TARGET_HEAD" ]] || die "alembic_version is $(revision), expected $TARGET_HEAD before engine cutover"
  verify_ro_grants present || die "read-only grants invalid before engine cutover"
  zero_jobs || die "work appeared before engine cutover"

  "$DOCKER" stop -t 30 "$V4" >>"$LOG" 2>&1
  "$DOCKER" rename "$V4" "$V4_OLD_KEEP"

  local -a extra_args=(
    -e "V4_IMAGE_ID=$ENGINE_IMAGE_ID"
    -e "V4_REGISTRY_RECEIPT_PROJECTION=required"
    -e "V4_LEGACY_REGISTRY_BINDINGS_FILE=$LEGACY_BINDINGS_VOL_PATH"
  )

  if engine_start "$ENGINE_TAG" "${extra_args[@]}" && engine_verify; then
    done_ engine
    return
  fi
  say "candidate engine failed verification; automatically restoring kept engine container $V4_OLD_KEEP"
  engine_rollback_now
  die "engine rolled back to $V4_OLD_KEEP; barrier stays ON"
}

engine_rollback() {
  require_barrier
  engine_rollback_now
  rm -f "$STATE/engine.done"
  done_ engine-rollback
}

backend_rollback() {
  need backup
  require_barrier
  backend_rescue_recover_now
}

barrier_off() {
  local mode_pair=none
  if [[ -f $STATE/backend-barrier.done && -f $STATE/cache-provision.done && -f $STATE/engine.done && ! -f $STATE/engine-rollback.done && ! -f $STATE/backend-rescue.done ]]; then
    mode_pair=forward
  elif [[ -f $STATE/backend-rescue.done && ! -f $STATE/backend-barrier.done && ! -f $STATE/engine.done ]]; then
    mode_pair=rescue
  elif [[ ! -f $STATE/backend-barrier.done && ! -f $STATE/engine.done && ! -f $STATE/backend-rescue.done ]]; then
    mode_pair=unmutated
  else
    die "release is in an incompatible or half-applied state; complete forward cutover OR backend-rollback to verified rescue pair before lifting barrier; barrier stays ON"
  fi

  if [[ $mode_pair == forward ]]; then
    [[ $("$DOCKER" inspect -f '{{.Image}}' "$API") == "${API_IMAGE_ID:?}" ]] || die "API image is not $API_IMAGE_ID"
    [[ $(revision) == "$TARGET_HEAD" ]] || die "alembic_version is $(revision), expected $TARGET_HEAD"
    if [[ ${ALLOW_PLANNED_DATA_DELTA:-0} == 1 ]]; then
      local post_cur
      post_cur=$(query_registry_digest) || die "cannot query post-cutover registry digest before barrier-off"
      [[ $(printf '%s\n' "$post_cur" | sed -n 's/^TOTAL_ROWS=//p') == "$AFTER_EXPECT_TOTAL_ROWS" ]] || die "post-cutover TOTAL_ROWS != $AFTER_EXPECT_TOTAL_ROWS"
      [[ $(printf '%s\n' "$post_cur" | sed -n 's/^OFFERABLE_ROWS=//p') == "$AFTER_EXPECT_OFFERABLE_ROWS" ]] || die "post-cutover OFFERABLE_ROWS != $AFTER_EXPECT_OFFERABLE_ROWS"
    else
      verify_registry_against "$STATE/metadata-baseline.env" || die "registry drifted before barrier-off"
    fi
    verify_ro_grants present || die "read-only grants failed before barrier-off"
    verify_v1259_runtime_grants || die "v1259 runtime table+sequence grants failed before barrier-off"
    "$DOCKER" exec "$API" python -m app.services.registry_dose_receipt_projection --check --strict >>"$LOG" 2>&1 || die "projection readiness failed before barrier-off"
    verify_strict_bound_media || die "strict principal-bound media verification failed before barrier-off"
    engine_verify || die "engine verification failed before barrier-off"
  elif [[ $mode_pair == rescue ]]; then
    if [[ -f $STATE/data-mutation-attempted.marker && ! -f $STATE/clinical-rollback-verified.done ]]; then
      die "REFUSED: clinical data mutation attempted ($STATE/data-mutation-attempted.marker); cannot lift barrier on (rescue-api + old-engine) without verified clinical rollback & full pre-image digest proof"
    fi
    verify_compatible_rescue_pair || die "compatible (rescue-api + old-engine) pair check failed before barrier-off"
  fi
  zero_jobs || die "work in flight before barrier-off"
  [[ ! -e $PRIV_LEASE_FILE ]] || die "REFUSED: unclosed privilege lease $PRIV_LEASE_FILE exists; run reconcile-privilege-lease before lifting barrier"

  env_set "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE normal
  recreate_api && [[ $(api_mode) == normal ]] || die "API NOT HEALTHY IN NORMAL MODE - operator attention now"
  if [[ $mode_pair == forward ]]; then
    engine_verify || die "post-lift engine verification failed"
    mkdir -p "$ROOT/status"
    echo "$(date -u +%FT%TZ) prod backend+engine ok $RELEASE api=$API_TAG ($API_IMAGE_ID) v4=$ENGINE_TAG ($ENGINE_IMAGE_ID) head=$TARGET_HEAD (release-prod-orchestrate-v8.sh)" >> "$ROOT/status/deploys.log"
  elif [[ $mode_pair == rescue ]]; then
    verify_compatible_rescue_pair || die "post-lift rescue pair verification failed"
    mkdir -p "$ROOT/status"
    echo "$(date -u +%FT%TZ) prod rescue-rollback ok $RELEASE api=$RESCUE_API_TAG ($RESCUE_API_IMAGE_ID) v4=$BASE_ENGINE_ID head=$(revision) (release-prod-orchestrate-v8.sh)" >> "$ROOT/status/deploys.log"
  fi
  done_ barrier-off
  say "barrier OFF (pair=$mode_pair). Preserved for recovery: dumps & baseline in $STATE/"
}

status() {
  say "phases: $(ls "$STATE" 2>/dev/null | grep -E '\.done$' | tr '\n' ' ' || true)"
  say "api=$("$DOCKER" inspect -f '{{.Config.Image}} {{.Image}} {{.State.Health.Status}}' "$API" 2>/dev/null || echo unreadable) mode(env)=$(env_get "$ENVD/app.env" PLAN_GENERATION_OPERATIONAL_MODE) mode(proc)=$(api_mode 2>/dev/null || echo unreadable)"
  say "engine=$("$DOCKER" inspect -f '{{.Config.Image}} {{.Image}} {{.State.Health.Status}}' "$V4" 2>/dev/null || echo unreadable) meta=$(engine_meta 2>/dev/null || echo unreadable)"
  say "revision=$(revision 2>/dev/null || echo unreadable) jobs_inflight=$(psql_ro -c "select count(*) from plan_generation_jobs where status in ('queued','running','approving')" 2>/dev/null || echo unreadable)"
}

case "$PHASE" in
  preflight)                 preflight ;;
  backup)                    backup ;;
  privileged-grants)         privileged_grants ;;
  backend-barrier)           backend_barrier ;;
  registry-corrections)      registry_corrections ;;
  cache-provision)           cache_provision ;;
  engine)                    engine ;;
  barrier-off)               barrier_off ;;
  engine-rollback)           engine_rollback ;;
  backend-rollback)          backend_rollback ;;
  clinical-rollback)         clinical_rollback ;;
  reconcile-privilege-lease) recover_privilege_lease || die "privilege lease reconciliation failed" ;;
  status)                    status ;;
  *) echo "unknown phase: $PHASE" >&2; exit 2 ;;
esac
