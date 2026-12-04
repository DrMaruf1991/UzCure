#!/usr/bin/env bash
# A disposable PostgreSQL 16 for the PG-gated tests: CI's image and digest
# (.github/workflows/ci.yml test-postgres), a random localhost port, trust
# auth (no password to leak), and a database whose name contains "test", which
# tests/conftest.py:17-50 requires.
#
#   eval "$(bash scripts/pg_test_db.sh up)"   # exports TEST_DATABASE_URL
#   bash scripts/pg_test_db.sh down
#
# Needs a running Docker daemon (Docker Desktop was stopped on 2026-09-12).
# This machine has no psql; readiness is checked inside the container.
set -euo pipefail

NAME=myrehab-pg-test
IMAGE=public.ecr.aws/docker/library/postgres:16@sha256:33f923b05f64ca54ac4401c01126a6b92afe839a0aa0a52bc5aeb5cc958e5f20

case "${1:-}" in
  up)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    docker run -d --name "$NAME" \
      -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=myrehab_test \
      -p 127.0.0.1::5432 "$IMAGE" >/dev/null
    # TCP, not the socket: the image's init server listens on no TCP address,
    # so a TCP answer means the final server is up.
    for _ in $(seq 1 60); do
      docker exec "$NAME" pg_isready -h 127.0.0.1 -U postgres -d myrehab_test >/dev/null 2>&1 && break
      sleep 1
    done
    docker exec "$NAME" pg_isready -h 127.0.0.1 -U postgres -d myrehab_test >/dev/null
    PORT=$(docker port "$NAME" 5432/tcp | head -1 | awk -F: '{print $NF}')
    echo "export TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:${PORT}/myrehab_test"
    ;;
  down)
    docker rm -f "$NAME" >/dev/null
    ;;
  *)
    echo "usage: $0 up|down" >&2
    exit 2
    ;;
esac
