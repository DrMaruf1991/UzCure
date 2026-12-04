"""Every tracked path that recreates or stops a generation container uses the one stop budget.

RC-027 reappeared in the API-only staging release (host-integration/staging-release/
api-only-staging-v2.sh: `compose up -d --no-deps api`, no guard), and `docker compose up`
stops the container it replaces with that OLD container's own stop timeout (measured on the
gate host: old 3 s -> new 20 s took 3.2 s; --timeout 20 took 20.5 s). A guard in one script
cannot protect a path that does not call it.

Ratchet: in every tracked shell script that drives Docker Compose, a lifecycle command
(up/down/stop/restart/rm/kill/create) that can touch a container serving plan generation
(it names one, or names no service and so acts on the whole stack) runs only inside the
one implementation, deploy/hetzner/deploy/stop-budget.sh (`service_up`, `service_stop`,
`stack_redeploy`), which reads the budget before it changes anything. Scripts of the engine
repo (host-integration/) are checked wherever they are present: the assembled backend
carries both repositories.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIBRARY = REPO / "deploy" / "hetzner" / "deploy" / "stop-budget.sh"
# Services whose container runs app.main and therefore plan generation: the Hetzner api
# (measured from routes in test_deploy_stop_budget_outlasts_the_drain) and the legacy
# single-host stack's backend (production.yml runs the image's default start.sh).
GENERATION_SERVICES = frozenset({"api", "backend"})
LIFECYCLE = ("up", "down", "stop", "restart", "rm", "kill", "create")
COMPOSE_CALL = re.compile(r"(?:^|[\s;&|({])(?:docker\s+compose|compose_stack|compose)\b(?P<rest>[^;&|]*)")
FLAGS_WITH_VALUE = {"-f", "--file", "--env-file", "-p", "--project-name", "-t", "--timeout", "--scale"}


def deploy_scripts() -> list[Path]:
    roots = [REPO / "deploy", REPO / "host-integration"]
    found = [p for root in roots if root.is_dir() for p in root.rglob("*")
             if p.is_file() and (p.suffix == ".sh" or p.name == "myrehab-deploy")]
    found += [p for p in REPO.glob("*.sh")]
    return sorted(set(found) - {LIBRARY})


QUOTED = re.compile(r""""(?:[^"\\]|\\.)*"|'[^']*'""")


def logical_lines(text: str):
    """(number, raw line, line with quoted text removed). Quoted text is never a command
    (echo/say messages); a quoted word in a command, e.g. "$service", is removed too, so the
    call reads as naming no service - the conservative reading (the whole stack)."""
    joined = re.sub(r"\\\n\s*", " ", text)
    for number, line in enumerate(joined.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        yield number, stripped, QUOTED.sub(" ", stripped)


def violations_in(text: str) -> list[str]:
    found = []
    for number, line, unquoted in logical_lines(text):
        for call in COMPOSE_CALL.finditer(unquoted):
            words = call.group("rest").split()
            # The compose function prefix may carry the environment name first (myrehab-deploy).
            index = next((i for i, w in enumerate(words) if w in LIFECYCLE), None)
            if index is None or any(w in ("config", "run", "exec", "ps", "logs", "build", "pull")
                                    for w in words[:index]):
                continue
            args, services, skip = words[index + 1:], [], False
            for word in args:
                if skip:
                    skip = False
                    continue
                if word in FLAGS_WITH_VALUE:
                    skip = True
                    continue
                if word.startswith("-"):
                    continue
                services.append(word.strip("\"'"))
            touches = not services or any(s in GENERATION_SERVICES or s.startswith("$") for s in services)
            if touches:
                found.append(f"{number}: {line}")
    return found


def test_the_library_is_the_one_implementation():
    text = LIBRARY.read_text(encoding="utf-8")
    assert "stop_budget_seconds()" in text and "service_up()" in text and "check_stop_budget()" in text
    for script in deploy_scripts():
        body = script.read_text(encoding="utf-8")
        for name in ("duration_s()", "check_stop_budget()", "stop_budget_seconds()", "service_up()"):
            assert name not in body, f"{script.relative_to(REPO)} re-implements {name}"


def test_no_deploy_path_recreates_or_stops_a_generation_container_without_the_budget():
    offenders = {
        str(script.relative_to(REPO)): bad
        for script in deploy_scripts()
        if (bad := violations_in(script.read_text(encoding="utf-8")))
    }
    assert not offenders, offenders


def test_the_ratchet_catches_what_it_must_and_spares_what_it_may():
    assert violations_in('compose "$env" up -d --no-deps api')
    assert violations_in("compose up -d --no-deps api || true")
    assert violations_in("docker compose -f production.yml down")
    assert violations_in("docker compose -f production.yml up -d --build")
    assert violations_in('compose "$env" up -d --no-deps "$service"')
    assert not violations_in('compose "$env" up -d --no-deps mobile')
    assert not violations_in('compose "$env" run --rm -T --no-deps --entrypoint python api -m x')
    # Even a timeout computed in place is refused outside the library: a failed budget read
    # inside "$(...)" would hand compose an empty timeout. service_up/service_stop read first.
    assert violations_in('compose_stack up -d --no-deps --timeout "$(stop_budget_seconds api)" api')
    assert not violations_in('service_up api "$api" && wait_healthy x 900 || ok=0')
    assert not violations_in("service_stop api api mobile >/dev/null")
    assert not violations_in('echo "  To stop:  docker compose -f production.yml down"')
    assert violations_in('say "starting api $TAG"; compose up -d --no-deps api || ok=0')
    assert violations_in("docker compose -f app.yml stop api mobile >/dev/null 2>&1 || true")


def _library_run(tmp_path, *, grace, graceful, call):
    """Run the library with a `die` that only logs (it must still refuse) and recorders."""
    import os
    import shutil
    import subprocess

    bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")
    assert bash
    harness = f'''
set -u
say() {{ echo "say: $*"; }}
die() {{ echo "die: $*" >&2; }}
jq() {{ cat >/dev/null; echo {grace}; }}
compose_stack() {{ echo "compose $*" >> calls; if [[ $1 == config ]]; then echo {{}}; fi; }}
docker() {{ echo "docker $*" >> calls; printf 'GRACEFUL_TIMEOUT_S={graceful}\n'; }}
source "{LIBRARY.as_posix()}"
touch calls
{call}
echo "rc=$?"
'''
    (tmp_path / "h.sh").write_text(harness, encoding="utf-8", newline="\n")
    result = subprocess.run([bash, "h.sh"], cwd=tmp_path, capture_output=True, text=True)
    return result, (tmp_path / "calls").read_text(encoding="utf-8")


def test_a_refusal_never_depends_on_the_callers_die_exiting(tmp_path):
    # 40 s against a 300 s drain: refused, non-zero, and no lifecycle command issued.
    result, calls = _library_run(tmp_path, grace="40s", graceful=300, call="service_up api img")
    assert "rc=1" in result.stdout and " up " not in calls, (result.stdout, result.stderr, calls)
    assert "does not outlast" in result.stderr
    result, calls = _library_run(tmp_path, grace="500ms", graceful=300, call="service_stop api api mobile")
    assert "rc=1" in result.stdout and " stop " not in calls, (result.stdout, calls)
    result, calls = _library_run(tmp_path, grace="500ms", graceful=300, call="stack_redeploy backend")
    assert "rc=1" in result.stdout and " down " not in calls and " up " not in calls, (result.stdout, calls)


def test_a_sufficient_budget_recreates_and_stops_with_that_budget(tmp_path):
    result, calls = _library_run(tmp_path, grace="5m10s", graceful=300, call="service_up api img")
    assert "rc=0" in result.stdout and "compose up -d --no-deps --timeout 310 api" in calls, calls
    result, calls = _library_run(tmp_path, grace="5m10s", graceful=300, call="service_stop api api mobile")
    assert "compose stop --timeout 310 api mobile" in calls, calls
