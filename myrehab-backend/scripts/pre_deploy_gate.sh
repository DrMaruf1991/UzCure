#!/usr/bin/env bash
#
# The gate a human runs before `myrehab-deploy`, because CI no longer runs.
#
# GitHub Actions has been startup_failure since 2026-08-23 and the billing is
# not being paid, so nothing runs the test suite automatically. That is not a
# small gap: fourteen passing release-gate tests sat in no testpath and had
# never run once, and the deploy-contract tests broke the moment the Azure
# workflows were deleted without anyone being told. This script is the
# replacement, and it is deliberately one command with one verdict.
#
#   ./scripts/pre_deploy_gate.sh
#
# It verifies, in this order, stopping at the first failure:
#
#   1. The tree is clean and HEAD is pushed. An unpushed working tree was once
#      built and deployed carrying a real-looking SHA that named no commit
#      anyone could check out; tests/scripts/test_release_paths.py exists
#      because of it. A deploy you cannot later reproduce is not a deploy.
#   1b. The release image builds from that commit (git archive, Dockerfile) and
#      names it; the venv the suite runs in has exactly the image's installed
#      set plus requirements-dev.txt, or nothing runs. The verdict records the
#      commit, tree and image id (receipt in $TMPDIR/myrehab-gate-<sha12>.json).
#   2. The full suite passes on PostgreSQL — the engine production runs — not
#      on SQLite. SQLite does not enforce foreign keys, and running there hid
#      83 broken fixtures for months.
#   3. The release gates pass: real concurrency (three doctors, two clinics,
#      four languages at one instant) and failure injection (provider timeout,
#      429, 5xx, SIGTERM mid-layer, a 20 s database pause, a frozen worker).
#   4. scripts/pre_deploy_check.py passes: schema, imports, signatures.
#   5. The release image itself has no known advisories (OSV).
#
# It deploys NOTHING. It prints the SHA that passed, which is the SHA you then
# deploy, and exits non-zero if anything failed.
#
# Requires Docker (for the throwaway PostgreSQL) and the project venv.

set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON=".venv/bin/python"
CONTAINER="myrehab-predeploy-pg"
PG_PORT="${PRE_DEPLOY_PG_PORT:-55433}"
FAILED=0

say() { printf '\n\033[1m── %s\033[0m\n' "$1"; }
bad() { printf '\033[31m  ✗ %s\033[0m\n' "$1"; FAILED=1; }
good() { printf '\033[32m  ✓ %s\033[0m\n' "$1"; }

cleanup() { docker rm -f "$CONTAINER" >/dev/null 2>&1 || true; }
trap cleanup EXIT

printf '============================================================\n'
printf '  MyRehab pre-deploy gate (CI replacement)\n'
printf '============================================================\n'

# ---------------------------------------------------------------- 1. the tree
say "Release identity"
SHA="$(git rev-parse HEAD)"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  bad "working tree has uncommitted changes — the deployed image would name a commit that does not contain them"
  git status --short --untracked-files=no | sed 's/^/      /'
else
  good "working tree clean"
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if git rev-parse --verify --quiet "origin/${BRANCH}" >/dev/null; then
  if [ -n "$(git rev-list "origin/${BRANCH}..HEAD" 2>/dev/null)" ]; then
    bad "HEAD is ahead of origin/${BRANCH} — push first, or the deployed SHA is unreachable to everyone else"
  else
    good "HEAD (${SHA:0:12}) is pushed to origin/${BRANCH}"
  fi
else
  bad "no origin/${BRANCH} — this branch exists only on this machine"
fi

[ "$FAILED" -eq 0 ] || { printf '\n\033[31mGATE FAILED at release identity. Nothing was run.\033[0m\n'; exit 1; }

# ------------------------------------------- 1b. the image this commit becomes
# The suite and the audit used to run in whatever .venv the operator had, and
# nothing tied it to the commit. Measured 3 Oct 2026: the environment the
# release gates ran in differed from a fresh install of main's requirements.txt
# in 11 runtime packages (starlette 1.6.0 vs 1.7.0, oauthlib 3.3.1 vs 4.0.0).
# So the gate builds the release image from the COMMIT (git archive, not the
# working tree), audits that image in step 5, and refuses to run the suite in
# an environment whose installed set differs from the image's plus
# requirements-dev.txt.
say "Release image built from ${SHA:0:12}"
TREE="$(git rev-parse "HEAD^{tree}")"
IMAGE="myrehab-gate:${SHA:0:12}"
TEST_IMAGE="myrehab-gate-test:${SHA:0:12}"
RECEIPT="${PRE_DEPLOY_RECEIPT_DIR:-${TMPDIR:-/tmp}}/myrehab-gate-${SHA:0:12}"
CONTEXT="$(mktemp -d)"
git archive --format=tar HEAD | tar -x -C "$CONTEXT"
if docker build -q --build-arg GIT_COMMIT_SHA="$SHA" -t "$IMAGE" "$CONTEXT" >/dev/null \
   && printf 'FROM %s\nUSER root\nCOPY requirements-dev.txt /tmp/requirements-dev.txt\nRUN pip install --no-cache-dir -r /tmp/requirements-dev.txt\n' "$IMAGE" \
      | docker build -q -t "$TEST_IMAGE" -f - "$CONTEXT" >/dev/null; then
  IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$IMAGE")"
  TEST_IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$TEST_IMAGE")"
  LABEL="$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE")"
  if [ "$LABEL" = "$SHA" ]; then
    good "image ${IMAGE_ID} from commit ${SHA} (tree ${TREE})"
  else
    bad "image label names ${LABEL:-nothing}, not ${SHA}"
  fi
else
  bad "the release image did not build from ${SHA:0:12}"
fi
rm -rf "$CONTEXT"
[ "$FAILED" -eq 0 ] || { printf '\n\033[31mGATE FAILED at the release image. Nothing was run.\033[0m\n'; exit 1; }

say "The gate environment is the image's"
if "$PYTHON" scripts/gate_environment.py --image "$TEST_IMAGE" --receipt "${RECEIPT}-environment.json"; then
  good "$PYTHON has exactly the installed set of ${TEST_IMAGE}"
else
  bad "$PYTHON is not the candidate's environment; align it with ${TEST_IMAGE} (receipt ${RECEIPT}-environment.json)"
  printf '\n\033[31mGATE FAILED at the gate environment. Nothing was run.\033[0m\n'
  exit 1
fi

# ------------------------------------------------------- 2. throwaway Postgres
# pgvector/pgvector:pg16 IS postgres:16 plus the vector extension. Plain
# postgres:16 cannot CREATE EXTENSION vector, so the embedding tests skipped
# and the gate was proving the build on a LESS capable database than the one
# production runs -- where the extension has to exist, or the migration that
# creates it could not have applied.
say "Throwaway PostgreSQL 16 (with pgvector)"
cleanup
PGPASS="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(24))')"
docker run -d --name "$CONTAINER" \
  -e POSTGRES_PASSWORD="$PGPASS" -e POSTGRES_DB=myrehab_test \
  -p "${PG_PORT}:5432" pgvector/pgvector:pg16 >/dev/null
for _ in $(seq 1 60); do
  docker exec "$CONTAINER" pg_isready -U postgres >/dev/null 2>&1 && break
  sleep 1
done
docker exec "$CONTAINER" pg_isready -U postgres >/dev/null 2>&1 \
  || { bad "PostgreSQL did not come up"; exit 1; }
good "ready on port ${PG_PORT}"

export TEST_DATABASE_URL="postgresql://postgres:${PGPASS}@127.0.0.1:${PG_PORT}/myrehab_test"
# A SECOND database, for the two files that need a disposable one. Both
# test a Postgres ARRAY column that SQLite cannot express, and their
# fixtures DROP and recreate exercise_library -- which is why they take a
# separate URL and why it must not be the suite's database. Unset, they
# skipped silently: six tests that never ran anywhere, including in CI.
docker exec "$CONTAINER" psql -U postgres -q -c 'CREATE DATABASE myrehab_repo_test' >/dev/null 2>&1 \
  && export REPO_TEST_DATABASE_URL="postgresql://postgres:${PGPASS}@127.0.0.1:${PG_PORT}/myrehab_repo_test" \
  || bad "could not create myrehab_repo_test; 6 registry tests would skip silently"
export RUN_RELEASE_GATES=1
export UZCURE_GATE_PG_CONTAINER="$CONTAINER"
# The purge tests assert on the seeded accounts, so they need a password to
# seed with. Throwaway, for this container only, and never printed.
export SEED_TEST_USERS=true
export SEED_TEST_USER_PASSWORD="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(18))')"

# --------------------------------------------------- 3. the suite + the gates
say "Full test suite on PostgreSQL (includes the release gates)"
if "$PYTHON" -m pytest -q; then
  good "suite green on the engine production runs"
else
  bad "suite failed — see the run above"
fi

# ------------------------------------------------------ 4. environment checks
say "Schema, imports and signatures"
# pre_deploy_check.py runs as a PLAIN PROCESS, not under pytest,
# so nothing sets up an application environment for it: tests/conftest.py does
# that only for the suite. It imports app modules, and app.core.config refuses
# to load without the full set below, so without these the step failed on every
# machine with no .env -- a gate that can never pass, which is worse than none.
#
# SET HERE, AFTER THE SUITE, NOT BEFORE IT. Exporting DB_SSLMODE=require
# ahead of step 3 makes app.db.database demand SSL from the throwaway
# container, which has none, and every test errors on connect. It is
# harmless here because pre_deploy_check.py builds its engine straight
# from DATABASE_URL and never reads DB_SSLMODE -- which is why checking
# step 4 alone did not catch it.
#
# All throwaway, generated per run, never printed, never written to a file.
# DATABASE_URL points at the same container the suite just built its schema in,
# so the table and column parity checks actually RUN instead of warning and
# skipping themselves (which is how they would silently pass).
export DATABASE_URL="$TEST_DATABASE_URL"
export ENVIRONMENT=test
export LLM_FIXTURE_MODE=true
export DB_SSLMODE=require
export SECRET_KEY="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(32))')"
export CRON_SECRET="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(24))')"
export MYREHAB_SIGNING_KEY_V1="$("$PYTHON" -c 'import secrets;print(secrets.token_urlsafe(32))')"
export ENCRYPTION_KEY_V1="$("$PYTHON" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')"
export BLIND_INDEX_KEY_V1="$("$PYTHON" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')"
if "$PYTHON" scripts/pre_deploy_check.py; then
  good "pre-deploy health check passed"
else
  bad "pre-deploy health check failed"
fi

# ------------------------------------------------------- 5. dependency audit
# CI ran pip-audit on every push. CI is unpaid and gone, and nothing here
# replaced it, so dependency scanning stopped happening entirely — which is
# how h2==4.1.0 sat in the image carrying four advisories.
#
# Audited INSIDE the release image: the installed set that ships, not the
# gate's interpreter, which also carries the test tools.
say "Dependency advisories (OSV) in ${IMAGE}"
if docker run --rm --entrypoint python "$IMAGE" scripts/audit_dependencies.py; then
  good "no known advisories in ${IMAGE_ID}"
else
  bad "dependency audit found advisories in ${IMAGE_ID} — see the list above"
fi

# ------------------------------------------------------------------- verdict
printf '\n============================================================\n'
printf '{"commit": "%s", "tree": "%s", "image": "%s", "image_id": "%s", "test_image_id": "%s", "passed": %s}\n' \
  "$SHA" "$TREE" "$IMAGE" "$IMAGE_ID" "$TEST_IMAGE_ID" "$([ "$FAILED" -eq 0 ] && echo true || echo false)" \
  | tee "${RECEIPT}.json"
if [ "$FAILED" -eq 0 ]; then
  printf '\033[32m  GATE PASSED — %s is safe to deploy\033[0m\n' "${SHA:0:12}"
  printf '  Next:  ssh root@157.180.63.174   then   myrehab-deploy\n'
  printf '============================================================\n'
  exit 0
fi
printf '\033[31m  GATE FAILED — do not deploy %s\033[0m\n' "${SHA:0:12}"
printf '============================================================\n'
exit 1
