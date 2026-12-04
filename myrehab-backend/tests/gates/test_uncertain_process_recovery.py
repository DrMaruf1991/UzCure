"""Real process recovery on disposable PostgreSQL with provider fixtures only."""

from pathlib import Path

import pytest
from sqlalchemy import text

from tests.gates import test_failure_injection_gate as old_gate
from tests.gates._stack import requires_gate_postgres

pytestmark = [requires_gate_postgres]

# Every corpus case opens with a patient-label line that admission refuses until the
# doctor decides it (tests/gates/_stack.submit). These gates test process-loss recovery, not source
# preparation, so they take the legacy-compatibility decision: main's content.
LABEL_LINES = "withhold"


@pytest.fixture(autouse=True)
def declared_fixture_specialty(monkeypatch):
    original = old_gate._one_patient

    def prepared():
        doctor, patient = original()
        from app.db.database import SessionLocal

        with SessionLocal() as db:
            db.execute(
                text("UPDATE doctors SET specialty='rehabilitation' WHERE user_id=:id"),
                {"id": doctor.user_id},
            )
            db.commit()
        return doctor, patient

    monkeypatch.setattr(old_gate, "_one_patient", prepared)


@pytest.mark.parametrize("stop_signal", ["SIGTERM", "SIGKILL"])
def test_interrupted_provider_request_is_observable_and_never_rebought(tmp_path: Path, stop_signal):
    import json
    import signal
    import time

    import httpx

    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob
    from tests.gates._stack import (
        _rows,
        headers,
        ledger,
        submit,
        submit_ok,
        wait_for_stage,
        wait_terminal,
    )

    doctor, patient = old_gate._one_patient()
    with old_gate.fault_server(
        tmp_path, "origin", f"slow:{old_gate.AUTHOR}:1", fast_leases=True
    ) as origin:
        job = submit_ok(origin.base, doctor, patient, old_gate.EN, "en", label_lines=LABEL_LINES)
        running = wait_for_stage(origin.base, doctor, job, old_gate.AUTHOR)
        with old_gate.fault_server(tmp_path, "successor", fast_leases=True) as successor:
            sent = time.monotonic()
            origin.signal(getattr(signal, stop_signal))
            done = wait_terminal(successor.base, doctor, job, timeout_s=60)
            elapsed = time.monotonic() - sent
            retry = httpx.post(
                f"{successor.base}/api/plans/jobs/{job}/retry", headers=headers(doctor), timeout=10
            )
            repeated = submit(
                successor.base,
                doctor,
                patient,
                old_gate.EN,
                "en",
                key="after-process-loss",
                label_lines=LABEL_LINES,
            )
            operations = httpx.get(f"{successor.base}/openapi.json", timeout=10).json()["paths"]
    rows = ledger(job)
    with SessionLocal() as db:
        row = db.get(PlanGenerationJob, job)
        entries = row.candidate_checkpoint_json["entries"]
        checkpoint_states = {
            key.split(":")[1]: value.get("state")
            for key, value in entries.items()
            if key.startswith("llm:")
        }
        plan_id = row.plan_id
    released = _rows(
        "SELECT count(*) n FROM plan_generation_events WHERE job_id=:j AND event_type='released_for_shutdown'",
        job,
    )[0]["n"]
    evidence = {
        "signal": stop_signal,
        "terminal_seconds": round(elapsed, 3),
        "status": done["status"],
        "error_code": done.get("error_code"),
        "error_message": done.get("error_message"),
        "retryable": done.get("retryable"),
        "condition": done.get("condition"),
        "original_worker": running["worker_id"],
        "final_worker": done["worker_id"],
        "attempt_count": done["attempt_count"],
        "released_for_shutdown": released,
        "physical_calls": [
            {"stage": r["stage"], "outcome": r["outcome"], "attempt": r["attempt_no"]} for r in rows
        ],
        "checkpoint_states": checkpoint_states,
        "retry_http": retry.status_code,
        "new_intent_http": repeated.status_code,
        "new_intent_same_job": repeated.json().get("job_id") == job,
        "plan_id": plan_id,
        "job_operations": sorted(p for p in operations if "/plans/jobs" in p),
    }
    (tmp_path / "process-recovery-evidence.json").write_text(json.dumps(evidence, indent=2))
    assert done["status"] == "failed" and "DISPATCH_UNRESOLVED" in done["error_code"], evidence
    assert done["retryable"] is False, evidence
    assert done["condition"]["dispatch_recovery"]["state"] == "unresolved", evidence
    assert done["condition"]["dispatch_recovery"]["checkpoint_pending_calls"] == 1, evidence
    assert "dispatch_unresolved" in done["condition"]["reasons"], evidence
    assert retry.status_code == 409, evidence
    # An ended job never answers a new intent (audit C, C8). Its author request
    # started before the signal and the job ended within 60 s of it, inside the
    # request's deadline plus grace: it may still be in flight, so the patient's
    # next intent is refused, not joined, until it cannot be.
    assert repeated.status_code == 409 and "CANDIDATE_DISPATCH_UNRESOLVED" in repeated.text, evidence
    assert old_gate.jobs_for_patient(job) == 1, evidence
    assert old_gate.paid(job) == {old_gate.ASSESS: 1, old_gate.AUTHOR: 1}, evidence
    assert checkpoint_states[old_gate.ASSESS] == "complete", evidence
    assert checkpoint_states[old_gate.AUTHOR] in {"pending", "interrupted"}, evidence
    assert plan_id is None, evidence
    assert done["worker_id"] != running["worker_id"], evidence
    assert released == (1 if stop_signal == "SIGTERM" else 0), evidence


def test_independent_exact_fixture_receipt_resumes_after_process_death_without_rebuy(
    tmp_path: Path,
):
    import json
    import signal
    import subprocess
    import sys
    import time

    import httpx

    from tests.gates._stack import (
        Server,
        headers,
        ledger,
        read_job,
        server_env,
        submit_ok,
        wait_terminal,
    )

    doctor, patient = old_gate._one_patient()
    receipt = tmp_path / "private-fixture-provider-receipt.json"
    env = server_env(GATE_PROVIDER_RECEIPT=str(receipt))
    with Server(
        tmp_path / "receipt-origin.log",
        "--fast-leases",
        env=env,
        module="tests.gates._receipt_fault_server",
    ) as origin:
        job = submit_ok(origin.base, doctor, patient, old_gate.EN, "en", label_lines=LABEL_LINES)
        limit = time.monotonic() + 30
        while not receipt.exists():
            assert time.monotonic() < limit, "fixture provider never produced its receipt"
            time.sleep(0.1)
        produced = json.loads(receipt.read_text())
        assert produced["job_id"] == job and produced["response"]["tool_input"]
        with old_gate.fault_server(tmp_path, "receipt-successor", fast_leases=True) as successor:
            origin.signal(signal.SIGKILL)
            failed = wait_terminal(successor.base, doctor, job, timeout_s=60)
            assert failed["status"] == "failed" and failed["retryable"] is False, failed
            assert len(ledger(job)) == 2
            subprocess.run(
                [sys.executable, "-m", "tests.gates._deliver_fixture_receipt", str(receipt)],
                env=server_env(),
                check=True,
                timeout=30,
            )
            ready = read_job(successor.base, doctor, job)
            assert ready["retryable"] is True, ready
            retry = httpx.post(
                f"{successor.base}/api/plans/jobs/{job}/retry", headers=headers(doctor), timeout=10
            )
            assert retry.status_code == 202, retry.text
            terminal = wait_terminal(successor.base, doctor, job, timeout_s=60)
    counts = old_gate.paid(job)
    evidence = {
        "status": terminal["status"],
        "error_code": terminal.get("error_code"),
        "calls_by_stage": dict(counts),
        "before_receipt_retryable": failed["retryable"],
        "after_receipt_retryable": ready["retryable"],
        "receipt_generated_before_sigkill": True,
        "physical_calls": [{"stage": r["stage"], "outcome": r["outcome"]} for r in ledger(job)],
    }
    (tmp_path / "late-receipt-evidence.json").write_text(json.dumps(evidence, indent=2))
    assert counts[old_gate.ASSESS] == 1 and counts[old_gate.AUTHOR] == 1, evidence
    assert counts["verify_complete_artifact"] == 1, evidence
    assert len(ledger(job)) == 3, evidence
    assert terminal["status"] == "succeeded", evidence
