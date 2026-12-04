"""app.main under gunicorn for the container-stop gate, with faults at the provider boundary.

The production entrypoint is `exec gunicorn app.main:app --worker-class
app.asgi_worker.UzCureUvicornWorker --graceful-timeout N` as PID 1 (start.sh,
Dockerfile CMD). The SIGTERM -> drain -> exit sequence that a container stop
exercises lives in gunicorn's master/worker shutdown, which the uvicorn-only
fault server (`_fault_server`) does not run. This module is the gunicorn target:
it installs the same offline faults inside each worker, then exposes app.main.

    UZCURE_GATE_FAULTS=slow:author_grounded_rehabilitation_plan:1   (comma separated)
    UZCURE_GATE_SLOW_SECONDS=60       how long a `slow` fault holds its call
    UZCURE_GATE_FAST_LEASES=1         heartbeat/stale/sweep shortened, as --fast-leases

Fixture mode only: production code has no fault hook, and this refuses to serve
real providers.
"""

from __future__ import annotations

import os

from tests.gates import _fault_server as faults

if os.environ.get("LLM_FIXTURE_MODE", "").strip().lower() not in {"1", "true", "yes", "on"}:
    raise RuntimeError("LLM_FIXTURE_MODE is not on; the gunicorn fault app runs offline only")

_FAST = os.environ.get("UZCURE_GATE_FAST_LEASES") == "1"
if _FAST:
    faults.fast_leases()  # before app.main binds the lease constants
faults._SLOW_SECONDS = float(os.environ.get("UZCURE_GATE_SLOW_SECONDS") or faults._SLOW_SECONDS)
faults.install(faults.parse_faults([s for s in os.environ.get("UZCURE_GATE_FAULTS", "").split(",") if s]))

import app.main  # noqa: E402
from app.features.plan_generation.jobs import worker  # noqa: E402

if _FAST:
    worker._STUCK_SWEEP_INTERVAL_SECONDS = 2.0

app = app.main.app
