"""Gate 12: every fault of spec §3.3, one test per row.

Each fault is injected at the provider boundary of a real server
(tests/gates/_fault_server.py) or at the process / database level. Under the
owner's three-call contract (2026-10-09) a generation makes exactly three paid
requests - ASSESS, AUTHOR, VERIFY - each once: a faulted request is never
retried, waited out or bought again. The job ends truthfully in one attempt,
as the doctor's draft that withholds every unverified leaf and names its
cause, and re-pays no completed layer (spec §3.3 preamble). A request lost in
flight is disclosed once as abandoned, possibly billed, and is never bought
again. The call count is asserted exactly.
"""

from __future__ import annotations

import json
import os
import re
import signal
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from tests.gates._stack import (
    C1_STAGES,
    CORPUS,
    Server,
    _rows,
    assert_c10_clean,
    assert_presentation_set,
    clinical_calls,
    condition,
    footprint,
    headers,
    job_row,
    ledger,
    policy_bundle_json,
    read_job,
    requires_gate_postgres,
    seed_doctors,
    server_env,
    submit,
    submit_ok,
    wait_for_stage,
    wait_terminal,
)

pytestmark = [requires_gate_postgres]

ASSESS = "assess_patient_context"
AUTHOR = "author_grounded_rehabilitation_plan"
VERIFY = "verify_complete_artifact"
EN = (CORPUS / "case1.en.md").read_text(encoding="utf-8")
# Every corpus case opens with a patient-label line that admission refuses until the
# doctor decides it (tests/gates/_stack.submit). These gates test recovery and fencing, not source
# preparation, so they take the legacy-compatibility decision: main's content.
LABEL_LINES = "withhold"
EDITED = EN + "\n\nNote added after the page reloaded."  # the same doctor's changed request
PHASE_RANK = {"pending": 0, "active": 1, "done": 2, "failed": 2, "skipped": 2}
# Fixture calls cost $0 (generation_condition's PAID WASTE check renders the sum).
FAILED_ONE = "failed_paid_calls:1:$0.0000"
# Clinical physical calls: one per layer (assess, author, verify); offline, no repair
# is needed. The presentation operations are counted apart, by their own contract
# (_stack.assert_presentation_set: per chunk a translation per locale and one check).
FAULT_FREE_CALLS = 3


def _evidence(name: str, payload: dict) -> None:
    """The run's observed end state, written to the gate log before any assertion."""
    label = os.environ.get("LABEL")
    target = Path("/gate-logs") / f"pg-{label}-{name}.json" if label and Path("/gate-logs").is_dir() else None
    text = json.dumps(payload, indent=1, sort_keys=True, default=str)
    print(text)
    if target is not None:
        target.write_text(text, encoding="utf-8")


def observed(name: str, job_id: str, record: dict) -> dict:
    """What the job persisted and what the doctor's GET returned, as evidence."""
    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob

    with SessionLocal() as db:
        result = db.get(PlanGenerationJob, job_id).result_json or {}
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    payload = {
        "doctor_get": {key: record.get(key) for key in ("status", "error_code", "progress_step")},
        "doctor_get_plan_phases": len(((record.get("result") or {}).get("phases")) or []),
        "job": job_row(job_id),
        "ledger": [(row["attempt_no"], row["stage"], row["outcome"]) for row in ledger(job_id)],
        "violations": condition(job_id)["violations"],
        "events": [row["event_type"] for row in _rows(
            "SELECT event_type FROM plan_generation_events WHERE job_id = :j ORDER BY id", job_id)],
        "abandoned": [row["meta"] for row in _rows(
            "SELECT meta FROM plan_generation_events WHERE job_id = :j AND event_type = 'dispatch_abandoned'",
            job_id)],
        "result": {
            "phases": len(result.get("phases") or []),
            "is_actionable": result.get("is_actionable"),
            "verdict": result.get("verdict"),
            "findings": [f.get("code") for f in result.get("findings") or []],
            "delivery": artifact.get("delivery"),
            "draft": artifact.get("draft"),
        },
    }
    _evidence(name, payload)
    return payload


def assert_one_failed_request_ends_the_job_as_a_draft(
    name: str, job_id: str, record: dict, stage: str, outcome: str,
    cause: str = "GENERATION_DRAFT_AI_REQUEST_FAILED",
) -> dict:
    """The faulted request was sent once and never again; the job ended in that
    attempt as the doctor's draft with every unverified leaf withheld and its
    true cause named."""
    seen = observed(name, job_id, record)
    # The saved draft names its stop on the row (staging bbc6df55, 2026-10-10).
    assert record["status"] == "succeeded" and record.get("error_code") == cause, seen
    assert record.get("outcome") == "stopped_technical", seen  # persisted vocabulary (v1218, S2)
    upto = [ASSESS, AUTHOR, VERIFY][: [ASSESS, AUTHOR, VERIFY].index(stage)]
    assert seen["ledger"] == [(1, s, "completed") for s in upto] + [(1, stage, outcome)], seen
    assert seen["result"]["phases"] == 0 and seen["result"]["is_actionable"] is False, seen
    assert seen["result"]["delivery"] == "DOCTOR_DRAFT", seen
    assert seen["result"]["draft"]["cause"] == cause and cause in seen["result"]["findings"], seen
    assert "waiting_for_ai_service" not in seen["events"], seen
    assert_violations(job_id, {FAILED_ONE}, calls=len(upto) + 1)
    return seen


def reclaimed_by(*worker_ids: str) -> str:
    """The lineage fact a release-and-reclaim leaves (generation_condition, OWNERSHIP AND LINEAGE)."""
    return "multiple_workers:" + ",".join(sorted(worker_ids))


def assert_violations(job_id: str, expected: set[str], *, calls: int) -> dict:
    """Refined C10 for a fault scenario: exactly what the injected fault must leave, nothing
    else, in exactly `calls` clinical physical calls (spec §3.3: one extra per injected
    fault), and the presentation set exactly as approved."""
    found = condition(job_id)
    assert sorted(found["violations"]) == sorted(expected), (
        f"C10 {job_id}: {found['violations']} != {sorted(expected)}"
    )
    assert clinical_calls(found, job_id) == calls, found["llm"]
    assert set(found["llm"]["by_stage"]) <= C1_STAGES, found["llm"]["by_stage"]
    assert_presentation_set(job_id)
    return found


def assert_fault_free(job_id: str) -> None:
    """C10 clean, and no fault means no extra physical call (spec §3.3)."""
    found = assert_c10_clean(job_id)
    assert clinical_calls(found, job_id) == FAULT_FREE_CALLS, found["llm"]


def fault_server(
    tmp_path: Path,
    name: str,
    *faults: str,
    fast_leases: bool = False,
    env: dict[str, str] | None = None,
) -> Server:
    args = [arg for fault in faults for arg in ("--fault", fault)]
    if fast_leases:
        args.append("--fast-leases")
    return Server(
        tmp_path / f"{name}.log", *args, env=env or server_env(), module="tests.gates._fault_server"
    )


def paid(job_id: str) -> Counter:
    """Physical calls per stage across every attempt: what a resume must not repeat."""
    return Counter(row["stage"] for row in ledger(job_id))


def calls_of(job_id: str, stage: str) -> list[dict]:
    return [row for row in ledger(job_id) if row["stage"] == stage]


def attempts_charged(record: dict) -> int:
    """The claims charged to a job's restart budget: every claim less the free ones.

    attempt_count grows on every claim, because it is also each claim's fencing
    token (job_repo.claim_fence, P2-T4); a release at shutdown is a free claim
    (recovery_budget.FREE_CLAIM_EVENTS), which is how recovery.py counts the budget.
    """
    from app.db.database import SessionLocal
    from app.features.plan_generation.jobs.recovery_budget import free_claims

    with SessionLocal() as db:
        return record["attempt_count"] - free_claims(db, record["job_id"])


def jobs_for_patient(job_id: str) -> int:
    return _rows(
        "SELECT count(*) AS n FROM plan_generation_jobs WHERE patient_id = "
        "(SELECT patient_id FROM plan_generation_jobs WHERE id = :j)",
        job_id,
    )[0]["n"]


def assert_joined(response: httpx.Response, job_id: str) -> None:
    """C6: a changed request from the same doctor joins the patient's job in flight."""
    body = response.json()
    assert response.status_code == 200 and body["joined"] is True, (response.status_code, body)
    assert body["job_id"] == job_id, body


def assert_pauses_the_gate_database():
    """Admit the exact owned PG capability, without host Docker in the runner.

    PG and runner share an isolated network namespace, with no published port.
    The broker's immutable owner scope, namespace inode and PostgreSQL system
    identifier must match the database this test actually uses before pause.
    """
    if not os.environ.get("UZCURE_GATE_PG_FAULT_CAPABILITY"):
        if os.environ.get("RUN_RELEASE_GATES") == "1":
            pytest.fail("A-DUR-9 release gate requires its declared owned-PG fault capability")
        pytest.skip("A-DUR-9 optional local run has no owned-PG fault broker")
    try:
        from tests.gates._declared_pg_fault_client import load_fault_client
        FaultClient, FaultError = load_fault_client()
    except (ImportError, OSError, ValueError):
        pytest.fail("A-DUR-9 declared fault client is unavailable")
    try:
        client = FaultClient.from_environment()
        [observed_database] = _rows(
            "SELECT system_identifier::text AS system_identifier, current_database() AS database, "
            "host(inet_server_addr()) AS server_address, inet_server_port() AS server_port "
            "FROM pg_control_system()", ""
        )
        proof = client.verify_database(observed_database, os.stat("/proc/self/ns/net").st_ino)
        _evidence("dur9-capability", proof)
        return client
    except (FaultError, OSError, ValueError):
        pytest.fail("A-DUR-9 owned-PG fault capability or connected database identity was refused")


def assert_database_outage_was_observed(server_log: str) -> None:
    """A warm paused connection reaches the bounded poll timeout, not libpq's connect timeout."""
    actual_failure_event = re.compile(
        r"(?:^|\s)(?:plan_job_dispatch_failed cause=database_unreachable(?:\s|$)|"
        r"plan_job_queue_poll_timed_out after \d+(?:\.\d+)?s(?:\s|$))"
    )
    for line in server_log.splitlines():
        message = line
        if line.lstrip().startswith("{"):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict) or record.get("logger") != "app.features.plan_generation.jobs.worker":
                continue
            message = record.get("message")
            if not isinstance(message, str):
                continue
        if actual_failure_event.search(message):
            return
    raise AssertionError("the server observed no database outage during the owned-PG pause")


def _one_patient() -> tuple:
    [doctor] = seed_doctors([(1, 70_001, 1)])
    return doctor, doctor.patient_ids[0]


def _share_patient(doctor, patient_id: int) -> None:
    """Assign one more doctor of the same clinic to the patient."""
    from app.db.database import SessionLocal
    from app.seeds.seed_test_users import _ensure_doctor_patient

    with SessionLocal() as db:
        _ensure_doctor_patient(db, doctor.user_id, patient_id, doctor.clinic_id)
        db.commit()


def test_a_dur_1_a_timeout_ends_the_job_as_a_draft_without_a_second_request(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "timeout", f"timeout:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert_one_failed_request_ends_the_job_as_a_draft("dur1-timeout", job_id, record, AUTHOR, "timeout")


def test_a_dur_1_a_persisting_timeout_is_not_waited_out_and_the_retry_buys_nothing(
    tmp_path: Path,
) -> None:
    """NEVER-FAIL-TRANSIENT (owner 2026-10-04) under the three-call contract
    (2026-10-09). This gate pinned the wait-and-resume policy - a timeout that
    outlasted its technical retry put the job in the visible wait and the next
    attempt bought the author again. Now the one timeout ends the job, not
    failed, as the doctor's draft; nothing failed, so the doctor's Retry is
    refused (409) and buys nothing; the assessment is never bought again."""
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "timeout2", f"timeout:{AUTHOR}:2") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        done = wait_terminal(server.base, doctor, job_id)
        before = footprint(job_id)
        retry = httpx.post(
            f"{server.base}/api/plans/jobs/{job_id}/retry", headers=headers(doctor), timeout=30
        )
        after = footprint(job_id)
    assert_one_failed_request_ends_the_job_as_a_draft("dur1-timeout-persists", job_id, done, AUTHOR, "timeout")
    assert retry.status_code == 409, retry.text  # nothing failed, so nothing to retry
    assert after == before, "the refused retry changed the job"
    assert paid(job_id) == Counter({ASSESS: 1, AUTHOR: 1}), ledger(job_id)


def test_a_dur_2_a_rate_limit_ends_the_job_as_a_draft_without_a_second_request(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "429", f"rate_limit:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert_one_failed_request_ends_the_job_as_a_draft("dur2-429", job_id, record, AUTHOR, "provider_error")
    assert paid(job_id)[ASSESS] == 1, "a 429 replayed the chain (C2)"


def test_a_dur_3_a_server_error_ends_the_job_as_a_draft_without_a_second_request(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "5xx", f"server_error:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert_one_failed_request_ends_the_job_as_a_draft("dur3-5xx", job_id, record, AUTHOR, "provider_error")


def test_a_dur_4_truncated_output_ends_the_job_as_a_draft_without_a_second_request(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "truncated", f"truncated:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert_one_failed_request_ends_the_job_as_a_draft(
        "dur4-truncated", job_id, record, AUTHOR, "truncated", cause="GENERATION_DRAFT_OUTPUT_LIMIT")


def test_a_dur_4_malformed_output_ends_the_job_as_a_draft_without_a_second_request(tmp_path: Path) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "malformed", f"malformed:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    # The refused answer was billed and unused: failed paid work (P1-T3 Step 9).
    assert_one_failed_request_ends_the_job_as_a_draft(
        "dur4-malformed", job_id, record, AUTHOR, "rejected_output",
        cause="GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE")


def test_a_dur_5_a_refresh_mid_run_reads_the_same_job_and_its_phases_never_go_back(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "refresh", f"slow:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        wait_for_stage(server.base, doctor, job_id, AUTHOR)
        reads = [read_job(server.base, doctor, job_id) for _ in range(3)]  # three reloads
        again = submit(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)  # the reloaded page submits again
        edited = submit(server.base, doctor, patient_id, EDITED, "en", label_lines=LABEL_LINES)  # ...after an edit
        done = wait_terminal(server.base, doctor, job_id)
    assert {read["job_id"] for read in reads} == {job_id}
    # C6 under RC-7: the patient decides a join before the request is prepared,
    # so the reloaded page's identical request joins the job, as an edited one does.
    assert_joined(again, job_id)
    assert_joined(edited, job_id)
    assert jobs_for_patient(job_id) == 1
    assert done["status"] == "succeeded"
    assert_fault_free(job_id)
    # C3 phases, checked last so a red run shows every other A-DUR-5 fact held.
    for read in reads:
        assert [phase["id"] for phase in read["phases"]] == [
            "understanding",
            "constructing",
            "verifying",
        ]
    assert reads[0]["phases"][0]["state"] == "done"
    for earlier, later in zip(reads, reads[1:]):
        for before, after in zip(earlier["phases"], later["phases"]):
            assert PHASE_RANK[before["state"]] <= PHASE_RANK[after["state"]], (before, after)


def test_a_dur_6_two_simultaneous_generates_for_one_patient_make_one_job(tmp_path: Path) -> None:
    doctor, other = seed_doctors([(1, 70_001, 1), (1, 70_002, 0)])
    patient_id = doctor.patient_ids[0]
    _share_patient(other, patient_id)
    with (
        fault_server(tmp_path, "a", f"slow:{AUTHOR}:1") as a,
        fault_server(tmp_path, "b", f"slow:{AUTHOR}:1") as b,
    ):
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(lambda s: submit(s.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES), (a, b))
        keyed = submit(a.base, doctor, patient_id, EN, "en", key="gate-dup-1", label_lines=LABEL_LINES)
        keyed_again = submit(b.base, doctor, patient_id, EN, "en", key="gate-dup-1", label_lines=LABEL_LINES)
        edited = submit(b.base, doctor, patient_id, EDITED, "en", label_lines=LABEL_LINES)
        foreign = submit(a.base, other, patient_id, EN, "en", label_lines=LABEL_LINES)
        answered = (first, second, keyed, keyed_again, edited)
        job_ids = {r.json()["job_id"] for r in answered}
        assert len(job_ids) == 1, [r.text for r in answered]
        [job_id] = job_ids
        done = wait_terminal(a.base, doctor, job_id)
    # One of the two simultaneous requests created the job (202); every later one
    # for the same patient by the same doctor joins it (C6, RC-7), keyed or not.
    original, duplicate = sorted((first, second), key=lambda r: r.status_code != 202)
    assert original.status_code == 202, original.text
    assert (original.json()["replayed"], original.json()["joined"]) == (False, False), original.text
    for response in (duplicate, keyed, keyed_again, edited):
        assert_joined(response, job_id)
    # RC-6 (ledger/decisions.md): a colleague assigned to the patient joins the
    # running generation too; there is still one job for the patient.
    assert_joined(foreign, job_id)
    assert jobs_for_patient(job_id) == 1
    assert done["status"] == "succeeded"
    assert_fault_free(job_id)


def assert_lost_dispatch_abandoned_and_never_bought_again(name: str, job_id: str, record: dict) -> dict:
    """An author request lost in flight is never waited out to expiry and never
    bought again. Policy D2/OM-3 ("buy the author once more") is superseded by
    the three-call contract (owner, 2026-10-09): the successor records the lost
    request abandoned with its possible cost, exactly once, and the job ends
    honestly with what it has; nothing is bought twice (NEVER-FAIL c12)."""
    seen = observed(name, job_id, record)
    assert len(seen["abandoned"]) == 1, seen
    assert seen["abandoned"][0]["disposition"] == "abandoned_possibly_billed", seen
    clinical = {stage: n for stage, n in paid(job_id).items() if not stage.endswith("_plan_presentations")}
    assert clinical == {ASSESS: 1, AUTHOR: 1}, seen
    assert record["status"] == "succeeded" and str(record.get("error_code") or "").startswith("GENERATION_DRAFT_"), seen
    assert seen["result"]["phases"] == 0 and seen["result"]["is_actionable"] is False, seen
    assert seen["result"]["delivery"] == "DOCTOR_DRAFT", seen
    return seen


def test_a_dur_7_sigterm_drains_the_running_generation_to_completion_without_a_repurchase(
    tmp_path: Path,
) -> None:
    """RC-1: a deploy's SIGTERM mid-author lets the running generation FINISH.

    It used to cancel the in-flight author call (its answer lost: store=False),
    release the job, and the successor failed it CANDIDATE_DISPATCH_UNRESOLVED;
    the doctor's next Generate then re-bought every completed call. Now the
    stopping process stops claiming, waits for the run up to its generation
    deadline, and exits only after the terminal write: three calls, one worker,
    nothing released, nothing bought twice.
    """
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "a", f"slow:{AUTHOR}:1", fast_leases=True) as a:
        job_id = submit_ok(a.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        running = wait_for_stage(a.base, doctor, job_id, AUTHOR)
        # The signal lands while the author request is in flight: its call row
        # is reserved and unanswered (the slow fault answers 30 s after it).
        in_flight = [row["outcome"] for row in calls_of(job_id, AUTHOR)]
        a.signal(signal.SIGTERM)
        sent = time.monotonic()
        exited = a.proc.wait(timeout=120)
        drained_after = time.monotonic() - sent
        log = a.log_tail(400)
    done = job_row(job_id)
    assert in_flight == ["pending"], in_flight
    assert exited == 0, log
    assert done["status"] == "succeeded", (done, log)
    assert done["worker_id"] is None or done["worker_id"] == running["worker_id"], done
    assert drained_after < 90.0, drained_after
    clinical = {stage: n for stage, n in paid(job_id).items() if not stage.endswith("_plan_presentations")}
    assert clinical == {ASSESS: 1, AUTHOR: 1, "verify_complete_artifact": 1}, ledger(job_id)
    released = _rows(
        "SELECT count(*) AS n FROM plan_generation_events "
        "WHERE job_id = :j AND event_type = 'released_for_shutdown'",
        job_id,
    )[0]["n"]
    assert released == 0, f"{released} shutdown releases; the drain must finish the run"
    assert "Plan job drain: 1 finished, 0 cancelled" in log, log
    assert_fault_free(job_id)


def test_a_dur_8_a_deploy_that_changes_the_policy_never_fails_the_interrupted_job(
    tmp_path: Path,
) -> None:
    """NEVER-FAIL e9 (owner 2026-10-04, decision OM-5) under the three-call
    contract (owner 2026-10-09). The interrupted author dispatch is settled
    (waited out, then recorded once as abandoned, possibly billed) and is never
    bought again: the new build ends the job honestly as the doctor's draft
    with the completed assessment, not failed. Offline counterpart, run on every
    commit: tests/features/plan_generation/jobs/test_a_contract_change_waits_and_resumes.py.
    """
    doctor, patient_id = _one_patient()
    changed = json.loads(policy_bundle_json())
    changed["policy_version"] = f"{changed['policy_version']}-gate-changed"
    with fault_server(tmp_path, "old", f"slow:{AUTHOR}:1", fast_leases=True) as old:
        job_id = submit_ok(old.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        wait_for_stage(old.base, doctor, job_id, AUTHOR)
        new_env = server_env(PLAN_V3_POLICY_BUNDLE=json.dumps(changed))
        # A hard kill mid-author: a SIGTERM now drains the run to completion
        # under the old policy (dur_7), so only a process that dies mid-call
        # leaves an interrupted job for the new build to judge. Killed before
        # the new build boots, so the kill lands inside the 30 s slow author.
        old.stop(signal.SIGKILL)
        with fault_server(tmp_path, "new", fast_leases=True, env=new_env) as new:
            # The in-flight window of the killed author request and the backoff
            # are waited out before the resume: a longer bound than a clean run.
            record = wait_terminal(new.base, doctor, job_id, timeout_s=900.0)
    # The interrupted author was never answered: settled as abandoned, never
    # bought again by the new build. Nothing is bought twice.
    assert_lost_dispatch_abandoned_and_never_bought_again("dur8-policy-change", job_id, record)


def test_a_dur_9_a_twenty_second_database_pause_mid_run_completes_the_job_once(
    tmp_path: Path,
) -> None:
    fault = assert_pauses_the_gate_database()
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "db", f"slow:{AUTHOR}:1", fast_leases=True) as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        wait_for_stage(server.base, doctor, job_id, AUTHOR)
        with fault.paused():
            time.sleep(20)  # heartbeats and the sweep all fail meanwhile; nothing may poll
        _evidence("dur9-released", fault.request("status"))
        record = wait_terminal(server.base, doctor, job_id)
    assert_database_outage_was_observed((tmp_path / "db.log").read_text(encoding="utf-8"))
    assert record["status"] == "succeeded", record
    assert jobs_for_patient(job_id) == 1, "the outage duplicated the job"
    assert paid(job_id)[ASSESS] == 1
    assert_fault_free(job_id)


def test_a_dur_10_a_frozen_worker_that_wakes_after_displacement_writes_nothing(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "zombie", f"slow:{AUTHOR}:1", fast_leases=True) as zombie:
        job_id = submit_ok(zombie.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        wait_for_stage(zombie.base, doctor, job_id, AUTHOR)
        zombie.signal(signal.SIGSTOP)
        with fault_server(tmp_path, "heir", fast_leases=True) as heir:
            done = wait_terminal(heir.base, doctor, job_id, timeout_s=240)
            before = footprint(job_id)
            zombie.signal(signal.SIGCONT)
            time.sleep(15)  # its heartbeat (1 s) and its stalled layer both try to write
            after = footprint(job_id)
            woke = zombie.log_tail(1000)
    assert_lost_dispatch_abandoned_and_never_bought_again("dur10-zombie", job_id, done)
    tried = ("plan_job_heartbeat_lost_ownership", "plan_v2_usage_write_fenced_out")
    assert any(f"{line} job_id={job_id}" in woke for line in tried), (
        "the zombie never woke and tried to write, so its silence proves nothing"
    )
    assert after == before, "a displaced worker wrote after it lost the job (A-DUR-10)"
