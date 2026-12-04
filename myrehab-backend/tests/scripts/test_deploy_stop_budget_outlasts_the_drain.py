"""A deploy never cuts an admitted plan generation (register RC-1, RC-027).

A container stop is SIGTERM to PID 1 (start.sh: `exec gunicorn ... --graceful-timeout N`)
and SIGKILL to the whole container once the compose `stop_grace_period` ends. The
generation drain (worker.drain_inflight_jobs) waits for each running generation up to its
admission deadline plus the finalization tail. Measured on an isolated gate
(claude-rel-g1/g2): with a 40 s stop budget a running author call was killed mid-request,
its answer lost (Responses store=False), and the author bought a second time; with
310 s / 300 s the run drained and finished with one call per stage.

So, for every service that runs plan generation, in this tree's own deployment
definitions (anchors and merge keys resolved as Docker Compose resolves them):

    gunicorn --graceful-timeout >= drain ceiling + SHUTDOWN_STEPS_SECONDS
    effective stop_grace_period  >= graceful-timeout + STOP_MARGIN_SECONDS

The drain ceiling is read from the code that serves generations, never restated here:
`worker.shutdown_drain_ceiling_seconds()` (the admission deadline,
PLAN_V2_GENERATION_DEADLINE_SECONDS at most 240 s, plus the finalization tail) where the
serving worker defines a drain; otherwise this tree's own admission constant
`dispatch_budget.GENERATION_DEADLINE_SECONDS`. Which services run generation is measured
by building each service's ASGI app and reading its routes (that test needs the assembled
backend: the bare host tree cannot import app.main without the engine).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deploy" / "hetzner" / "compose" / "app.yml"
# The legacy single-host stack (deploy.sh) runs the same image's start.sh as `backend`.
LEGACY_COMPOSE = REPO / "production.yml"
# What the compose file declares to the container (start.sh cannot observe its StopTimeout).
DECLARED_ENV = "MYREHAB_CONTAINER_STOP_GRACE"
# app.main's shutdown sequence allows the drain ceiling plus 30 s for its other steps
# (WebSockets, scheduler, row release, pool dispose) before it forces exit.
SHUTDOWN_STEPS_SECONDS = 30.0
# Between gunicorn's last worker kill and the runtime's SIGKILL, the master must exit.
STOP_MARGIN_SECONDS = 10.0
DOCKER_DEFAULT_STOP_SECONDS = 10.0
GENERATION_ROUTE = "/api/plans/jobs"


def drain_ceiling_seconds() -> tuple[float, str]:
    from app.features.plan_generation.jobs import worker

    ceiling = getattr(worker, "shutdown_drain_ceiling_seconds", None)
    if callable(ceiling):
        return float(ceiling()), "worker.shutdown_drain_ceiling_seconds()"
    from app.features.plan_generation.application import dispatch_budget

    return float(dispatch_budget.GENERATION_DEADLINE_SECONDS), "dispatch_budget.GENERATION_DEADLINE_SECONDS"


def seconds(duration) -> float:
    """A Compose duration (`40s`, `5m10s`, `1h`, or a bare number of seconds)."""
    if duration is None:
        return DOCKER_DEFAULT_STOP_SECONDS
    if isinstance(duration, (int, float)):
        return float(duration)
    if re.fullmatch(r"\d+(?:\.\d+)?", str(duration).strip()):
        return float(duration)
    parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?)s)?", str(duration).strip())
    assert parts and any(parts.groups()), f"unparsable stop_grace_period {duration!r}"
    hours, minutes, secs = parts.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(secs or 0)


def graceful_timeout(script: str) -> float:
    text = (REPO / script).read_text(encoding="utf-8")
    launch = re.search(r"exec gunicorn .*?(?=\n\s*else|\nfi)", text, re.S)
    assert launch, f"{script} launches no gunicorn"
    found = re.search(r"--graceful-timeout (\d+)", launch.group(0))
    if found is None and re.search(r'--graceful-timeout "\$GRACEFUL_TIMEOUT_S"', launch.group(0)):
        found = re.search(r"^GRACEFUL_TIMEOUT_S=(\d+)\b", text, re.M)
    assert found, f"{script}: gunicorn has no --graceful-timeout (its default is 30 s)"
    return float(found.group(1))


def start_script(service: dict) -> str:
    """The image's CMD is `bash start.sh`; start.sh hands SERVICE_ROLE=mobile_api to start-mobile.sh."""
    role = str(environment(service).get("SERVICE_ROLE", "full"))
    return {"full": "start.sh", "mobile_api": "start-mobile.sh"}[role]


# start.sh execs gunicorn on app.main, whose lifespan starts the plan job
# dispatcher unconditionally; start-mobile.sh serves app.mobile_main. The test
# below builds both apps and reads their routes, so this map cannot go stale.
GENERATION_SCRIPTS = frozenset({"start.sh"})


def serves_generation(script: str) -> bool:
    return script in GENERATION_SCRIPTS


def assert_service_generation_scope(service: dict) -> bool:
    """Applicability is a measured route/startup contract, including exclusions."""
    script = start_script(service)
    expected = serves_generation(script)
    assert measured_generation_routes(script) is expected, f"{script}: mounted generation routes disagree with startup role"
    if not expected:
        assert environment(service).get("SERVICE_ROLE") == "mobile_api"
        assert script == "start-mobile.sh"
        assert "exec gunicorn app.mobile_main:app" in (REPO / script).read_text(encoding="utf-8")
    return expected


def measured_generation_routes(script: str) -> bool:
    if script == "start.sh":
        from app.main import app
    else:
        from app.mobile_main import app
    # The OpenAPI document is the app's own resolved route table (included routers are
    # lazy in this FastAPI version, so app.routes does not list their paths).
    return any(path.startswith(GENERATION_ROUTE) for path in app.openapi()["paths"])


def app_services() -> dict[str, dict]:
    """Every service, in every tracked compose file, that runs this repository's image."""
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    found = {name: svc for name, svc in services.items() if "API_IMAGE" in str(svc.get("image")) or
             "MOBILE_IMAGE" in str(svc.get("image"))}
    if LEGACY_COMPOSE.is_file():
        legacy = yaml.safe_load(LEGACY_COMPOSE.read_text(encoding="utf-8"))["services"]
        # Built from this tree and running the image's own CMD (bash start.sh); a service
        # with its own command (the SMS worker) runs no web app.
        found.update({f"production.yml:{name}": svc for name, svc in legacy.items()
                      if isinstance(svc.get("build"), dict) and svc["build"].get("context") == "."
                      and "command" not in svc})
    return found


def environment(service: dict) -> dict:
    env = service.get("environment") or {}
    if isinstance(env, list):  # the list form: ["KEY=value", ...]
        env = dict(item.split("=", 1) for item in env if "=" in item)
    return env


def declared_env(service: dict):
    return environment(service).get(DECLARED_ENV)


def test_the_generation_service_is_measured_not_assumed():
    services = app_services()
    assert "production.yml:backend" in services, sorted(services)
    measured = {name: measured_generation_routes(start_script(svc)) for name, svc in services.items()}
    assert measured == {name: serves_generation(start_script(svc)) for name, svc in services.items()}
    assert measured.get("api") is True, measured
    # The mobile API exposes no generation route; if one is ever added, the
    # invariant below starts applying to it automatically.
    assert measured.get("mobile") is False, measured


@pytest.mark.parametrize("name", sorted(app_services()))
def test_a_stop_never_cuts_an_admitted_generation(name):
    service = app_services()[name]
    script = start_script(service)
    if not assert_service_generation_scope(service):
        return
    ceiling, source = drain_ceiling_seconds()
    graceful = graceful_timeout(script)
    grace = seconds(service.get("stop_grace_period"))
    assert graceful >= ceiling + SHUTDOWN_STEPS_SECONDS, (
        f"{script} --graceful-timeout {graceful:.0f}s < drain ceiling {ceiling:.0f}s ({source}) "
        f"+ {SHUTDOWN_STEPS_SECONDS:.0f}s: a stop cuts running generations"
    )
    assert grace >= graceful + STOP_MARGIN_SECONDS, (
        f"{name} stop_grace_period {grace:.0f}s < graceful-timeout {graceful:.0f}s "
        f"+ {STOP_MARGIN_SECONDS:.0f}s: the runtime SIGKILLs the drain"
    )


@pytest.mark.parametrize("duration,expected", [("40s", 40), ("5m10s", 310), ("1h", 3600), ("90", 90),
                                               (None, DOCKER_DEFAULT_STOP_SECONDS), ("1m30.5s", 90.5)])
def test_compose_durations_are_read_exactly(duration, expected):
    assert seconds(duration) == expected


@pytest.mark.parametrize("name", sorted(app_services()))
def test_the_container_is_told_the_stop_budget_it_really_has(name):
    """start.sh refuses to serve unless the declared budget outlasts its drain; that is only
    sound if the declaration IS the stop_grace_period: one YAML node, two keys."""
    service = app_services()[name]
    if not assert_service_generation_scope(service):
        return
    declared = declared_env(service)
    assert declared is not None, f"{name} declares no {DECLARED_ENV}: start.sh would refuse to serve"
    assert seconds(declared) == seconds(service.get("stop_grace_period")), (declared, service.get("stop_grace_period"))
    compose = LEGACY_COMPOSE if name.startswith("production.yml:") else COMPOSE
    text = compose.read_text(encoding="utf-8")
    anchors = re.findall(r"stop_grace_period: \*(\w+)", text)
    assert anchors and all(re.search(rf"{DECLARED_ENV}: \*{a}\b", text) for a in anchors), (
        f"{compose.name}: stop_grace_period and {DECLARED_ENV} must be the same anchored value")
