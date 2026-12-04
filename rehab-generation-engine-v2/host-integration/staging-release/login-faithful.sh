#!/usr/bin/env bash
# Sign-in for the 6 demo roles through the real API server of image $1, on a copy of live staging
# taken now (live owners and roles: myrehab_app serves), own internal network.
set -uo pipefail
IMG=$1; NET=login-net; DBC=login-db; APIC=login-api; PGIMG=$(docker inspect -f '{{.Config.Image}}' myrehab-staging-postgres-1)
cleanup(){ docker rm -f $DBC $APIC >/dev/null 2>&1; docker network rm $NET >/dev/null 2>&1; rm -f /tmp/login.dump; }
cleanup; trap cleanup EXIT
docker exec myrehab-staging-postgres-1 pg_dump -U postgres -Fc myrehab_staging > /tmp/login.dump
docker network create --internal $NET >/dev/null
docker run -d --name $DBC --network $NET -e POSTGRES_PASSWORD=login -e POSTGRES_DB=myrehab_staging "$PGIMG" >/dev/null
for _ in $(seq 1 60); do docker exec $DBC pg_isready -U postgres -q && break; sleep 2; done
docker exec myrehab-staging-postgres-1 pg_dumpall -U postgres --globals-only --no-role-passwords | grep -v '^ALTER ROLE postgres ' | docker exec -i $DBC psql -U postgres -q >/dev/null 2>&1
docker exec -i $DBC pg_restore -U postgres -d myrehab_staging < /tmp/login.dump 2>/dev/null
docker exec $DBC psql -U postgres -d myrehab_staging -q -c "ALTER ROLE myrehabadmin PASSWORD 'login'" -c "ALTER ROLE myrehab_app PASSWORD 'login'" -c "ALTER DATABASE myrehab_staging OWNER TO myrehabadmin"
OWN=postgresql://myrehabadmin:login@$DBC:5432/myrehab_staging; APP=postgresql://myrehab_app:login@$DBC:5432/myrehab_staging
docker run -d --name $APIC --network $NET --env-file /srv/myrehab/env/staging/app.env -e DATABASE_URL=$OWN -e APP_DATABASE_URL=$APP \
  -e RATE_LIMIT_DATABASE_URL=$OWN -e DB_SSLMODE=disable -e REAL_API_GATE=off -e OPENAI_API_KEY= -e REDIS_URL= \
  --entrypoint python "$IMG" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >/dev/null
for _ in $(seq 1 60); do docker exec $APIC python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health/live')" 2>/dev/null && break; sleep 2; done
docker exec -i $APIC python - <<'PY'
import json, secrets, urllib.request, urllib.error
from sqlalchemy import text
from app.core.config import settings
from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.api.endpoints.auth import _normalize_uz_phone
from app.core.encryption import hash_field
H = {"Content-Type": "application/json", "Host": "api-staging.uzcure.com", "Origin": "https://staging.uzcure.com"}
def call(path, body=None, token=None):
    h = dict(H); token and h.update(Authorization="Bearer " + token)
    req = urllib.request.Request("http://127.0.0.1:8000" + path, data=json.dumps(body).encode() if body is not None else None, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, {"error": e.read()[:90]}
# Throwaway password on THIS COPY only (discarded with the copy); the live accounts are never touched.
pw = "Copy-" + secrets.token_urlsafe(12)
db = SessionLocal(); db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
phones = {}
for role, env in [("doctor","DOCTOR"),("gp","GP"),("clinic_admin","CLINIC_ADMIN"),("nurse","NURSE"),("patient","PATIENT"),("caregiver","CAREGIVER")]:
    phone = _normalize_uz_phone(str(getattr(settings, "WORKSPACE_ACCESS_%s_PHONE" % env)))
    phones[role] = phone
    db.execute(text("UPDATE users SET hashed_password=:p WHERE phone_hash=:h"), {"p": get_password_hash(pw), "h": hash_field(phone)})
db.commit()
for role in phones:
    s1, b1 = call("/api/auth/workspace-access", {"role": role})
    s2, b2 = call("/api/auth/login", {"phone": phones[role], "password": pw})
    ctx = call("/api/auth/session-context", token=b2.get("access_token")) if b2.get("access_token") else (None, {})
    print(f"{role:13} button {s1} clinic={b1.get('current_clinic_id')} | password {s2} clinic={b2.get('current_clinic_id')} | session-context {ctx[0]} {json.dumps({k: v for k, v in ctx[1].items() if 'clinic' in k or 'access' in k})[:120]}")
    __import__("time").sleep(13)  # login rate limit per address
PY
docker logs $APIC 2>&1 | grep -iE "\"level\": \"(ERROR|CRITICAL)\"|Traceback" | grep -v "Skipping FastAPI" | cut -c1-200 | head -5
