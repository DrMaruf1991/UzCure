"""Gate 11: real concurrency, two server processes, one PostgreSQL.

S1 one doctor, two patients; S2 three doctors, one clinic; S3 two clinics. All
five jobs are submitted at the same instant, alternating between two uvicorn
processes that share the gate database, with an in-flight limit of 2 per process
and 1 per clinic, so the queue is actually exercised.

Pass (A-LAT-1, A-ISO-3, C10): every job succeeds with a clean condition, queue
wait p95 <= 5 s, clinic B is never starved behind clinic A, and while another
clinic's job waits, clinic A holds no more than its share of the fleet.

The share is work-conserving (engine worker._clinic_share_defers): a slot no
other clinic wants is not left idle. A hard per-clinic cap kept one clinic's
fourth job queued beside free slots until its immutable 240 s deadline expired
it (preview 2026-10-07, job 4afc5a81, queued 153.4 s).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.gates._stack import (
    CORPUS,
    Server,
    _rows,
    assert_c10_clean,
    percentile,
    requires_gate_postgres,
    seed_doctors,
    server_env,
    submit,
    wait_terminal,
)

CLINIC_A, CLINIC_B = 1, 2
# Every corpus case opens with a patient-label line that admission refuses until the
# doctor decides it (tests/gates/_stack.submit). These gates test concurrency and isolation, not source
# preparation, so they take the legacy-compatibility decision: main's content.
LABEL_LINES = "withhold"
LANGUAGE = {70_001: "en", 70_002: "ru", 70_003: "uz", 70_004: "uz-cyrl"}
QUEUE_P95_S = 5.0  # spec A-LAT-1 (P)


def overlap_max(intervals) -> int:
    """The most intervals open at one instant; an end and a start at the same time do not overlap."""
    events = sorted([(start, 1) for start, _ in intervals] + [(end, -1) for _, end in intervals])
    open_now = peak = 0
    for _, delta in events:
        open_now += delta
        peak = max(peak, open_now)
    return peak


def test_overlap_counts_the_most_runs_open_at_one_instant() -> None:
    assert overlap_max([(0, 10), (5, 15), (12, 20)]) == 2
    assert overlap_max([(0, 1), (1, 2)]) == 1  # one ends as the next starts: no overlap
    assert overlap_max([(0, 9), (1, 9), (2, 9)]) == 3


@requires_gate_postgres
def test_three_doctors_two_clinics_and_one_doctors_two_patients_run_clean_and_fair(
    tmp_path: Path,
) -> None:
    doctors = seed_doctors(
        [(CLINIC_A, 70_001, 2), (CLINIC_A, 70_002, 1), (CLINIC_A, 70_003, 1), (CLINIC_B, 70_004, 1)]
    )
    work = [(doctor, patient_id) for doctor in doctors for patient_id in doctor.patient_ids]
    env = server_env()
    with Server(tmp_path / "a.log", env=env) as a, Server(tmp_path / "b.log", env=env) as b:
        servers = (a, b)

        def go(item):
            index, (doctor, patient_id) = item
            language = LANGUAGE[doctor.user_id]
            text = (CORPUS / f"case1.{language}.md").read_text(encoding="utf-8")
            response = submit(
                servers[index % 2].base, doctor, patient_id, text, language, label_lines=LABEL_LINES
            )
            assert response.status_code == 202, response.text
            return doctor, patient_id, response.json()["job_id"]

        with ThreadPoolExecutor(len(work)) as pool:
            submitted = list(pool.map(go, enumerate(work)))
        records = {
            job_id: (doctor, patient_id, wait_terminal(a.base, doctor, job_id))
            for doctor, patient_id, job_id in submitted
        }

    queue, clinic_a_runs, clinic_b_queue = [], [], []
    for job_id, (doctor, patient_id, record) in records.items():
        assert record["status"] == "succeeded", (job_id, record["status"], record.get("error_code"))
        assert record["patient_id"] == patient_id, "a job reports another patient's id"
        found = assert_c10_clean(job_id)
        queue.append(found["timing"]["queue_seconds"])
        if doctor.clinic_id == CLINIC_B:
            clinic_b_queue.append(found["timing"]["queue_seconds"])
        else:
            clinic_a_runs.append(job_id)
    assert percentile(queue, 0.95) <= QUEUE_P95_S, sorted(queue)
    assert max(clinic_b_queue) <= QUEUE_P95_S, "clinic B waited behind clinic A's queue"

    def window(job_id):
        return _rows(
            "SELECT created_at, started_at, completed_at FROM plan_generation_jobs WHERE id = :j", job_id
        )[0]

    spans = [(window(job_id)["started_at"], window(job_id)["completed_at"]) for job_id in clinic_a_runs]
    clinic_b_jobs = [job_id for job_id, (doctor, _, _) in records.items() if doctor.clinic_id == CLINIC_B]
    waits = [(window(job_id)["created_at"], window(job_id)["started_at"]) for job_id in clinic_b_jobs]
    assert waits, "the gate submitted no clinic B job"
    for waited_from, waited_to in waits:
        held = [(max(start, waited_from), min(end, waited_to)) for start, end in spans
                if start < waited_to and end > waited_from]
        assert overlap_max(held) <= 2, "clinic A held more than one slot per process while clinic B waited"
