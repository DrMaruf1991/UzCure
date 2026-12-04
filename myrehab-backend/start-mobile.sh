#!/bin/bash
set -euo pipefail

is_truthy() {
    case "$1" in
        1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss]|[Oo][Nn]) return 0 ;;
        *) return 1 ;;
    esac
}

# Worker OWNERSHIP stays with the full service. This role runs neither the
# scheduler nor the SMS provider: start.sh launches the supervised sms_worker,
# and SMS_ENABLED is what makes sms_service actually call TextUp, so a truthy
# value here would mean two containers sending the same message.
#
# SMS_ASYNC_ENABLED is NOT ownership and is deliberately absent from this list.
# It only decides whether an OTP is written to the `sms_jobs` outbox instead of
# being handed straight to the provider. Both services share one database
# (myrehab-pg/myrehab; mobile connects as myrehab_mobile_app, which already
# holds DML on public), so a row enqueued here is drained by the full service's
# worker within a poll interval.
#
# It used to be forbidden, and that is why mobile OTP delivered nothing for as
# long as the service has existed: the false value routed /auth/register down
# the SYNCHRONOUS branch, where SMS_ENABLED=false makes the send a no-op that
# reports success. Every caller got HTTP 200 and no SMS. Enqueueing is the only
# path by which this role can deliver an OTP at all.
for flag in SCHEDULER_ENABLED SMS_ENABLED; do
    if is_truthy "${!flag:-false}"; then
        echo "FATAL: ${flag} must be false for SERVICE_ROLE=mobile_api" >&2
        exit 2
    fi
done

# Warn, do not refuse. Refusing here would make this commit undeployable: the
# image and the app setting cannot change in the same instant, so a strict
# requirement deadlocks in both directions -- the old image FATALs on
# SMS_ASYNC_ENABLED=true, and a strict new image would FATAL on the false that
# is still set when it first boots. Warning keeps the two steps independent:
# ship the image, then flip the setting.
#
# ponytail: a log line is weaker than a boot guard -- it does not stop the
# service from serving an OTP endpoint that drops every code. Once every slot
# reads true, promote this to `exit 2` and tighten the deploy gate in
# .github/workflows/deploy-hetzner.yml to match.
if ! is_truthy "${SMS_ASYNC_ENABLED:-false}"; then
    echo "WARNING: SMS_ASYNC_ENABLED is false for SERVICE_ROLE=mobile_api." >&2
    echo "         OTP requests will return HTTP 200 and deliver NOTHING: the" >&2
    echo "         synchronous sender is a no-op while SMS_ENABLED=false." >&2
    echo "         Set SMS_ASYNC_ENABLED=true to enqueue onto the shared outbox." >&2
fi

echo "=== Validating migration files ==="
python scripts/test_migrations.py

echo "=== Verifying database schema head ==="
python -m app.db.schema_head

echo "=== Sizing DB connection budget from the server ==="
# The same inputs the full service reads (app/db/server_budget.py). Readiness's
# own server-capacity check is P0-T1's; this sizes the pools it checks.
eval "$(python -m app.db.server_budget | grep -E '^export DB_(MAX_CONNECTIONS|SERVER_RESERVED_CONNECTIONS)=[0-9]+$' || true)"

WORKERS=${WEB_CONCURRENCY:-1}
if command -v gunicorn &> /dev/null; then
    exec gunicorn app.mobile_main:app \
        --worker-class app.asgi_worker.UzCureUvicornWorker \
        --workers "$WORKERS" \
        --bind "0.0.0.0:${PORT:-8000}" \
        --timeout 600 \
        --graceful-timeout 30 \
        --forwarded-allow-ips "*" \
        --access-logfile -
else
    exec uvicorn app.mobile_main:app \
        --host 0.0.0.0 \
        --port "${PORT:-8000}" \
        --workers "$WORKERS" \
        --forwarded-allow-ips "*" \
        --no-server-header \
        --timeout-keep-alive 30
fi
