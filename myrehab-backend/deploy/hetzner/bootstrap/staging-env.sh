#!/usr/bin/env bash
# Writes staging's app.env and mobile.env on the host. Staging runs the release
# candidate with synthetic data only: no SMS, push, e-mail or storage keys, and
# fresh secrets of its own.
#
# STAGING IS A REAL DEPLOYMENT (S1/ENV-1, owner 2026-10-09: "work like in
# production"). It ran ENVIRONMENT=development, and every gate that read the
# label took its development branch: the unsigned DRAFT clinical policy (which
# has no generation_mode, so doctor proposals were off), no LLM preflight,
# credentialed localhost CORS, legacy unkeyed signatures, inert fixture guards
# and wrong telemetry labels. It now declares ENVIRONMENT=staging and
# DEPLOYMENT_CLASS=staging (app/core/deployment_class.py), so every gate
# answers as production does. Consequences, both deliberate:
#   - the policy bundle must be the physician-signed one, with its approved hash
#     already in app.env (PLAN_V3_APPROVED_POLICY_HASH); an unsigned draft is
#     refused at boot;
#   - fixture-mode generation is refused in a real deployment, so the provider
#     key the operator placed in app.env (OPENAI_API_KEY) is kept.
#
#   bash staging-env.sh <path-to-signed-policy-bundle.json>
# Re-running keeps the existing secrets, the approved policy hash and the key.
set -euo pipefail
ROOT=/srv/myrehab
E=$ROOT/env/staging
BUNDLE=${1:?path to the draft policy bundle json}
umask 077

keep() {  # keep <name> <generator>: reuse the value already in app.env
  local v; v=$(grep -m1 "^$1=" "$E/app.env" 2>/dev/null | cut -d= -f2- || true)
  [[ -n $v ]] && echo "$v" || eval "$2"
}
hex() { openssl rand -hex 32; }
fernet() { openssl rand -base64 32 | tr '+/' '-_'; }

set -a; . "$E/db.env"; set +a
# The production role model (db-roles.sh): the api migrates as the owner and
# serves as myrehab_app; the mobile API only ever uses myrehab_mobile_app.
[[ -f $E/roles.env ]] || { echo "run db-roles.sh staging first" >&2; exit 1; }
set -a; . "$E/roles.env"; set +a
url() { echo "postgresql://$1:$2@postgres:5432/$POSTGRES_DB"; }
OWNER_DB=$(url myrehabadmin "$OWNER_PASSWORD")
APP_DB=$(url myrehab_app "$APP_PASSWORD")
MOBILE_DB=$(url myrehab_mobile_app "$MOBILE_PASSWORD")

SECRET_KEY=$(keep SECRET_KEY hex)
CSRF_SECRET=$(keep CSRF_SECRET hex)
CRON_SECRET=$(keep CRON_SECRET hex)
SIGNING=$(keep MYREHAB_SIGNING_KEY_V1 hex)
ENC=$(keep ENCRYPTION_KEY_V1 fernet)
BLIND=$(keep BLIND_INDEX_KEY_V1 fernet)
SEEDPW=$(keep SEED_TEST_USER_PASSWORD hex)
POLICY=$(jq -c . "$BUNDLE")
APPROVED_POLICY=$(keep PLAN_V3_APPROVED_POLICY_HASH true)
[[ -n $APPROVED_POLICY ]] || { echo "staging is a real deployment: put the signed policy's PLAN_V3_APPROVED_POLICY_HASH in $E/app.env first" >&2; exit 1; }
PROVIDER_KEY=$(keep OPENAI_API_KEY true)

common() {
cat <<EOF
ENVIRONMENT=staging
DEPLOYMENT_CLASS=staging
DEBUG=false
OTP_ECHO_ENABLED=false
MYREHAB_CSRF_ENABLED=true
COOKIE_SECURE=true
COOKIE_SAMESITE=lax
SECRET_KEY=$SECRET_KEY
CSRF_SECRET=$CSRF_SECRET
CRON_SECRET=$CRON_SECRET
MYREHAB_SIGNING_KEY_V1=$SIGNING
ENCRYPTION_KEY_V1=$ENC
BLIND_INDEX_KEY_V1=$BLIND
RATE_LIMIT_BACKEND=postgres
RATE_LIMIT_ENABLED=true
# A real deployment refuses an unencrypted database connection; the staging
# postgres serves TLS (deploy/hetzner/postgres/staging.conf: ssl = on).
DB_SSLMODE=require
DB_MAX_CONNECTIONS=150
# Two instances (the api and the mobile containers, each named by the compose
# file's UZCURE_INSTANCE_ID) at the same worker count: the pool budget and its
# live-instance check then count what really runs.
DB_EXPECTED_INSTANCES=2
REDIS_URL=redis://redis:6379/0
CORS_ORIGINS=https://staging.uzcure.com
APP_DOMAIN=staging.uzcure.com
APP_BASE_URL=https://staging.uzcure.com
FEATURE_FLAG_RLS_TENANT_ISOLATION=true
FEATURE_FLAG_ENFORCE_CLINIC_MEMBERSHIP=true
PLAN_V3_POLICY_BUNDLE=$POLICY
PLAN_V3_APPROVED_POLICY_HASH=$APPROVED_POLICY
SMS_ENABLED=false
SMS_ASYNC_ENABLED=true
SEED_TEST_USERS=true
SEED_TEST_USER_PASSWORD=$SEEDPW
WORKSPACE_ACCESS_ENABLED=true
# These MUST be numbers SEED_TEST_USERS actually creates, i.e. app/seeds/
# seed_test_users.py's TEST_USERS table. They were +998900000301/302, which no
# seeder anywhere creates, so the door looked up an account that did not exist
# and answered 503 "Workspace access is unavailable" for the life of the host.
# The seeded doctor is the one to use: it alone gets a doctor profile, an active
# clinic membership and a patient in its graph, and the door needs all three.
WORKSPACE_ACCESS_DOCTOR_PHONE=+998901234567
WORKSPACE_ACCESS_PATIENT_PHONE=+998901234502
# A real deployment refuses workspace access without every clinical role
# mapped (app/core/config.py); these are the seeder's own accounts.
WORKSPACE_ACCESS_CLINIC_ADMIN_PHONE=+998901234501
WORKSPACE_ACCESS_NURSE_PHONE=+998901234503
WORKSPACE_ACCESS_CAREGIVER_PHONE=+998901234504
EOF
[[ -z $PROVIDER_KEY ]] || printf 'OPENAI_API_KEY=%s\n' "$PROVIDER_KEY"
}

{ common; printf 'SCHEDULER_ENABLED=true\nDATABASE_URL=%s\nAPP_DATABASE_URL=%s\nRATE_LIMIT_DATABASE_URL=%s\n' \
    "$OWNER_DB" "$APP_DB" "$APP_DB"; } > "$E/app.env.new"
{ common; printf 'SCHEDULER_ENABLED=false\nDATABASE_URL=%s\nAPP_DATABASE_URL=%s\nRATE_LIMIT_DATABASE_URL=%s\n' \
    "$MOBILE_DB" "$MOBILE_DB" "$MOBILE_DB"; } > "$E/mobile.env.new"
chmod 0600 "$E/app.env.new" "$E/mobile.env.new"
mv "$E/app.env.new" "$E/app.env"; mv "$E/mobile.env.new" "$E/mobile.env"
echo "staging env written: $(grep -c = "$E/app.env") settings (values not shown)"
