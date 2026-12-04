#!/bin/bash
set -e

SERVICE_ROLE=${SERVICE_ROLE:-full}
case "$SERVICE_ROLE" in
    mobile_api)
        exec bash ./start-mobile.sh
        ;;
    full)
        ;;
    *)
        echo "FATAL: unsupported SERVICE_ROLE: $SERVICE_ROLE" >&2
        exit 2
        ;;
esac

# --- A stop never cuts an admitted plan generation (register RC-1, RC-027) -----
# gunicorn's graceful timeout is how long a stop lets running generations drain
# (worker.drain_inflight_jobs: 240 s admission deadline + 20 s tail + 30 s for the
# rest of the shutdown). Docker SIGKILLs the container when ITS stop timeout ends,
# and the container cannot observe that value (no environment, /proc or cgroup
# entry carries it; no Docker socket is mounted), so the compose file declares it
# as MYREHAB_CONTAINER_STOP_GRACE from the same node as stop_grace_period. Refused
# here, before migrating or serving: an image rolled out under a compose file that
# predates the declaration (the ship-order hazard) or under a shorter budget.
# Production path only (gunicorn); the uvicorn branch below is for development.
# Engine drain 500 s (480 s, the longest generation clock the engine accepts, + 20 s tail)
# + 30 s shutdown steps (audit FIX #1, 2026-10-25; was 410 for the 360 s clock).
# Keep the assignment bare: the release gate parses this exact line.
GRACEFUL_TIMEOUT_S=530
if command -v gunicorn &> /dev/null; then
    # shellcheck source=deploy/hetzner/deploy/stop-budget.sh
    source ./deploy/hetzner/deploy/stop-budget.sh
    if ! STOP_GRACE_S=$(duration_s "${MYREHAB_CONTAINER_STOP_GRACE:-}"); then
        echo "FATAL: unreadable MYREHAB_CONTAINER_STOP_GRACE '${MYREHAB_CONTAINER_STOP_GRACE}': the container stop budget is unknown" >&2
        exit 1
    fi
    if (( STOP_GRACE_S < GRACEFUL_TIMEOUT_S + STOP_MARGIN_S )); then
        echo "FATAL: container stop budget ${STOP_GRACE_S}s (MYREHAB_CONTAINER_STOP_GRACE='${MYREHAB_CONTAINER_STOP_GRACE:-unset: Docker default 10s}') does not outlast gunicorn --graceful-timeout ${GRACEFUL_TIMEOUT_S}s + ${STOP_MARGIN_S}s: a stop would SIGKILL running plan generations. Deploy the compose file from deploy/hetzner first." >&2
        exit 1
    fi
fi

# --- A paid-call configuration that refuses every paid call never starts --------
# REAL_API_GATE=on reserves every paid request against the shared engineering
# spend guard; without a usable guard each plan generation was refused as
# "budget exhausted" while boot and /health stayed green (staging 2026-10-09).
# The engine owns the rule (real_api_gate.boot_refusal); it contacts no provider.
python -m app.features.plan_generation.infrastructure.real_api_gate

echo "=== Validating migration files ==="
python scripts/test_migrations.py
if [ $? -ne 0 ]; then
    echo "FATAL: Migration chain validation failed"
    exit 1
fi

echo "=== Coordinating database bootstrap ==="
# Pre-dedupe, Alembic, create_all/RLS, registry and seeding share one lock.
# Failure exits before any request worker or scheduler can start.
python -m app.scripts.bootstrap

# --- Size the connection budget from the SERVER, not from a guess (RC-43) ------
# app/db/database.py derives pool_size/max_overflow from DB_MAX_CONNECTIONS. That
# is a hand-set number, and on 2026-08-31 production had it at 859 while the
# server actually allowed 50: the app was sized for 4 x 20 + 8 = 88 connections
# against a ceiling of 50. It had already been measured -- a 10-clinician load
# test returned 26 HTTP 500s out of 240 (10.8%), steady state -- and survived
# only because pools fill lazily under light load.
#
# Asking the server removes the whole class: the budget cannot overstate a
# ceiling it just read, and it self-corrects after a tier change instead of
# waiting for someone to remember to update an app setting. Migrations above
# already proved the database is reachable, so this adds no new boot dependency.
#
# NEVER FATAL. A budget that cannot be refined is not a reason to refuse to
# serve -- the configured value still applies, exactly as before. See the note
# at main.py:366 about a non-essential preflight taking authentication down.
echo "=== Sizing DB connection budget from the server ==="
# The server's max_connections AND the reserved slots the runtime role can
# never use (app/db/server_budget.py). Prints nothing on failure. Only its two
# export lines are evaluated, whatever else an import writes to stdout.
eval "$(python -m app.db.server_budget | grep -E '^export DB_(MAX_CONNECTIONS|SERVER_RESERVED_CONNECTIONS)=[0-9]+$' || true)"

# Background SMS delivery worker (single instance, supervised).
# The API container supervises its own SMS worker; Redis is not required. Async SMS (SMS_ASYNC_ENABLED) writes 'queued' rows that nothing would
# ever deliver without this loop. The worker polls the DB directly (Redis is
# optional) and claims each job atomically (process_sms_job), so it stays correct
# even if the app is scaled to more than one instance. We supervise it: it already
# self-heals per iteration, and we relaunch the process if it ever exits.
if [ "${SMS_ENABLED:-false}" = "true" ] && [ "${SMS_ASYNC_ENABLED:-true}" = "true" ]; then
    echo "=== Launching background SMS worker ==="
    (
        while true; do
            python -m app.workers.sms_worker
            # Log EVERY exit, not just failures: `|| echo` stays silent on a clean
            # exit(0), so a worker that quit and respawned left no trace at all.
            # The in-process watchdog exits 1 on a stall and relies on this loop.
            echo "[start.sh] sms_worker exited (status $?); restarting in 5s"
            sleep 5
        done
    ) &
else
    echo "=== SMS worker NOT started (SMS_ENABLED=${SMS_ENABLED:-unset}, SMS_ASYNC_ENABLED=${SMS_ASYNC_ENABLED:-unset}) ==="
fi

echo "=== Starting server ==="
# Production: multiple workers for fault tolerance + parallelism
# Advisory locks handle cross-worker deduplication
WORKERS=${WEB_CONCURRENCY:-2}

# Use gunicorn if available (production), uvicorn if not (dev)
if command -v gunicorn &> /dev/null; then
    # A4-FIX: timeout must exceed generation (300s) + lock wait (420s)
    # --graceful-timeout 530: a stop lets in-flight plan generations FINISH
    # (worker.drain_inflight_jobs: up to the 480 s execution guardrail + 20 s tail; the
    # 240 s owner SLO is measured, not the kill clock - owner 2026-10-13) plus
    # 30 s for the rest of the shutdown sequence (register RC-1). 30 s cut
    # 17-80 s provider calls and lost their answers.
    # forwarded-allow-ips="*": backend is only reachable via nginx (no host port),
    # so trust X-Forwarded-For and key rate limits / audit on the real client IP.
    exec gunicorn app.main:app \
        --worker-class app.asgi_worker.UzCureUvicornWorker \
        --workers "$WORKERS" \
        --bind "0.0.0.0:${PORT:-8000}" \
        --timeout 600 \
        --graceful-timeout "$GRACEFUL_TIMEOUT_S" \
        --forwarded-allow-ips "*" \
        --access-logfile -
else
    exec uvicorn app.main:app \
        --host 0.0.0.0 \
        --port "${PORT:-8000}" \
        --workers "$WORKERS" \
        --forwarded-allow-ips "*" \
        --no-server-header \
        --timeout-keep-alive 30
fi
