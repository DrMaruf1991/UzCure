#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 <playwright-browser> [...]" >&2
  exit 2
fi

# State the condition this step exists to guarantee, assert it, and only do work
# if the assertion fails.
#
# The condition is: a Google Chrome the Playwright projects can drive via
# `channel: "chrome"`. The runner image already satisfies it. CI run 32219758705
# shows what the old unconditional `playwright install --with-deps chrome` did
# with that fact:
#
#   fonts-liberation is already the newest version ...
#   libfontconfig1 is already the newest version ...
#   + curl -L -O google-chrome-stable_current_amd64.deb
#   Get:1 ... google-chrome-stable amd64 151.0.7922.169-1 [140 MB]
#   Unpacking google-chrome-stable (151.0.7922.169-1) over (151.0.7922.108-1)
#
# Every OS dependency was already current, and the 140 MB download existed only
# to bump Chrome from .108 to .169 -- a patch version the browser gates do not
# care about. That pointless apt transaction is the whole source of this step's
# instability: it is what held /var/lib/apt/lists/lock, what orphaned an apt-get
# under `sudo` when a bound expired, and what cost ~6 minutes of a 65 minute job.
# Runs 32217936633, 32218416832 and 32225274442 all failed inside it.
#
# So: assert first. Install only when the runner genuinely lacks Chrome.

# Assert a real version string, not merely a command that exits zero. A binary
# that runs but reports nothing usable does not satisfy the precondition.
chrome_version() {
  local candidate reported
  for candidate in google-chrome google-chrome-stable chromium-browser; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    reported="$("$candidate" --version 2>/dev/null || true)"
    if printf '%s' "$reported" | grep -Eq '[0-9]+\.[0-9]+\.[0-9]+'; then
      printf '%s' "$reported"
      return 0
    fi
  done
  return 1
}

wants_chrome=0
for requested in "$@"; do
  [ "$requested" = "chrome" ] && wants_chrome=1
done

if [ "$wants_chrome" = "1" ] && [ "$#" -eq 1 ]; then
  if detected="$(chrome_version)"; then
    echo "Precondition already satisfied: ${detected}"
    echo "Skipping playwright install; the browser gates drive this Chrome via channel: \"chrome\"."
    exit 0
  fi
  echo "No system Chrome found; installing." >&2
fi

# Fallback: the runner does not satisfy the precondition, or a browser other than
# `chrome` was requested (those are Playwright-managed downloads, not apt).
# One bounded attempt. Across four CI runs no retry ever succeeded: each raced a
# lock held by an apt-get started under `sudo`, which sits in its own process
# group and so survives a kill aimed at ours.
ATTEMPT_TIMEOUT_SECONDS="${PLAYWRIGHT_INSTALL_TIMEOUT_SECONDS:-1200}"

setsid npx playwright install --with-deps "$@" &
install_pid=$!
install_pgid="$(ps -o pgid= -p "$install_pid" 2>/dev/null | tr -d ' ')"
[ -n "$install_pgid" ] || install_pgid="$install_pid"

waited=0
while kill -0 "$install_pid" 2>/dev/null; do
  if [ "$waited" -ge "$ATTEMPT_TIMEOUT_SECONDS" ]; then
    echo "Playwright install exceeded ${ATTEMPT_TIMEOUT_SECONDS}s; terminating" >&2
    kill -TERM "-$install_pgid" 2>/dev/null || true
    sleep 10
    kill -KILL "-$install_pgid" 2>/dev/null || true
    wait "$install_pid" 2>/dev/null || true
    exit 1
  fi
  sleep 5
  waited=$((waited + 5))
done

if wait "$install_pid"; then
  # Assert the postcondition rather than trusting the installer's exit code.
  if detected="$(chrome_version)"; then
    echo "Postcondition satisfied: ${detected}"
    exit 0
  fi
  echo "playwright install reported success but no Chrome is on PATH" >&2
  exit 1
fi

echo "Playwright browser/dependency installation failed" >&2
exit 1
