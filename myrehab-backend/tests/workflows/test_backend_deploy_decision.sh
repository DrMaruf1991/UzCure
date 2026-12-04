#!/usr/bin/env bash
#
# Regression harness for .github/scripts/backend-deploy-decision.sh
#
# Builds a real throwaway git repository and drives the decision script against
# it, so the git-range logic is genuinely exercised rather than mocked.
#
# The centrepiece is `regression_old_logic_vs_new`, which implements the OLD
# per-push detection alongside the new one and asserts that the old logic SKIPS
# (stale production, false green) exactly where the new one DEPLOYS. That is the
# 2026-07-21 incident reproduced as an executable test.
#
# Usage:  bash tests/workflows/test_backend_deploy_decision.sh
# Exit 0 = all scenarios pass.

set -uo pipefail

SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/.github/scripts/backend-deploy-decision.sh"
[ -f "$SCRIPT" ] || { echo "FATAL: cannot find $SCRIPT"; exit 2; }

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); printf '  \033[31mFAIL\033[0m %s\n     %s\n' "$1" "$2"; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
REPO="$WORK/repo"

# ── build a repository with a realistic commit shape ────────────────────────
build_repo() {
  mkdir -p "$REPO" && cd "$REPO" || exit 2
  git init -q . && git config user.email t@t && git config user.name t
  git config commit.gpgsign false

  mkdir -p app docs
  echo "v1" > app/main.py
  echo "# docs" > docs/readme.md
  git add -A && git commit -qm "c1 initial"
  C1=$(git rev-parse HEAD)

  echo "v2 — the Cache-Control fix" > app/main.py
  git add -A && git commit -qm "c2 backend change"
  C2=$(git rev-parse HEAD)

  echo "# docs c3" > docs/c3.md
  git add -A && git commit -qm "c3 frontend only"
  C3=$(git rev-parse HEAD)

  echo "# docs updated" > docs/readme.md
  git add -A && git commit -qm "c4 docs only"
  C4=$(git rev-parse HEAD)

  echo "v3" > app/main.py
  git add -A && git commit -qm "c5 second backend change"
  C5=$(git rev-parse HEAD)

  mkdir -p alembic/versions
  echo "revision = 'abc'" > alembic/versions/0001_x.py
  git add -A && git commit -qm "c6 migration only"
  C6=$(git rev-parse HEAD)

  mkdir -p .github/workflows
  echo "name: mobile deploy" > .github/workflows/azure-mobile-backend-deploy.yml
  git add -A && git commit -qm "c7 mobile workflow"
  C7=$(git rev-parse HEAD)
}

# health fixture: line 1 = HTTP code, rest = body
fixture() { # code sha -> path
  local f="$WORK/health.$$.json"
  printf '%s\n' "$1" > "$f"
  if [ -n "${2:-}" ]; then
    printf '{"status":"ok","commit_sha":"%s"}\n' "$2" >> "$f"
  else
    printf '{"status":"ok"}\n' >> "$f"
  fi
  printf '%s' "$f"
}

# run the decision script; echoes "<deploy> <outcome>"
decide() { # running_sha target_sha [event] [http_code]
  local fx; fx=$(fixture "${4:-200}" "$1")
  ( cd "$REPO" && \
    EVENT_NAME="${3:-workflow_run}" TARGET_SHA="$2" HEALTH_FIXTURE="$fx" \
    HEALTH_URL="https://myrehab-mobile-api.azurewebsites.net/health" \
    GITHUB_OUTPUT="" bash "$SCRIPT" 2>/dev/null ) | sed -n 's/^RESULT //p'
}

expect() { # label expected_result actual_result
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected '$2', got '$3'"; fi
}

# ── the OLD logic, reimplemented verbatim for the regression proof ──────────
# git diff --name-only HEAD~1 HEAD | grep -qE '^backend/'
old_logic_decide() { # target_sha -> "true <reason>" | "false <reason>"
  ( cd "$REPO" || exit
    local base; base=$(git rev-parse "${1}~1" 2>/dev/null || echo "")
    if [ -z "$base" ] || git diff --name-only "$base" "$1" \
         | grep -qE '^app/|^\.github/workflows/azure-backend-deploy\.yml$'; then
      echo "true"
    else
      echo "false"
    fi )
}

echo "Building test repository..."
build_repo
echo "Commits: C1=${C1:0:7} C2=${C2:0:7}(backend) C3=${C3:0:7}(fe) C4=${C4:0:7}(docs) C5=${C5:0:7}(backend) C6=${C6:0:7}(migration)"
echo

echo "── core scenarios ─────────────────────────────────────────────────────"

# 1. backend-changing commit deploys
expect "backend-changing commit deploys" \
  "true drift_detected" "$(decide "$C1" "$C2")"

# 2. Every standalone-root change is copied into the image and therefore
# deploys conservatively, even when only a documentation file changed.
expect "docs-only root change deploys" \
  "true drift_detected" "$(decide "$C2" "$C3")"

# 3. THE INCIDENT: backend deploy cancelled by a frontend-only commit.
#    Production still runs C1; target is C3, whose own diff touches no backend.
expect "cancelled backend deploy is recovered (fe commit)" \
  "true drift_detected" "$(decide "$C1" "$C3")"

# 4. replacement run detects stale production and deploys accumulated change
expect "replacement run deploys accumulated backend change" \
  "true drift_detected" "$(decide "$C1" "$C4")"

# 5. multiple rapid backend commits converge on the newest SHA
expect "multiple backend commits converge on newest" \
  "true drift_detected" "$(decide "$C1" "$C5")"

# 6. failed deployment is retried by a later run (running never advanced)
expect "failed deploy retried by later run" \
  "true drift_detected" "$(decide "$C2" "$C5")"

# 7. production already current -> skip
expect "already-current production skips" \
  "false already_current" "$(decide "$C5" "$C5")"

# 8. A later docs-only root commit is also deploy-relevant under COPY . .
expect "later docs-only root change deploys" \
  "true drift_detected" "$(decide "$C3" "$C4")"

echo
echo "── comprehensive backend paths ────────────────────────────────────────"

# Migrations must count as backend-relevant even with no app-code change.
expect "migration-only change deploys" \
  "true drift_detected" "$(decide "$C5" "$C6")"

expect "mobile workflow change deploys" \
  "true drift_detected" "$(decide "$C6" "$C7")"

if grep -Fq '".github/workflows/azure-mobile-backend-deploy.yml"' "$SCRIPT"; then
  ok "mobile workflow remains explicitly deployment-relevant"
else
  bad "mobile workflow path" "missing explicit BACKEND_PATHS entry"
fi

echo
echo "── fail-open behaviour ────────────────────────────────────────────────"

expect "health 503 -> deploy (cannot confirm)" \
  "true unknown_running_sha" "$(decide "$C1" "$C5" workflow_run 503)"

expect "health 200 without commit_sha -> deploy" \
  "true unknown_running_sha" "$(decide "" "$C5" workflow_run 200)"

expect "running commit absent from history -> deploy" \
  "true unknown_history" "$(decide "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef" "$C5")"

echo
echo "── REGRESSION PROOF: old logic vs new ─────────────────────────────────"
echo "Scenario: production runs C1. A backend deploy for C2 was cancelled."
echo "The next run targets C3 (frontend-only)."
echo

OLD=$(old_logic_decide "$C3")
NEW=$(decide "$C1" "$C3"); NEW_DEPLOY=${NEW%% *}

echo "  old logic (HEAD~1..HEAD)      -> deploy=$OLD"
echo "  new logic (running..target)   -> deploy=$NEW_DEPLOY"
echo

if [ "$OLD" = "false" ]; then
  ok "old logic SKIPS — reproduces stale production behind a green pipeline"
else
  bad "old logic reproduction" "expected the old logic to skip, got '$OLD'"
fi
if [ "$NEW_DEPLOY" = "true" ]; then
  ok "new logic DEPLOYS — the cancelled backend change is recovered"
else
  bad "new logic correction" "expected deploy, got '$NEW_DEPLOY'"
fi
if [ "$OLD" = "false" ] && [ "$NEW_DEPLOY" = "true" ]; then
  ok "regression is real and the correction fixes it"
fi

# The old logic is not merely different — it is wrong in the same way for every
# subsequent commit, which is why production could stay stale indefinitely.
OLD4=$(old_logic_decide "$C4")
if [ "$OLD4" = "false" ]; then
  ok "old logic keeps skipping on the NEXT commit too (indefinite staleness)"
else
  bad "indefinite staleness" "expected old logic to skip C4, got '$OLD4'"
fi

echo
echo "───────────────────────────────────────────────────────────────────────"
echo "passed: $PASS   failed: $FAIL"
[ "$FAIL" -eq 0 ] || exit 1
