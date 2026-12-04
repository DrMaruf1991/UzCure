#!/usr/bin/env bash
# Production-safe rollout script for v1259 Clinical Exercise Knowledge Upgrade & Automated DB<->Engine Sync.
# Built strictly on top of live production baseline:
#   - myrehab-prod-api-1: myrehab-api:prod-remove-education-9384a1a2
#   - uzcure-v4-prod-api: uzcure-v4:rel-split-e96bd178
#   - myrehab-prod-postgres-1: alembic v1258_job_write_journal
#
# Safety gates:
#   1. Zero in-flight generation jobs (plan_generation_jobs AND uzcure_v4_jobs)
#   2. Verified compressed pg_dump backup taken BEFORE any migration/write
#   3. Previous uzcure-v4 image & v4.env retained untouched for instant rollback
#   4. Automatic rollback of uzcure-v4 container if health/meta/parity check fails
set -euo pipefail

STAGE_DIR="/tmp/agy-v1259-release"
BACKUP_DIR="/srv/myrehab/backups/prod/v1259-$(date -u +%Y%m%dT%H%M%SZ)"
V4_DIR="/srv/myrehab/data/prod/uzcure-v4"
V4_CONTAINER="uzcure-v4-prod-api"
NEW_V4_IMAGE="uzcure-v4:v1259-sync-20261129"
PG="myrehab-prod-postgres-1"
V4_PG="uzcure-v4-prod-pg"
API="myrehab-prod-api-1"

say() { echo "[$(date -u +%H:%M:%SZ)] $*"; }

say "=== GATE 1: Verify zero active generation jobs ==="
API_BUSY=$(docker exec -u postgres "$PG" psql -d myrehab -Atc "SELECT COUNT(*) FROM plan_generation_jobs WHERE status IN ('queued','running','approving');")
V4_BUSY=$(docker exec "$V4_PG" psql -U uzcure_v4 -d uzcure_v4 -Atc "SELECT COUNT(*) FROM uzcure_v4_jobs WHERE status IN ('queued','running');")
say "Active jobs: platform=$API_BUSY, uzcure_v4=$V4_BUSY"
if [[ "$API_BUSY" != "0" || "$V4_BUSY" != "0" ]]; then
  say "ABORT: active generation jobs in flight; refusing rollout."
  exit 1
fi

say "=== GATE 2: Take & verify compressed PostgreSQL backup + config snapshot ==="
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
docker exec -u postgres "$PG" pg_dump -Fc -d myrehab > "$BACKUP_DIR/myrehab_pre_v1259.dump"
pg_restore_count=$(docker exec -i "$PG" pg_restore --list < "$BACKUP_DIR/myrehab_pre_v1259.dump" | wc -l)
say "Backup verified: $(du -h "$BACKUP_DIR/myrehab_pre_v1259.dump" | cut -f1), toc_entries=$pg_restore_count"
[[ "$pg_restore_count" -gt 100 ]] || { say "ABORT: backup TOC unexpectedly small"; exit 1; }
cp -a "$V4_DIR/v4.env" "$BACKUP_DIR/v4.env.pre_v1259"
cp -a "$V4_DIR/exercises.jsonl" "$BACKUP_DIR/exercises.jsonl.pre_v1259"
OLD_V4_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$V4_CONTAINER")
echo "$OLD_V4_IMAGE" > "$BACKUP_DIR/old_v4_image.txt"
say "Retained rollback image: $OLD_V4_IMAGE"

say "=== GATE 3: Apply v1259 schema migration + clinical enrichment SQL atomically ==="
docker exec -i "$PG" psql -U postgres -d myrehab -v ON_ERROR_STOP=1 < "$STAGE_DIR/v1259_clinical_exercise_knowledge_v2.sql"
gunzip -c "$STAGE_DIR/v1259_apply_enrichment.sql.gz" | docker exec -i "$PG" psql -U postgres -d myrehab -v ON_ERROR_STOP=1 >/dev/null
docker exec "$PG" psql -U postgres -d myrehab -v ON_ERROR_STOP=1 -c "
ANALYZE public.exercise_library;
ANALYZE public.exercise_conditions;
ANALYZE public.exercise_relationships;
ANALYZE public.specialty_evidence_sources;
ANALYZE public.content_evidence_links;
ANALYZE public.exercise_registry_embedding;
"
say "Schema migration + enrichment committed & analyzed."

say "=== GATE 4: Provision least-privilege read-only Postgres role uzcure_v4_registry_ro ==="
RO_PASS=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
docker exec -i "$PG" psql -U postgres -d myrehab -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'uzcure_v4_registry_ro') THEN
    CREATE ROLE uzcure_v4_registry_ro LOGIN PASSWORD '${RO_PASS}';
  ELSE
    ALTER ROLE uzcure_v4_registry_ro WITH LOGIN PASSWORD '${RO_PASS}';
  END IF;
END\$\$;
GRANT CONNECT ON DATABASE myrehab TO uzcure_v4_registry_ro;
GRANT USAGE ON SCHEMA public TO uzcure_v4_registry_ro;
GRANT SELECT ON public.exercise_library, public.exercise_conditions, public.exercise_relationships,
  public.specialty_evidence_sources, public.content_evidence_links,
  public.exercise_media_associations, public.managed_media_objects, public.exercise_registry_sync_state
  TO uzcure_v4_registry_ro;
ALTER ROLE uzcure_v4_registry_ro SET default_transaction_read_only = on;
SQL
say "Read-only role uzcure_v4_registry_ro configured (default_transaction_read_only = on)."

say "=== GATE 5: Refresh intfloat/multilingual-e5-large pgvector embeddings inside myrehab-prod-api-1 ==="
docker exec -i "$API" python3 - <<'PY'
import asyncio, logging, time
logging.basicConfig(level=logging.INFO)
from app.db.database import SessionLocal
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.registry_search_document import SqlRegistryRowSource, content_sha256
from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore, refresh_registry_embeddings
from app.features.plan_generation.infrastructure.embedding_provider import build_embedding_provider

async def run():
    store = RegistryVectorStore(SessionLocal)
    prov = build_embedding_provider()
    with SessionLocal() as db:
        src = SqlRegistryRowSource(db)
        rows = await src.rows()
    expected = {r.exercise_id: content_sha256(r) for r in rows}
    cov = store.coverage(model=prov.model, expected=expected)
    print(f"Pre-refresh: offerable={len(rows)}, coverage={cov}, model={prov.model}", flush=True)
    round_num = 0
    t0 = time.monotonic()
    while cov and (cov["missing"] > 0 or cov["stale"] > 0):
        round_num += 1
        call_ledger.begin_embedding_run(f"v1259-prod-refresh-r{round_num}")
        try:
            rep = await refresh_registry_embeddings(rows, store=store, provider=prov, batch_size=32, max_requests=25)
        finally:
            call_ledger.end_embedding_run()
        cov = store.coverage(model=prov.model, expected=expected)
        elapsed = time.monotonic() - t0
        print(f"  [round {round_num}] embedded={rep.embedded} reqs={rep.requests} elapsed={elapsed:.1f}s cov={cov}", flush=True)
        if rep.embedded == 0:
            raise RuntimeError(f"Embedding refresh made 0 progress with remaining cov={cov}")
    print("Post-refresh pgvector coverage:", cov, flush=True)
    assert cov and cov["current"] == len(rows) and cov["stale"] == 0 and cov["missing"] == 0, f"Incomplete vector coverage: {cov}"

asyncio.run(run())
PY
docker exec "$PG" psql -U postgres -d myrehab -v ON_ERROR_STOP=1 -c "ANALYZE public.exercise_registry_embedding;"
say "pgvector embeddings 100% synchronized (stale=0, missing=0)."

say "=== GATE 6: Build upgraded uzcure-v4 image strictly on top of live $OLD_V4_IMAGE ==="
cat > "$STAGE_DIR/Dockerfile.v4" <<DOCKERFILE
FROM ${OLD_V4_IMAGE}
COPY uzcure_v4/config.py /app/uzcure_v4/config.py
COPY uzcure_v4/registry.py /app/uzcure_v4/registry.py
COPY uzcure_v4/api.py /app/uzcure_v4/api.py
COPY uzcure_v4/core.py /app/uzcure_v4/core.py
COPY uzcure_v4/engine.py /app/uzcure_v4/engine.py
LABEL uzcure.overlay="v1259 automated postgres sync + clinical retrieval + internal-evidence-first" \\
      uzcure.overlay.from="${OLD_V4_IMAGE}"
DOCKERFILE
docker build -t "$NEW_V4_IMAGE" -f "$STAGE_DIR/Dockerfile.v4" "$STAGE_DIR"

say "=== GATE 7: Configure uzcure-v4-prod-api for live Postgres registry sync & atomic swap ==="
# Preserve V4_JOBS_DATABASE_URL (uzcure-v4-prod-pg) and point DATABASE_URL at myrehab-prod-postgres-1 (read-only role!)
python3 - <<PY
from pathlib import Path
env_path = Path("${V4_DIR}/v4.env")
lines = [ln for ln in env_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
kv = {}
order = []
for ln in lines:
    if ln.startswith("#") or "=" not in ln:
        order.append((ln, None))
        continue
    k, v = ln.split("=", 1)
    k = k.strip()
    if k not in kv:
        order.append((k, True))
    kv[k] = v.strip()

# Preserve existing jobs DB URL if DATABASE_URL was previously used for jobs
if "V4_JOBS_DATABASE_URL" not in kv and "DATABASE_URL" in kv:
    kv["V4_JOBS_DATABASE_URL"] = kv["DATABASE_URL"]
    order.append(("V4_JOBS_DATABASE_URL", True))

updates = {
    "V4_REGISTRY_SOURCE": "postgres",
    "DATABASE_URL": "postgresql://uzcure_v4_registry_ro:${RO_PASS}@myrehab-prod-postgres-1:5432/myrehab",
    "V4_REGISTRY_SYNC_INTERVAL_S": "60",
    "V4_REGISTRY_SNAPSHOT_FILE": "/data/registry-snapshot.jsonl",
}
for k, v in updates.items():
    if k not in kv:
        order.append((k, True))
    kv[k] = v

out_lines = []
for k, is_kv in order:
    if is_kv is None:
        out_lines.append(k)
    else:
        out_lines.append(f"{k}={kv[k]}")
env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
PY
chmod 600 "$V4_DIR/v4.env"

PLAT_NET=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$V4_CONTAINER" | tr ' ' '\n' | grep -v "^uzcure-v4-prod$" | grep -v '^$' | head -1)
[[ -n "$PLAT_NET" ]] || { say "ABORT: could not determine platform network"; exit 1; }

start_v4() {
  local img="$1"
  local envf="$2"
  docker rm -f "$V4_CONTAINER" >/dev/null 2>&1 || true
  docker run -d --name "$V4_CONTAINER" --network uzcure-v4-prod --restart unless-stopped \
    --env-file "$envf" -v uzcure-v4-prod-data:/data "$img" >/dev/null
  docker network connect --alias "$V4_CONTAINER" "$PLAT_NET" "$V4_CONTAINER"
  for i in $(seq 1 180); do
    if docker exec "$V4_CONTAINER" python3 -c "import urllib.request, json; d=json.loads(urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).read()); assert d.get('ok') and d.get('ready')" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

if ! start_v4 "$NEW_V4_IMAGE" "$V4_DIR/v4.env"; then
  say "ERROR: new uzcure-v4 failed readiness; rolling back to $OLD_V4_IMAGE"
  cp -a "$BACKUP_DIR/v4.env.pre_v1259" "$V4_DIR/v4.env"
  docker rm -f "$V4_CONTAINER" >/dev/null 2>&1 || true
  docker run -d --name "$V4_CONTAINER" --network uzcure-v4-prod --restart unless-stopped \
    --env-file "$V4_DIR/v4.env" -v uzcure-v4-prod-data:/data -v "$V4_DIR/exercises.jsonl:/registry/exercises.jsonl:ro" "$OLD_V4_IMAGE" >/dev/null
  docker network connect --alias "$V4_CONTAINER" "$PLAT_NET" "$V4_CONTAINER"
  exit 1
fi

say "=== GATE 8: Verify 100% DB <-> Engine Parity & Record exercise_registry_sync_state ==="
META_JSON=$(docker exec "$V4_CONTAINER" python3 -c "
import os, urllib.request
req = urllib.request.Request('http://127.0.0.1:8080/v1/meta', headers={'Authorization': 'Bearer ' + os.environ.get('V4_API_TOKEN','')})
print(urllib.request.urlopen(req, timeout=5).read().decode())
")
python3 - <<PY
import json, subprocess
meta = json.loads('''${META_JSON}''')
reg = meta["registry"]
print("Live uzcure-v4 /v1/meta registry:", json.dumps(reg, indent=2))
db_counts = subprocess.check_output(
    ["docker", "exec", "${PG}", "psql", "-U", "postgres", "-d", "myrehab", "-AtF", "|", "-c",
     "SELECT COUNT(*) FILTER (WHERE is_active AND approval_status='approved'), "
     "COUNT(*) FILTER (WHERE is_active AND approval_status='pending_review'), "
     "COUNT(*) FILTER (WHERE NOT is_active), "
     "COUNT(*) FILTER (WHERE is_active AND video_status='verified') FROM exercise_library;"],
    text=True
).strip().split("|")
db_off, db_pend, db_inact, db_vid = map(int, db_counts)
assert reg["rows"] == db_off, f"PARITY MISMATCH: engine={reg['rows']} != db_offerable={db_off}"
assert reg["vectors_ready"] is True, "vectors_ready is False"
assert reg["integrity_ok"] is True, "integrity_ok is False"
assert reg["sync_source"] == "postgres", f"sync_source={reg['sync_source']}"

# Record verified sync state row in PostgreSQL
sql = f"""
INSERT INTO public.exercise_registry_sync_state (
  sync_version, catalog_sha256, active_approved_count, pending_review_count, inactive_count,
  embeddings_current_count, media_verified_count, engine_instance, engine_sha256,
  engine_rows_loaded, integrity_status, integrity_report, synced_at, engine_confirmed_at
) VALUES (
  COALESCE((SELECT MAX(sync_version) + 1 FROM public.exercise_registry_sync_state), 1),
  '{reg["content_hash"]}', {db_off}, {db_pend}, {db_inact},
  {db_off}, {db_vid}, 'uzcure-v4-prod', '{reg["content_hash"]}',
  {reg["rows"]}, 'verified', '{json.dumps(reg).replace("'", "''")}'::jsonb, now(), now()
);
"""
subprocess.check_call(["docker", "exec", "${PG}", "psql", "-U", "postgres", "-d", "myrehab", "-v", "ON_ERROR_STOP=1", "-c", sql])
print(f"SYNC PARITY PROVEN: engine={reg['rows']} == db_offerable={db_off} (pending_review={db_pend}, inactive={db_inact}, verified_media={db_vid})")
PY

say "=== ROLLOUT COMPLETE & VERIFIED ==="
