"""Gate 12: every fault of spec §3.3, one test per row.

Each fault is injected at the provider boundary of a real server
(tests/gates/_fault_server.py) or at the process / database level. After the
fault clears the job ends truthfully, completes with at most one extra physical
call per injected fault, and re-pays no completed layer (spec §3.3 preamble).
The call count is asserted exactly: FAULT_FREE_CALLS plus one per fault.
"""

from __future__ import annotations

import json
import os
import signal
import shutil
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from tests.gates._stack import (
    C1_STAGES,
    CORPUS,
    TERMINAL,
    Server,
    _rows,
    assert_c10_clean,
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
EN = (CORPUS / "case1.en.md").read_text(encoding="utf-8")
# Every corpus case opens with a patient-label line that admission refuses until the
# doctor decides it (tests/gates/_stack.submit). These gates test recovery and fencing, not source
# preparation, so they take the legacy-compatibility decision: main's content.
LABEL_LINES = "withhold"
EDITED = EN + "\n\nNote added after the page reloaded."  # the same doctor's changed request
PG_CONTAINER = os.environ.get("UZCURE_GATE_PG_CONTAINER", "uzcure-gate-pg")
PHASE_RANK = {"pending": 0, "active": 1, "done": 2, "failed": 2, "skipped": 2}
# Fixture calls cost $0 (generation_condition's PAID WASTE check renders the sum).
FAILED_ONE = "failed_paid_calls:1:$0.0000"
RETRY_ONE = "technical_retry:1"  # P1-T2
# One physical call per layer (assess, author, verify); offline, no repair is needed.
FAULT_FREE_CALLS = 3


def reclaimed_by(*worker_ids: str) -> str:
    """The lineage fact a release-and-reclaim leaves (generation_condition, OWNERSHIP AND LINEAGE)."""
    return "multiple_workers:" + ",".join(sorted(worker_ids))


def assert_violations(job_id: str, expected: set[str], *, calls: int) -> dict:
    """Refined C10 for a fault scenario: exactly what the injected fault must leave, nothing
    else, in exactly `calls` physical calls (spec §3.3: one extra per injected fault)."""
    found = condition(job_id)
    assert sorted(found["violations"]) == sorted(expected), (
        f"C10 {job_id}: {found['violations']} != {sorted(expected)}"
    )
    assert found["llm"]["physical_calls"] == calls, found["llm"]
    assert set(found["llm"]["by_stage"]) <= C1_STAGES, found["llm"]["by_stage"]
    return found


def assert_fault_free(job_id: str) -> None:
    """C10 clean, and no fault means no extra physical call (spec §3.3)."""
    found = assert_c10_clean(job_id)
    assert found["llm"]["physical_calls"] == FAULT_FREE_CALLS, found["llm"]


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


def assert_replayed(response: httpx.Response, job_id: str) -> None:
    """C6: a duplicate identical to the in-flight request gets the original answer, replayed."""
    body = response.json()
    assert response.status_code == 202 and body["replayed"] is True and body["joined"] is False, (
        response.status_code,
        body,
    )
    assert body["job_id"] == job_id, body


def assert_joined(response: httpx.Response, job_id: str) -> None:
    """C6: a changed request from the same doctor joins the patient's job in flight."""
    body = response.json()
    assert response.status_code == 200 and body["joined"] is True, (response.status_code, body)
    assert body["job_id"] == job_id, body


def assert_pauses_the_gate_database() -> None:
    """PG_CONTAINER must publish TEST_DATABASE_URL's port, or A-DUR-9 pauses another database."""
    if shutil.which("docker") is None:
        # A-DUR-9 pauses the gate database through the docker CLI. An isolated
        # gate (no docker socket, no network) cannot, and must not be handed
        # host container control to try: the pause is not run, and says so.
        pytest.skip("A-DUR-9 needs the docker CLI to pause the gate database; none in this environment")
    published = subprocess.run(
        ["docker", "port", PG_CONTAINER, "5432/tcp"], capture_output=True, text=True, check=True
    ).stdout.split()
    port = urlsplit(os.environ["TEST_DATABASE_URL"]).port  # the port only; never the URL
    assert any(p.rsplit(":", 1)[-1] == str(port) for p in published), (
        f"{PG_CONTAINER} publishes {published}, not the gate database's port {port}; "
        "set UZCURE_GATE_PG_CONTAINER to the container that serves TEST_DATABASE_URL"
    )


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


def test_a_dur_1_a_timeout_is_retried_once_on_the_same_tier_and_the_job_completes(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "timeout", f"timeout:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert record["status"] == "succeeded", record
    author = calls_of(job_id, AUTHOR)
    assert [row["outcome"] for row in author] == ["timeout", "completed"]
    assert len({row["routing_tier"] for row in author}) == 1, "a retry never changes tier (C2)"
    assert paid(job_id)[ASSESS] == 1
    assert_violations(job_id, {FAILED_ONE, RETRY_ONE}, calls=FAULT_FREE_CALLS + 1)


def test_a_dur_1_a_timeout_that_persists_fails_retryable_and_a_retry_resumes_from_the_checkpoint(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "timeout2", f"timeout:{AUTHOR}:2") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        failed = wait_terminal(server.base, doctor, job_id)
        assert failed["status"] == "failed", failed
        assert failed["outcome_kind"] == "technical" and failed["retryable"] is True, failed
        retry = httpx.post(
            f"{server.base}/api/plans/jobs/{job_id}/retry", headers=headers(doctor), timeout=30
        )
        assert retry.status_code == 202 and retry.json()["job_id"] == job_id, retry.text
        done = wait_terminal(server.base, doctor, job_id)
    assert done["status"] == "succeeded", done
    calls = paid(job_id)
    assert calls[ASSESS] == 1, "the retry re-paid the assessment (C5)"
    assert calls[AUTHOR] == 3, "the retry re-dispatched more than the failed layer"
    # C10 checks each episode on its own (P2-T5): the doctor's retry opens a
    # second one, so the first episode's retry counts once and the fresh
    # dispatch after the retry is none. Failed paid calls stay whole-job.
    assert_violations(
        job_id, {"failed_paid_calls:2:$0.0000", RETRY_ONE}, calls=FAULT_FREE_CALLS + 2
    )


def test_a_dur_2_a_rate_limit_waits_out_retry_after_on_the_failed_leg_only(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "429", f"rate_limit:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert record["status"] == "succeeded", record
    assert paid(job_id)[ASSESS] == 1, "a 429 replayed the chain (C2)"
    author = calls_of(job_id, AUTHOR)
    assert [row["outcome"] for row in author] == ["provider_error", "completed"]
    waited = (author[1]["started_at"] - author[0]["ended_at"]).total_seconds()
    assert waited >= 1.0, f"Retry-After: 1 not honoured; retried after {waited:.2f} s"
    assert_violations(job_id, {FAILED_ONE, RETRY_ONE}, calls=FAULT_FREE_CALLS + 1)


def test_a_dur_3_a_server_error_gets_one_retry_on_the_same_provider_and_tier(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "5xx", f"server_error:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert record["status"] == "succeeded", record
    author = calls_of(job_id, AUTHOR)
    assert [row["outcome"] for row in author] == ["provider_error", "completed"]
    assert len({(row["provider"], row["routing_tier"]) for row in author}) == 1
    assert_violations(job_id, {FAILED_ONE, RETRY_ONE}, calls=FAULT_FREE_CALLS + 1)


def test_a_dur_4_truncated_output_gets_one_schema_forced_retry_with_a_larger_ceiling(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "truncated", f"truncated:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert record["status"] == "succeeded", record
    first, second = calls_of(job_id, AUTHOR)
    assert (first["outcome"], second["outcome"]) == ("truncated", "completed")
    assert second["routing_tier"] == first["routing_tier"]
    assert second["max_output_tokens"] > first["max_output_tokens"]
    assert_violations(job_id, {FAILED_ONE, RETRY_ONE}, calls=FAULT_FREE_CALLS + 1)


def test_a_dur_4_malformed_output_gets_one_retry_on_the_same_tier(tmp_path: Path) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "malformed", f"malformed:{AUTHOR}:1") as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        record = wait_terminal(server.base, doctor, job_id)
    assert record["status"] == "succeeded", record
    author = calls_of(job_id, AUTHOR)
    # The refused answer was billed and unused: failed paid work (P1-T3 Step 9).
    assert [row["outcome"] for row in author] == ["rejected_output", "completed"]
    assert author[0]["routing_tier"] == author[1]["routing_tier"]
    assert_violations(job_id, {FAILED_ONE, RETRY_ONE}, calls=FAULT_FREE_CALLS + 1)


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
    assert_replayed(again, job_id)  # C6
    assert_joined(edited, job_id)  # C6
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
    # One of the two simultaneous requests created the job; the other is its duplicate.
    original, duplicate = sorted((first, second), key=lambda r: r.json()["replayed"])
    assert original.status_code == 202, original.text
    assert (original.json()["replayed"], original.json()["joined"]) == (False, False), original.text
    for response in (duplicate, keyed, keyed_again):
        assert_replayed(response, job_id)
    assert_joined(edited, job_id)
    assert foreign.status_code == 409, foreign.text
    assert foreign.json()["error"]["code"] == "PATIENT_GENERATION_IN_PROGRESS", foreign.text
    assert jobs_for_patient(job_id) == 1
    assert done["status"] == "succeeded"
    assert_fault_free(job_id)


def assert_unsettled_call_is_not_rebought(job_id: str, record: dict) -> None:
    """An interrupted provider call has no proved outcome, so cannot be retried.

    Matches the real-process uncertainty gate: claiming the job transfers
    ownership, not permission to pay for an unresolved request a second time.
    """
    assert record["status"] == "failed", record
    assert record["retryable"] is False, record
    recovery = record["condition"]["dispatch_recovery"]
    assert recovery["state"] == "unresolved", record
    assert recovery["checkpoint_pending_calls"] == 1, record
    assert paid(job_id) == {ASSESS: 1, AUTHOR: 1}, ledger(job_id)
    assert record.get("plan_id") is None, record


def test_a_dur_7_sigterm_releases_ownership_without_rebuying_the_unsettled_call(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    with fault_server(tmp_path, "a", f"slow:{AUTHOR}:1", fast_leases=True) as a:
        job_id = submit_ok(a.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        running = wait_for_stage(a.base, doctor, job_id, AUTHOR)
        charged = attempts_charged(running)
        with fault_server(tmp_path, "b", fast_leases=True) as b:
            # Not stop(): it waits for `a` to exit, and the bound runs from the signal.
            # The `with a` exit reaps the process.
            a.signal(signal.SIGTERM)
            sent = time.monotonic()
            row = job_row(job_id)
            while row["status"] not in TERMINAL and row["worker_id"] in (
                None,
                running["worker_id"],
            ):
                assert time.monotonic() - sent <= 10.0, f"not re-claimed within 10 s: {row}"
                time.sleep(0.25)
                row = job_row(job_id)
            reclaimed_after = time.monotonic() - sent
            assert reclaimed_after <= 10.0, f"re-claimed {reclaimed_after:.1f} s after SIGTERM"
            done = wait_terminal(b.base, doctor, job_id)
    assert_unsettled_call_is_not_rebought(job_id, done)
    assert done["error_code"] == "CANDIDATE_DISPATCH_UNRESOLVED", done
    assert paid(job_id)[ASSESS] == 1, "the resume re-paid the assessment"
    released = _rows(
        "SELECT count(*) AS n FROM plan_generation_events "
        "WHERE job_id = :j AND event_type = 'released_for_shutdown'",
        job_id,
    )[0]["n"]
    assert released == 1, f"{released} shutdown releases; the SIGTERM must release it once"
    # Not raw attempt_count: P2-T4 made it the per-claim fence token, so every claim bumps it.
    assert attempts_charged(done) == charged, "the release consumed an attempt"
    assert_violations(
        job_id,
        {FAILED_ONE, reclaimed_by(running["worker_id"], done["worker_id"])},
        calls=2,
    )


def test_a_dur_8_a_deploy_that_changes_the_policy_fails_the_interrupted_job_truthfully(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    changed = json.loads(policy_bundle_json())
    changed["policy_version"] = f"{changed['policy_version']}-gate-changed"
    with fault_server(tmp_path, "old", f"slow:{AUTHOR}:1", fast_leases=True) as old:
        job_id = submit_ok(old.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        running = wait_for_stage(old.base, doctor, job_id, AUTHOR)
        new_env = server_env(PLAN_V3_POLICY_BUNDLE=json.dumps(changed))
        with fault_server(tmp_path, "new", fast_leases=True, env=new_env) as new:
            old.stop(signal.SIGTERM)
            record = wait_terminal(new.base, doctor, job_id)
    assert record["status"] == "failed", record
    assert record["outcome_kind"] == "technical"
    assert record["error_code"] == "CONTRACT_CHANGED"
    # A changed contract can be retried once its calls have settled (covered
    # by test_retry_route). Here the interrupted author is still unresolved;
    # discarding that checkpoint would erase the duplicate-spend barrier.
    assert_unsettled_call_is_not_rebought(job_id, record)
    # Assessment completed, authoring was interrupted, nothing ran after: two calls.
    assert_violations(
        job_id,
        {FAILED_ONE, reclaimed_by(running["worker_id"], record["worker_id"])},
        calls=2,
    )


def test_a_dur_9_a_twenty_second_database_pause_mid_run_completes_the_job_once(
    tmp_path: Path,
) -> None:
    doctor, patient_id = _one_patient()
    assert_pauses_the_gate_database()
    with fault_server(tmp_path, "db", f"slow:{AUTHOR}:1", fast_leases=True) as server:
        job_id = submit_ok(server.base, doctor, patient_id, EN, "en", label_lines=LABEL_LINES)
        wait_for_stage(server.base, doctor, job_id, AUTHOR)
        subprocess.run(["docker", "pause", PG_CONTAINER], check=True)
        try:
            time.sleep(20)  # heartbeats and the sweep all fail meanwhile; nothing may poll
        finally:
            subprocess.run(["docker", "unpause", PG_CONTAINER], check=True)
        record = wait_terminal(server.base, doctor, job_id)
    assert "database_unreachable" in (tmp_path / "db.log").read_text(encoding="utf-8"), (
        "the server never saw its database go away: the pause hit another database"
    )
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
        running = wait_for_stage(zombie.base, doctor, job_id, AUTHOR)
        zombie.signal(signal.SIGSTOP)
        with fault_server(tmp_path, "heir", fast_leases=True) as heir:
            done = wait_terminal(heir.base, doctor, job_id, timeout_s=180)
            before = footprint(job_id)
            zombie.signal(signal.SIGCONT)
            time.sleep(15)  # its heartbeat (1 s) and its stalled layer both try to write
            after = footprint(job_id)
            woke = zombie.log_tail(1000)
    assert_unsettled_call_is_not_rebought(job_id, done)
    assert done["error_code"] == "CANDIDATE_DISPATCH_UNRESOLVED", done
    tried = ("plan_job_heartbeat_lost_ownership", "plan_v2_usage_write_fenced_out")
    assert any(f"{line} job_id={job_id}" in woke for line in tried), (
        "the zombie never woke and tried to write, so its silence proves nothing"
    )
    assert after == before, "a displaced worker wrote after it lost the job (A-DUR-10)"
    assert_violations(
        job_id,
        {FAILED_ONE, reclaimed_by(running["worker_id"], done["worker_id"])},
        calls=2,
    )
