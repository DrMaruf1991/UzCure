# shellcheck shell=bash
# THE ONE IMPLEMENTATION of "a deploy never cuts an admitted plan generation"
# (register RC-1, RC-027). Sourced - never executed - by every tracked path that
# starts, recreates or stops a container serving plan generation:
#   deploy/hetzner/deploy/myrehab-deploy        (rsynced to $INFRA/deploy/)
#   host-integration/staging-release/*.sh       (engine repo; sources $INFRA/deploy/stop-budget.sh)
#   deploy/hetzner/migrate/copy-db.sh          (stops the api before the database copy)
#   deploy.sh + production.yml                  (legacy single-host stack)
# tests/scripts/test_every_deploy_path_uses_the_stop_budget.py refuses a tracked script
# that starts, recreates or stops such a container other than through service_up /
# service_stop below.
#
# Three measured facts make it necessary:
#  1. Docker SIGKILLs a container when its stop timeout ends; gunicorn's
#     --graceful-timeout (start.sh) is how long the drain may run. Live 2026-10-08:
#     prod 40 s / 30 s, staging 40 s / 300 s.
#  2. The compose file (under $INFRA, rsynced on its own) and start.sh (inside the
#     image) deploy separately.
#  3. `docker compose up` stops the container it REPLACES with that old container's
#     own StopTimeout, not the new configuration's (gate host, compose v5.5.1:
#     old 3 s -> new 20 s took 3.2 s; old 20 s -> new 3 s took 20.3 s; with
#     --timeout 20, 20.5 s). So the first rollout after a grace fix would still cut
#     running generations unless the recreate passes the budget explicitly.
#
# The caller defines `compose_stack` (docker compose bound to the target stack),
# `say` and `die`. Every refusal here also RETURNS non-zero: the guard never relies on
# the caller's die exiting (a die that only logs once let a refused recreate through).

STOP_MARGIN_S=10

duration_s() {  # duration_s <compose duration> -> whole seconds (Docker's 10 s when unset)
  local d=$1 h=0 m=0 s=0
  if [[ -z $d || $d == null ]]; then echo 10; return 0; fi
  [[ $d =~ ^([0-9]+h)?([0-9]+m)?([0-9]+(\.[0-9]+)?s)?$ || $d =~ ^[0-9]+$ ]] || return 1
  if [[ $d =~ ^[0-9]+$ ]]; then echo $(( 10#$d )); return 0; fi
  if [[ $d =~ ([0-9]+)h ]]; then h=${BASH_REMATCH[1]}; fi
  if [[ $d =~ ([0-9]+)m([0-9]|$) ]]; then m=${BASH_REMATCH[1]}; fi
  if [[ $d =~ ([0-9]+)(\.[0-9]+)?s$ ]]; then s=${BASH_REMATCH[1]}; fi
  echo $(( 10#$h * 3600 + 10#$m * 60 + 10#$s ))
}

graceful_timeout_of() {  # graceful_timeout_of <start.sh text on stdin> -> seconds, or nothing
  # Current start.sh declares GRACEFUL_TIMEOUT_S; older images pass the literal flag.
  local text; text=$(cat)
  if [[ $text =~ GRACEFUL_TIMEOUT_S=([0-9]+) ]]; then echo "${BASH_REMATCH[1]}"; return 0; fi
  if [[ $text =~ --graceful-timeout\ ([0-9]+) ]]; then echo "${BASH_REMATCH[1]}"; fi
}

stop_budget_seconds() {  # stop_budget_seconds <service>: its effective stop_grace_period
  local raw
  raw=$(compose_stack config --format json | jq -r --arg s "$1" '.services[$s].stop_grace_period') \
    || { die "cannot read the effective $1 stop_grace_period; existing containers unchanged"; return 1; }
  duration_s "$raw" || { die "unreadable $1 stop_grace_period '$raw'; existing containers unchanged"; return 1; }
}

check_stop_budget() {  # check_stop_budget <service> <graceful seconds> <what>: refuse before any change
  local service=$1 graceful=$2 what=$3 grace
  [[ $graceful =~ ^[0-9]+$ ]] \
    || { die "$what names no gunicorn --graceful-timeout; existing containers unchanged"; return 1; }
  grace=$(stop_budget_seconds "$service") || return 1
  if (( grace < graceful + STOP_MARGIN_S )); then
    die "$service stop_grace_period ${grace}s does not outlast $what graceful-timeout ${graceful}s + ${STOP_MARGIN_S}s: a deploy would SIGKILL running plan generations. Sync the compose file from deploy/hetzner first; existing containers unchanged"
    return 1
  fi
  say "stop budget ok: $service stop_grace_period ${grace}s, $what graceful-timeout ${graceful}s"
}

image_graceful_timeout() {  # image_graceful_timeout <image>: read from the image's own start.sh
  docker run --rm --network none --entrypoint cat "$1" start.sh | graceful_timeout_of || true
}

check_image_stop_budget() {  # check_image_stop_budget <service> <image>
  check_stop_budget "$1" "$(image_graceful_timeout "$2")" "$2"
}

service_up() {  # service_up <service> <image>: guard, then recreate draining the OLD container in full
  local budget
  check_image_stop_budget "$1" "$2" || return 1  # refused: nothing was changed
  budget=$(stop_budget_seconds "$1") || return 1
  compose_stack up -d --no-deps --timeout "$budget" "$1"
}

service_stop() {  # service_stop <budget service> [services...]: stop them, draining with its full budget
  local budget
  budget=$(stop_budget_seconds "$1") || return 1  # refused: nothing was stopped
  compose_stack stop --timeout "$budget" "${@:2}"
}

stack_redeploy() {  # stack_redeploy <budget service>: whole stack down (drained in full), rebuilt, up
  local budget
  budget=$(stop_budget_seconds "$1") || return 1  # refused: nothing was stopped
  compose_stack down --timeout "$budget" || return 1
  compose_stack up -d --build
}
