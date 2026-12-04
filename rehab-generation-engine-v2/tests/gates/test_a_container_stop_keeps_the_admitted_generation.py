"""A container stop keeps the admitted generation: drained, or recovered, never reset.

Owner invariant: a deploy never silently loses or duplicates an admitted
generation and never resets its submission deadline. A container stop is
`SIGTERM` to PID 1 (start.sh `exec gunicorn ... --graceful-timeout N`), then
`SIGKILL` to every process in the container once the compose
`stop_grace_period` ends. These gates reproduce exactly that sequence on a real
gunicorn master + UzCureUvicornWorker over the gate PostgreSQL: the master runs
in its own process group, SIGTERM goes to the master, and when the stop budget
ends the whole group is SIGKILLed, as the container runtime does. An author call
held 60 s (production author calls measured 17-80 s) is in flight when the stop
begins.

1. With the budgets this tree tracks (start.sh, deploy/hetzner/compose/app.yml)
   the drain must finish the run: one worker, each clinical stage bought once,
   no shutdown release, the original deadline.
2. With a stop budget shorter than the drain (the 40 s x-app-defaults value
   that the host-only deployment definition gives the api service), the
   process is killed mid-author. Recovery must then keep the job, its original
   deadline and its completed Assess, and the run's measured outcome is
   written to the gate log as evidence for the deployment-definition finding.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import httpx
import yaml

from tests.gates._stack import (
    CORPUS,
    REPO,
    _free_port,
    _rows,
    job_row,
    ledger,
    requires_gate_postgres,
    seed_doctors,
    server_env,
    submit_ok,
    wait_for_stage,
    wait_terminal,
)

pytestmark = [requires_gate_postgres]

ASSESS = "assess_patient_context"
AUTHOR = "author_grounded_rehabilitation_plan"
VERIFY = "verify_complete_artifact"
EN = (CORPUS / "case1.en.md").read_text(encoding="utf-8")
SLOW_AUTHOR_SECONDS = 60.0
HOST_ONLY_API_STOP_GRACE = 40  # host e0d0012 deploy/hetzner/compose/app.yml x-app-defaults


def tracked_stop_budgets() -> tuple[int, int]:
    """(gunicorn --graceful-timeout, api stop_grace_period) exactly as this tree ships them."""
    start = (REPO / "start.sh").read_text(encoding="utf-8")
    declaration = re.search(r"^\s*GRACEFUL_TIMEOUT_S=(\d+)\s*$", start, re.MULTILINE)
    assert declaration, "startup must declare its actual graceful timeout"
    graceful = int(declaration.group(1))
    # YAML anchors override inherited defaults. Text matching incorrectly read
    # the 40-second default instead of the API's resolved 310-second alias.
    compose = yaml.safe_load((REPO / "deploy" / "hetzner" / "compose" / "app.yml").read_text(encoding="utf-8"))
    duration = str(compose["services"]["api"]["stop_grace_period"])
    seconds = re.fullmatch(r"(\d+)s", duration)
    assert seconds, f"unrecognized API stop duration: {duration!r}"
    return graceful, int(seconds.group(1))


class GunicornContainer:
    """PID 1 of the api container: gunicorn, launched with start.sh's own flags."""

    def __init__(self, log: Path, *, graceful: int, faults: str = "") -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log_path = log
        self.cmd = [
            sys.executable, "-m", "gunicorn", "tests.gates._gunicorn_fault_app:app",
            "--worker-class", "app.asgi_worker.UzCureUvicornWorker",
            "--workers", "1",
            "--bind", f"127.0.0.1:{self.port}",
            "--timeout", "600",
            "--graceful-timeout", str(graceful),
        ]
        self.env = server_env(
            UZCURE_GATE_FAULTS=faults,
            UZCURE_GATE_SLOW_SECONDS=str(SLOW_AUTHOR_SECONDS),
            UZCURE_GATE_FAST_LEASES="1",
        )
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> "GunicornContainer":
        self._log = self.log_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(self.cmd, cwd=REPO, env=self.env, stdout=self._log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            assert self.proc.poll() is None, f"gunicorn exited {self.proc.returncode}:\n{self.tail()}"
            try:
                if httpx.get(f"{self.base}/health/live", timeout=2).status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        self.kill()
        raise AssertionError(f"gunicorn not live after 180 s:\n{self.tail()}")

    def __exit__(self, *exc: object) -> None:
        self.kill()

    def container_stop(self, grace_s: float) -> dict:
        """`docker stop -t grace_s`: SIGTERM to PID 1, SIGKILL to the group at the grace."""
        assert self.proc is not None
        sent = time.monotonic()
        self.proc.send_signal(signal.SIGTERM)
        try:
            code = self.proc.wait(timeout=grace_s)
            return {"exited_by_itself": True, "exit_code": code, "seconds": time.monotonic() - sent}
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
            return {"exited_by_itself": False, "exit_code": self.proc.returncode,
                    "seconds": time.monotonic() - sent}

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()
        if hasattr(self, "_log") and not self._log.closed:
            self._log.close()

    def tail(self, lines: int = 80) -> str:
        return "\n".join(self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])


def _deadline(job_id: str):
    return _rows("SELECT generation_deadline_at FROM plan_generation_jobs WHERE id = :j", job_id)[0][
        "generation_deadline_at"
    ]


def _events(job_id: str, event_type: str) -> int:
    return _rows(
        "SELECT count(*) AS n FROM plan_generation_events WHERE job_id = :j AND event_type = '"
        + event_type + "'",
        job_id,
    )[0]["n"]


def _clinical(job_id: str) -> dict[str, int]:
    paid = Counter(row["stage"] for row in ledger(job_id))
    return {stage: n for stage, n in paid.items() if not stage.endswith("_plan_presentations")}


def _patient_jobs(job_id: str) -> int:
    """Generations of this job's patient admitted since it (gate patients are reused across gates)."""
    return _rows(
        "SELECT count(*) AS n FROM plan_generation_jobs o, plan_generation_jobs j "
        "WHERE j.id = :j AND o.patient_id = j.patient_id AND o.created_at >= j.created_at",
        job_id,
    )[0]["n"]


def _evidence(name: str, payload: dict) -> None:
    label = os.environ.get("LABEL")
    target = Path("/gate-logs") / f"pg-{label}-{name}.json" if label and Path("/gate-logs").is_dir() else None
    text = json.dumps(payload, indent=1, sort_keys=True, default=str)
    print(text)
    if target is not None:
        target.write_text(text, encoding="utf-8")


def _start_and_stop(tmp_path: Path, *, graceful: int, grace: int) -> tuple:
    [doctor] = seed_doctors([(1, 71_001 + grace, 1)])
    patient_id = doctor.patient_ids[0]
    with GunicornContainer(tmp_path / f"stop-{grace}.log", graceful=graceful,
                           faults=f"slow:{AUTHOR}:1") as old:
        job_id = submit_ok(old.base, doctor, patient_id, EN, "en", label_lines="withhold")
        running = wait_for_stage(old.base, doctor, job_id, AUTHOR)
        admitted_deadline = _deadline(job_id)
        in_flight = [row["outcome"] for row in ledger(job_id) if row["stage"] == AUTHOR]
        stop = old.container_stop(grace)
        log = old.tail(200)
    return doctor, job_id, running, admitted_deadline, in_flight, stop, log


def test_the_tracked_stop_budgets_drain_the_running_generation(tmp_path: Path) -> None:
    graceful, grace = tracked_stop_budgets()
    doctor, job_id, running, admitted, in_flight, stop, log = _start_and_stop(
        tmp_path, graceful=graceful, grace=grace)
    done = job_row(job_id)
    _evidence("tracked-stop", {"graceful": graceful, "grace": grace, "stop": stop, "job": done,
                               "clinical_calls": _clinical(job_id), "in_flight_at_stop": in_flight})
    assert in_flight == ["pending"], in_flight
    assert stop["exited_by_itself"] and stop["exit_code"] == 0, (stop, log)
    assert done["status"] == "succeeded", (done, log)
    assert _clinical(job_id) == {ASSESS: 1, AUTHOR: 1, VERIFY: 1}, ledger(job_id)
    assert _events(job_id, "released_for_shutdown") == 0, log
    assert _deadline(job_id) == admitted
    assert _patient_jobs(job_id) == 1


def _result_summary(job_id: str) -> dict:
    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob

    with SessionLocal() as db:
        result = db.get(PlanGenerationJob, job_id).result_json or {}
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    return {
        "phases": len(result.get("phases") or []),
        "is_actionable": result.get("is_actionable"),
        "verdict": result.get("verdict"),
        "findings": [f.get("code") for f in result.get("findings") or []],
        "delivery": artifact.get("delivery"),
        "draft": artifact.get("draft"),
        "disposition": artifact.get("disposition"),
        "statements": len(artifact.get("statements") or []),
        "medication_schedule": len(result.get("medication_schedule") or []),
        "safety_alerts": len(result.get("safety_alerts") or []),
    }


def _timeline(job_id: str) -> list[dict]:
    """Every durable transition, in order: which claim did what (attempt_count is the claim token)."""
    return _rows(
        "SELECT attempt, event_type, from_state, to_state, at, meta FROM plan_generation_events "
        "WHERE job_id = :j ORDER BY at, id",
        job_id,
    )


def test_a_stop_budget_shorter_than_the_drain_kills_mid_author_and_recovery_keeps_the_job(
    tmp_path: Path,
) -> None:
    """The host-only 40 s api grace on the 300 s drain: the documented NEVER-FAIL path.

    The killed author request is ambiguous (reserved, possibly billed, its answer
    unrecoverable: the Responses API is called with store=False). Policy D2/OM-3
    ("buy the author once more") is superseded by the owner's three-call contract
    (2026-10-09; tests/gates/test_failure_injection_gate
    .assert_lost_dispatch_abandoned_and_never_bought_again): record it ABANDONED,
    POSSIBLY BILLED, exactly once, never buy the author again, and end the job
    honestly - not failed - as the doctor's draft that withholds every unverified
    leaf and names its cause. Anything else - a failed job, a second purchase, an
    unrecorded abandonment, a renewed deadline - fails this gate.
    """
    graceful, _ = tracked_stop_budgets()
    doctor, job_id, running, admitted, in_flight, stop, log = _start_and_stop(
        tmp_path, graceful=graceful, grace=HOST_ONLY_API_STOP_GRACE)
    killed = job_row(job_id)
    with GunicornContainer(tmp_path / "restart.log", graceful=graceful) as new:
        record = wait_terminal(new.base, doctor, job_id, timeout_s=900.0)
        restart_log = new.tail(200)
    final = job_row(job_id)
    calls = ledger(job_id)
    outcomes = [(row["attempt_no"], row["stage"], row["outcome"]) for row in calls]
    abandoned = [row["meta"] for row in _timeline(job_id) if row["event_type"] == "dispatch_abandoned"]
    _evidence("short-stop", {
        "graceful": graceful, "grace": HOST_ONLY_API_STOP_GRACE, "stop": stop,
        "in_flight_at_stop": in_flight, "job_after_kill": killed, "final_job": final,
        "final_status": record["status"], "final_error_code": record.get("error_code"),
        "clinical_calls": _clinical(job_id), "ledger": outcomes,
        "deadline_unchanged": _deadline(job_id) == admitted,
        "released_for_shutdown": _events(job_id, "released_for_shutdown"),
        "timeline": [(r["attempt"], r["event_type"], r["from_state"], r["to_state"], r["at"]) for r in _timeline(job_id)],
        "dispatch_abandoned": abandoned,
        "result": _result_summary(job_id),
    })
    # The stop budget really did end the process mid-author: the reproduction holds.
    assert in_flight == ["pending"], in_flight
    assert stop["exited_by_itself"] is False, (stop, log)
    # The same job, its original deadline, one generation for the patient.
    assert _deadline(job_id) == admitted
    assert _patient_jobs(job_id) == 1
    # Ended, not failed or held: the deadline was not exhausted by the restart.
    assert record["status"] == "succeeded", (record, restart_log)
    # A saved technical-stop draft names its stop on the row (staging bbc6df55).
    assert str(record.get("error_code") or "").startswith("GENERATION_DRAFT_"), record
    # The ambiguous author is disclosed exactly once as abandoned, possibly billed,
    # and is never bought again; nothing completed is bought again.
    assert len(abandoned) == 1 and abandoned[0]["disposition"] == "abandoned_possibly_billed", abandoned
    assert _clinical(job_id) == {ASSESS: 1, AUTHOR: 1}, outcomes
    killed_author = [row for row in calls if row["stage"] == AUTHOR and row["attempt_no"] == 1]
    assert [row["outcome"] for row in killed_author] != ["completed"], outcomes
    # The honest end: the doctor's draft, every unverified leaf withheld, the cause named.
    result = _result_summary(job_id)
    assert (result["delivery"], result["phases"], result["is_actionable"]) == ("DOCTOR_DRAFT", 0, False), result
    assert result["draft"]["cause"] in result["findings"], result
