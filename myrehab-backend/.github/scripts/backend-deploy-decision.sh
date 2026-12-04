#!/usr/bin/env bash
#
# Decide whether the backend must be deployed.
#
# WHY THIS IS A SCRIPT AND NOT INLINE YAML
# ----------------------------------------
# The decision this makes is the difference between "production is running the
# code we think it is" and "production is silently stale behind a green
# pipeline". Inline `run:` blocks cannot be executed outside GitHub Actions, so
# that logic was untestable and its defect only surfaced in production. This file
# is a pure function of its environment and is exercised by
# tests/workflows/test_backend_deploy_decision.sh.
#
# THE DEFECT THIS REPLACES (observed 2026-07-21)
# ----------------------------------------------
# The old logic asked `git diff HEAD~1 HEAD | grep '^backend/'` — "did THIS push
# touch the backend". That is a per-push question. Combined with
# `concurrency.cancel-in-progress: true`, it produced silent stale production:
#
#   19:19  run 29861021790 starts deploying 132d1f6 (Cache-Control fix)
#   19:34  a docs-only push enters the same concurrency group and CANCELS it
#   19:34  the cancelling run asks "did MY push touch backend?" -> no -> skip
#   19:35  reports SUCCESS. The fix never reached production.
#   ...    every later frontend/docs push skips for the same correct-but-wrong
#          reason. Nothing in the system can self-correct.
#
# The fix is to ask a different question: "is production actually running this
# code?" That is a question about STATE, not about a diff between two commits,
# and it is self-healing — a cancelled, failed, or lost deploy leaves drift, and
# the drift is still there for the next run to find.
#
# FAIL-OPEN BY DESIGN
# -------------------
# Any uncertainty -> DEPLOY. Unknown running SHA, unreachable health endpoint,
# absent commit_sha, un-diffable history: all deploy. A redundant rebuild costs a
# few minutes. A wrong skip leaves production stale and says nothing.
#
# INPUTS (environment)
#   EVENT_NAME      github.event_name
#   TARGET_SHA      the commit we intend to deploy
#   HEALTH_URL      full URL of the backend /health endpoint
#   PROBE           X-Internal-Probe secret (CRON_SECRET)
#   HEALTH_FIXTURE  TEST ONLY: file whose first line is the HTTP code and whose
#                   remaining lines are the body. Bypasses curl.
#   GITHUB_OUTPUT   optional; outputs are appended here when set
#
# OUTPUTS  deploy=true|false · outcome=<slug> · running_sha=<sha|""> · reason=<text>
#
# OUTCOMES
#   drift_detected       backend differs from the running commit         -> deploy
#   unknown_running_sha  cannot determine what is running                -> deploy
#   unknown_history      running commit not in this repo's history       -> deploy
#   already_current      production already runs TARGET_SHA              -> skip
#   no_backend_changes   running != target, but no backend-relevant diff -> skip
#
# Note there is no "skipped while stale" outcome. That state cannot be reached:
# every path that cannot PROVE production is current resolves to deploy.

set -uo pipefail

# ── backend-relevant paths ───────────────────────────────────────────────────
# Anything here changes what the backend container runs, so a difference in any
# of them means production is stale. Paths that do not exist today are listed
# deliberately: `git diff -- <missing path>` is a harmless no-op, and listing
# them means the day someone adds a root-level Dockerfile or an infra directory,
# it is already covered rather than silently excluded.
BACKEND_PATHS=(
  # Application code, tests, Dockerfile, alembic migrations, alembic.ini,
  # requirements.txt / requirements-dev.txt, pyproject.toml — all live here.
  # Every tracked path is copied into the standalone backend image.
  "."
  # The pipeline itself: a change to how we build or deploy is a deploy-worthy
  # change even when no application file moved.
  ".github/workflows/azure-backend-deploy.yml"
  ".github/workflows/azure-mobile-backend-deploy.yml"
  ".github/scripts/backend-deploy-decision.sh"
  # Root-level container definitions (none today).
  "Dockerfile"
  "docker-compose.yml"
  "docker-compose.yaml"
  "compose.yml"
  "compose.yaml"
  # Infrastructure that changes the backend runtime (none today).
  "infra/"
  ".azure/"
  "*.bicep"
)

_out() { # key value
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "$1=$2" >> "$GITHUB_OUTPUT"; fi
}

emit() { # deploy outcome running_sha reason
  _out deploy "$1"; _out outcome "$2"; _out running_sha "$3"; _out reason "$4"
  echo "decision=$1 outcome=$2 running_sha=${3:-<unknown>}"
  echo "reason: $4"
  # Machine-readable single line for the harness.
  echo "RESULT $1 $2"
  exit 0
}

deploy() { emit true  "$1" "${2:-}" "$3"; }
skip()   { emit false "$1" "${2:-}" "$3"; }

TARGET_SHA="${TARGET_SHA:-}"
[ -n "$TARGET_SHA" ] || { echo "FATAL: TARGET_SHA is required" >&2; exit 2; }

# 1 ── what is production actually running?
if [ -n "${HEALTH_FIXTURE:-}" ]; then
  CODE=$(head -n 1 "$HEALTH_FIXTURE")
  BODY=$(tail -n +2 "$HEALTH_FIXTURE")
else
  if [ -z "${PROBE:-}" ]; then
    deploy unknown_running_sha "" \
      "CRON_SECRET is unset, so the running commit cannot be read — assuming drift"
  fi
  BODY=$(curl -s --max-time 20 -H "X-Internal-Probe: ${PROBE}" \
           -w '\n%{http_code}' "${HEALTH_URL:?HEALTH_URL required}" 2>/dev/null || echo $'\n000')
  CODE=$(printf '%s' "$BODY" | tail -n 1)
  BODY=$(printf '%s' "$BODY" | sed '$d')
fi

RUNNING=$(printf '%s' "$BODY" | sed -n 's/.*"commit_sha":"\([0-9a-f]*\)".*/\1/p' | head -n 1)

if [ "$CODE" != "200" ]; then
  deploy unknown_running_sha "" "/health returned HTTP ${CODE}; cannot confirm what is running"
fi
if [ -z "$RUNNING" ]; then
  # 200 without commit_sha means the probe secret does not match the app's
  # CRON_SECRET (see the L-01 note in app/main.py) — not that nothing is running.
  deploy unknown_running_sha "" \
    "/health answered 200 but disclosed no commit_sha (probe-secret drift?) — assuming drift"
fi

# 2 ── already current?
if [ "$RUNNING" = "$TARGET_SHA" ]; then
  skip already_current "$RUNNING" "production already runs $TARGET_SHA"
fi

# 3 ── can we diff from what is running?
if ! git cat-file -e "${RUNNING}^{commit}" 2>/dev/null; then
  deploy unknown_history "$RUNNING" \
    "running commit $RUNNING is not in this repository's history (force-push or rolled-back image)"
fi

# 4 ── accumulated backend-relevant drift, running -> target.
# This is the whole point: the range is running..target, NOT HEAD~1..HEAD, so a
# backend change that was cancelled several commits ago is still visible here.
CHANGED=$(git diff --name-only "$RUNNING" "$TARGET_SHA" -- "${BACKEND_PATHS[@]}" 2>/dev/null)
DIFF_RC=$?
if [ $DIFF_RC -ne 0 ]; then
  deploy unknown_history "$RUNNING" "could not diff ${RUNNING}..${TARGET_SHA} (rc=$DIFF_RC)"
fi

if [ -n "$CHANGED" ]; then
  echo "Backend-relevant files differing from the running commit:"
  printf '%s\n' "$CHANGED" | head -n 40 | sed 's/^/  /'
  COUNT=$(printf '%s\n' "$CHANGED" | grep -c .)
  deploy drift_detected "$RUNNING" \
    "$COUNT backend-relevant file(s) differ between running $RUNNING and target $TARGET_SHA"
fi

skip no_backend_changes "$RUNNING" \
  "no backend-relevant difference between running $RUNNING and target $TARGET_SHA"
