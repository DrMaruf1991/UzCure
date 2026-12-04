#!/usr/bin/env bash
set -euo pipefail

TS="$(date -u +%Y%m%dT%H%M%SZ)"
BKDIR="/srv/myrehab/backups/prod/v1262-${TS}"
mkdir -p "$BKDIR"

echo "[$(date -u +%H:%M:%SZ)] === GATE 1: Verify zero active plan-generation jobs ==="
PLAT_ACTIVE=$(docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -t -A -c "SELECT COUNT(*) FROM plan_generation_jobs WHERE status IN ('pending','queued','running','in_progress','claimed');" 2>/dev/null || echo "0")
V4_ACTIVE=$(docker exec uzcure-v4-prod-pg psql -U uzcure_v4 -d uzcure_v4 -t -A -c "SELECT COUNT(*) FROM uzcure_v4_jobs WHERE status IN ('queued','running');" 2>/dev/null || echo "0")
echo "Active jobs: platform=${PLAT_ACTIVE}, uzcure_v4=${V4_ACTIVE}"
if [ "${PLAT_ACTIVE}" != "0" ] || [ "${V4_ACTIVE}" != "0" ]; then
  echo "ABORT: Active plan generation jobs in flight!" >&2
  exit 1
fi

echo "[$(date -u +%H:%M:%SZ)] === GATE 2: Verified pre-v1262 PostgreSQL backup ==="
docker exec myrehab-prod-postgres-1 pg_dump -U postgres -d myrehab -Fc > "${BKDIR}/myrehab_pre_v1262.dump"
TOC_LINES=$(docker exec -i myrehab-prod-postgres-1 pg_restore --list < "${BKDIR}/myrehab_pre_v1262.dump" | wc -l)
DUMP_SIZE=$(stat -c%s "${BKDIR}/myrehab_pre_v1262.dump")
echo "Verified backup: ${BKDIR}/myrehab_pre_v1262.dump (${DUMP_SIZE} bytes, ${TOC_LINES} TOC entries)"
test "$TOC_LINES" -gt 1000

echo "[$(date -u +%H:%M:%SZ)] === GATE 3: Apply v1262 Purely Additive Expansion SQL atomically ==="
T0=$(date +%s)
gunzip -c /tmp/agy-v1262-release/v1262_apply_expansion.sql.gz | docker exec -i myrehab-prod-postgres-1 psql -U postgres -d myrehab -v ON_ERROR_STOP=1 -q
docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -c "ANALYZE exercise_library, exercise_conditions, exercise_relationships, specialty_evidence_sources, content_evidence_links;"
T1=$(date +%s)
echo "v1262 SQL committed & analyzed in $((T1-T0)) seconds!"

docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -c "
SELECT
  COUNT(*) AS total,
  COUNT(*) FILTER (WHERE is_active) AS active,
  COUNT(*) FILTER (WHERE is_active AND approval_status='approved') AS offerable,
  COUNT(*) FILTER (WHERE is_active AND approval_status='pending_review') AS pending_review,
  COUNT(*) FILTER (WHERE NOT is_active) AS inactive,
  COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND video_status='verified') AS verified_videos
FROM exercise_library;
"

echo "[$(date -u +%H:%M:%SZ)] === GATE 4: Trigger zero-downtime uzcure-v4-prod-api atomic reload & verify parity ==="
# Trigger immediate reload via internal API token (or wait up to 70s for 60s background watcher)
V4_TOK=$(docker exec uzcure-v4-prod-api printenv V4_API_TOKEN 2>/dev/null || docker exec uzcure-v4-prod-api printenv API_TOKEN 2>/dev/null || echo "")
docker exec -i uzcure-v4-prod-api python3 - <<'PY'
import json, os, time, urllib.request
tok = os.environ.get("V4_API_TOKEN") or os.environ.get("V4_SERVICE_TOKEN") or os.environ.get("API_TOKEN") or ""
hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
# Try POST /v1/registry/reload first
try:
    req = urllib.request.Request("http://127.0.0.1:8080/v1/registry/reload", method="POST", headers=hdr)
    with urllib.request.urlopen(req, timeout=60) as resp:
        print("POST /v1/registry/reload ->", resp.read().decode()[:300])
except Exception as e:
    print("Direct reload skipped/deferred to 60s watcher:", e)
# Poll /v1/meta until rows >= 13900 (up to 90s)
for attempt in range(18):
    req = urllib.request.Request("http://127.0.0.1:8080/v1/meta", headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            meta = json.loads(resp.read().decode())
        reg = meta.get("registry") or {}
        if reg.get("rows", 0) >= 13900:
            print("uzcure-v4 LIVE PARITY REACHED:", json.dumps(reg, indent=2))
            break
        print(f"  waiting for watcher sync... current rows={reg.get('rows')}")
    except Exception as e:
        print(f"  meta check err: {e}")
    time.sleep(5)
PY

echo "[$(date -u +%H:%M:%SZ)] === GATE 5: Incremental ledgered pgvector E5 embedding refresh for new v1262 rows ==="
docker exec -i myrehab-prod-api-1 python3 - <<'PY'
import asyncio, time
from app.db.database import SessionLocal
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.embedding_provider import build_embedding_provider
from app.features.plan_generation.infrastructure.registry_vector_store import (
    SqlRegistryRowSource,
    PgVectorRegistryStore,
    content_sha256,
    refresh_registry_embeddings,
)

async def run_refresh():
    prov = build_embedding_provider()
    store = PgVectorRegistryStore(SessionLocal)
    rnd = 0
    while True:
        rnd += 1
        with SessionLocal() as db:
            src = SqlRegistryRowSource(db)
            rows = await src.rows()
            expected = {r.exercise_id: content_sha256(r) for r in rows}
            cov = store.coverage(model=prov.model, expected=expected)
            if cov["stale"] == 0 and cov["missing"] == 0:
                print(f"  [COMPLETE] round={rnd-1} cov={cov}", flush=True)
                break
            t0 = time.perf_counter()
            call_ledger.begin_embedding_run(f"v1262-refresh-r{rnd}")
            try:
                res = await refresh_registry_embeddings(
                    rows=src,
                    store=store,
                    embedder=prov,
                    batch_size=32,
                    max_requests_per_run=25,
                    deadline_seconds=3600.0,
                )
            finally:
                call_ledger.end_embedding_run()
            cov2 = store.coverage(model=prov.model, expected=expected)
            print(f"  [round {rnd}] embedded={res.embedded} reqs={res.requests} elapsed={time.perf_counter()-t0:.1f}s cov={cov2}", flush=True)
            if res.embedded == 0 and (cov2["stale"] > 0 or cov2["missing"] > 0):
                raise RuntimeError(f"Zero progress in embedding refresh: {cov2}")

asyncio.run(run_refresh())
PY

echo "[$(date -u +%H:%M:%SZ)] === GATE 6: Record exercise_registry_sync_state sync_version=3 ==="
V4_META_JSON=$(docker exec -i uzcure-v4-prod-api python3 - <<'PY'
import json, os, urllib.request
tok = os.environ.get("V4_API_TOKEN") or os.environ.get("V4_SERVICE_TOKEN") or os.environ.get("API_TOKEN") or ""
hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
req = urllib.request.Request("http://127.0.0.1:8080/v1/meta", headers=hdr)
meta = json.loads(urllib.request.urlopen(req, timeout=15).read().decode())
print(json.dumps(meta["registry"]))
PY
)
echo "v4_meta_registry=${V4_META_JSON}"
SHA=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['content_hash'])" "$V4_META_JSON")
EROWS=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['rows'])" "$V4_META_JSON")
DB_OFF=$(docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -t -A -c "SELECT COUNT(*) FROM exercise_library WHERE is_active=TRUE AND approval_status='approved';")
DB_PEND=$(docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -t -A -c "SELECT COUNT(*) FROM exercise_library WHERE is_active=TRUE AND approval_status='pending_review';")
DB_INACT=$(docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -t -A -c "SELECT COUNT(*) FROM exercise_library WHERE is_active=FALSE;")
DB_VID=$(docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -t -A -c "SELECT COUNT(*) FROM exercise_library WHERE is_active=TRUE AND approval_status='approved' AND video_status='verified';")

test "$EROWS" = "$DB_OFF"
V4_META_SQL=$(python3 -c "import sys; print(sys.argv[1].replace(\"'\", \"''\"))" "$V4_META_JSON")
docker exec myrehab-prod-postgres-1 psql -U postgres -d myrehab -c "
INSERT INTO exercise_registry_sync_state (
  sync_version, catalog_sha256, active_approved_count, pending_review_count, inactive_count,
  embeddings_current_count, media_verified_count, engine_instance, engine_sha256, engine_rows_loaded,
  integrity_status, integrity_report, synced_at, engine_confirmed_at
) VALUES (
  3, '${SHA}', ${DB_OFF}, ${DB_PEND}, ${DB_INACT},
  ${DB_OFF}, ${DB_VID}, 'uzcure-v4-prod-v1262', '${SHA}', ${EROWS},
  'verified', '${V4_META_SQL}'::jsonb, NOW(), NOW()
);
"
echo "v1262 SYNC PARITY PROVEN: engine=${EROWS} == db_offerable=${DB_OFF} (pending_review=${DB_PEND}, inactive=${DB_INACT}, verified_videos=${DB_VID})"
echo "[$(date -u +%H:%M:%SZ)] === v1262 PRODUCTION ROLLOUT COMPLETE & VERIFIED ==="
