"""Real servers on the gate PostgreSQL, for the release gates (P4-T4, P4-T5, P4-T6).

A gate job is a real generation: uvicorn serving app.main (dispatcher and worker
included), LLM_FIXTURE_MODE answering every stage offline (P1-T11), on the local
PostgreSQL 16 gate container (P4-T3). The HTTP calls are the product's own routes
(C3, C5, C6). C10 is read from the database the servers wrote.
"""

from __future__ import annotations

import math
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from signal import SIGTERM  # Server.signal shadows the module inside the class body
from typing import Any

import httpx
import pytest
from sqlalchemy import text

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "tests" / "integration" / "golden_cases" / "complex_corpus_2026-08"
TERMINAL = {"succeeded", "approved", "rejected", "needs_clinician_input", "failed", "cancelled"}
def _owned_stages() -> frozenset:
    # One definition: every stage the production condition record assigns to a
    # logical call (assess, author, verify, their bounded repair/recheck and gap
    # continuation, and the two presentation operations).
    from app.features.plan_generation.application.generation_condition import STAGE_OWNER

    return frozenset(STAGE_OWNER)


C1_STAGES = _owned_stages()
_DRAFT_POLICY = REPO / "policy_bundles" / "uzcure-rehab-policy-2026-09-05-draft.json"
# The servers sign their evidence ledger and audit chain. A key minted here, once
# per gate process so every server in it agrees, means no real key can ever
# reach a gate server through the inherited environment.
_THROWAWAY_SIGNING_KEY = secrets.token_hex(32)

# An ordinary PostgreSQL leg sets TEST_DATABASE_URL too; only the release runner
# (P4-T1) opts in to starting servers and real jobs.
requires_gate_postgres = pytest.mark.skipif(
    not (os.environ.get("TEST_DATABASE_URL") and os.environ.get("RUN_RELEASE_GATES") == "1"),
    reason="release gate: set TEST_DATABASE_URL and RUN_RELEASE_GATES=1 (P4-T1/P4-T3)",
)


@dataclass(frozen=True)
class Doctor:
    user_id: int
    clinic_id: int
    slug: str
    token: str
    patient_ids: tuple[int, ...]


def policy_bundle_json() -> str:
    """The signed bundle the release ships (UZCURE_GATE_POLICY_FILE, D1).

    ENVIRONMENT=test evaluates it without the approval hash
    (configured_policy.py:28-35); the draft is the default for local dev runs only.
    """
    return Path(os.environ.get("UZCURE_GATE_POLICY_FILE") or _DRAFT_POLICY).read_text(
        encoding="utf-8"
    )


# Provider credentials in app/core/config.py, with the aliases it and the SDKs
# read. None reaches a gate server: fixture mode needs none, so a misconfigured
# run fails closed instead of making a paid call.
PROVIDER_KEYS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GOOGLE_GEMINI_API_KEY",
        "GOOGLE_API_KEY",  # config.py's alias for GOOGLE_GEMINI_API_KEY
        "GEMINI_API_KEY",  # the Gemini SDK's own name
        "NCBI_API_KEY",  # PubMed; the fixture stubs evidence
    }
)


def server_env(**extra: str) -> dict[str, str]:
    database = os.environ["TEST_DATABASE_URL"]
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": database,
            "APP_DATABASE_URL": database,
            "DB_SSLMODE": "disable",
            "ENVIRONMENT": "test",
            "MYREHAB_ENV_FILE": "",
            "MYREHAB_SIGNING_KEY_V1": _THROWAWAY_SIGNING_KEY,
            "LLM_FIXTURE_MODE": "true",
            "PLAN_V3_POLICY_BUNDLE": policy_bundle_json(),
            "SCHEDULER_ENABLED": "false",
            "SEED_TEST_USERS": "false",
            # Two slots per process, one per clinic, so the queue is exercised
            # and one clinic can never hold every slot.
            "PLAN_GENERATION_MAX_INFLIGHT": "2",
            "PLAN_GENERATION_MAX_INFLIGHT_PER_CLINIC": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )
    env.update(extra)
    return {name: value for name, value in env.items() if name not in PROVIDER_KEYS}


def seed_doctors(plan: list[tuple[int, int, int]]) -> list[Doctor]:
    """One verified doctor per (clinic_id, doctor_user_id, patients) entry.

    Each doctor gets `patients` phone-less patients assigned to them and a real
    session token. The exercise registry is provisioned first (the reviewed
    catalogue, as production provisions it; S9c) so plans bind real exercises
    (A-CLIN-2).
    """
    from app.db.database import SessionLocal
    from app.seeds.seed_test_users import (
        _ensure_doctor_patient,
        _ensure_doctor_profile,
        _ensure_membership,
        _ensure_patient,
    )
    from app.scripts.provision_canonical_registry import provision
    from tests.support import ensure_referenced_rows, issue_session_token

    doctors: list[Doctor] = []
    next_patient_user = 90_000
    with SessionLocal() as db:
        provision(db, bootstrap_empty=True)
        db.execute(text("UPDATE exercise_library SET approval_status = 'approved', is_active = TRUE"))
        db.commit()
        for clinic_id, doctor_user_id, patients in plan:
            ensure_referenced_rows(db, clinic_id=clinic_id, user_id=doctor_user_id, role="doctor")
            _ensure_doctor_profile(db, doctor_user_id)
            # A signed-in doctor has chosen a specialty (ADD-SPEC-005); without one
            # the web API holds every request with 428 SPECIALTY_REQUIRED and no gate
            # reaches the generation it measures. Same declaration as the other
            # PostgreSQL journeys (test_journey_doctor_patient).
            from app.models.doctor import Doctor as DoctorProfile

            profile = db.query(DoctorProfile).filter(DoctorProfile.user_id == doctor_user_id).one()
            profile.specialty = "rehabilitation"
            profile.specialty_status = "verified"
            db.flush()
            _ensure_membership(db, doctor_user_id, clinic_id, primary=True)
            patient_ids = []
            for _ in range(patients):
                next_patient_user += 1
                ensure_referenced_rows(db, user_id=next_patient_user, role="patient")
                patient = _ensure_patient(db, next_patient_user, clinic_id)
                _ensure_doctor_patient(db, doctor_user_id, patient.id, clinic_id)
                patient_ids.append(patient.id)
            token = issue_session_token(
                db, user_id=doctor_user_id, role="doctor", clinic_id=clinic_id
            )
            doctors.append(
                Doctor(
                    doctor_user_id, clinic_id, f"test-clinic-{clinic_id}", token, tuple(patient_ids)
                )
            )
        db.commit()
    return doctors


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Server:
    """One process serving app.main on a free localhost port (`uvicorn` or the fault server)."""

    def __init__(
        self, log: Path, *args: str, env: dict[str, str] | None = None, module: str = "uvicorn"
    ) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        target = ["app.main:app"] if module == "uvicorn" else []
        self._cmd = [
            sys.executable,
            "-m",
            module,
            *target,
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            *args,
        ]
        self._env = env or server_env()
        self._log_path = log
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> "Server":
        self._log = self._log_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(
            self._cmd, cwd=REPO, env=self._env, stdout=self._log, stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self.stop()  # already exited: this only closes the log
                raise AssertionError(f"server exited {self.proc.returncode}:\n{self.log_tail()}")
            try:
                if httpx.get(f"{self.base}/health/live", timeout=2).status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        self.stop()
        raise AssertionError(f"server not live after 180 s:\n{self.log_tail()}")

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def signal(self, sig: int) -> None:
        assert self.proc is not None
        self.proc.send_signal(sig)

    def stop(self, sig: int = SIGTERM, timeout: float = 45.0) -> int | None:
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGCONT)  # a frozen process cannot handle SIGTERM
            self.proc.send_signal(sig)
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if not self._log.closed:
            self._log.close()
        return self.proc.returncode

    def log_tail(self, lines: int = 60) -> str:
        text_ = self._log_path.read_text(encoding="utf-8", errors="replace")
        return "\n".join(text_.splitlines()[-lines:])


def headers(doctor: Doctor, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {doctor.token}", "X-Clinic-Slug": doctor.slug, **extra}


def submit(
    base: str,
    doctor: Doctor,
    patient_id: int,
    case_text: str,
    language: str,
    *,
    key: str | None = None,
    label_lines: str | None,
) -> httpx.Response:
    """Submit as a doctor does, including the patient-label decision.

    Every corpus case opens with a patient-label line ("Patient: male, 67 years
    old. Right-handed. Retired schoolteacher."). Since 3 Oct 2026 admission
    refuses it (422 PATIENT_LABEL_AMBIGUOUS) until the doctor decides each line
    by the server's own keys (domain/patient_label_ambiguity.py); the doctor
    then submits again. `label_lines` is that decision: "withhold" (legacy
    compatibility, the content main sent), "release" (the line is confirmed
    identifier-free and sent as written), or None to return the refusal itself.
    There is no default: each caller states which contract its job exercises.
    """
    if label_lines not in {None, "withhold", "release"}:
        raise ValueError(f"label_lines must be None, 'withhold' or 'release', not {label_lines!r}")
    extra = {"Idempotency-Key": key} if key else {}
    body: dict[str, Any] = {
        "patient_id": patient_id,
        "case_history_text": case_text,
        "output_language": language,
    }

    def post() -> httpx.Response:
        return httpx.post(f"{base}/api/plans/jobs", json=body, headers=headers(doctor, **extra), timeout=60)

    response = post()
    if label_lines is None or response.status_code != 422:
        return response
    error = (response.json() or {}).get("error") or {}
    if error.get("code") != "PATIENT_LABEL_AMBIGUOUS":
        return response
    body[f"{label_lines}_ambiguous_label_lines"] = [row["key"] for row in error.get("details") or []]
    # AN IDEMPOTENCY KEY NAMES ONE EXACT PAYLOAD. The decided request is a
    # different payload from the refused one, so it carries its own key, as the
    # composer's does (generationIntentKey hashes the whole payload). Reusing
    # the caller's key for both made a replay's undecided first POST collide
    # with the decided receipt: 409 SUBMISSION_INTENT_CONFLICT (dur_6 probe on
    # the Linux/PostgreSQL gate, 3 Oct 2026).
    if key:
        extra["Idempotency-Key"] = f"{key}+{label_lines}-label-lines"
    return post()


def submit_ok(
    base: str,
    doctor: Doctor,
    patient_id: int,
    case_text: str,
    language: str,
    *,
    key: str | None = None,
    label_lines: str | None,
) -> str:
    response = submit(base, doctor, patient_id, case_text, language, key=key, label_lines=label_lines)
    assert response.status_code == 202, f"{response.status_code} {response.text[:300]}"
    return response.json()["job_id"]


def read_job(base: str, doctor: Doctor, job_id: str) -> dict[str, Any]:
    response = httpx.get(f"{base}/api/plans/jobs/{job_id}", headers=headers(doctor), timeout=30)
    response.raise_for_status()
    return response.json()


def wait_terminal(
    base: str, doctor: Doctor, job_id: str, *, timeout_s: float = 300.0
) -> dict[str, Any]:
    """Poll like the browser: once per poll_after_ms (C3), until a terminal status."""
    deadline = time.monotonic() + timeout_s
    while True:
        record = read_job(base, doctor, job_id)
        if record["status"] in TERMINAL:
            return record
        if time.monotonic() > deadline:
            raise AssertionError(
                f"{job_id} not terminal after {timeout_s:.0f} s: "
                f"{record['status']}/{record.get('progress_step')}"
            )
        time.sleep(float(record.get("poll_after_ms") or 2000) / 1000.0)


def wait_for_stage(
    base: str, doctor: Doctor, job_id: str, stage: str, *, timeout_s: float = 120.0
) -> dict[str, Any]:
    """Return the record once the job is running in `stage` (a layer is in flight)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        record = read_job(base, doctor, job_id)
        if record["status"] == "running" and record["progress_step"] == stage:
            return record
        assert record["status"] not in TERMINAL, (
            f"{job_id} ended before {stage}: {record['status']}"
        )
        time.sleep(0.5)
    raise AssertionError(f"{job_id} never reached {stage}")


def condition(job_id: str) -> dict[str, Any]:
    from app.db.database import SessionLocal
    from app.features.plan_generation.application.generation_condition import generation_condition

    with SessionLocal() as db:
        return generation_condition(db, job_id)


def presentation_rows(job_id: str) -> list[dict[str, Any]]:
    from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGES

    rows = _rows(
        "SELECT stage, prompt_sha, outcome FROM plan_generation_calls "
        "WHERE job_id = :j AND refresh_id IS NULL ORDER BY id",
        job_id,
    )
    return [row for row in rows if row["stage"] in PRESENTATION_STAGES]


def assert_four_current_views(result: dict) -> None:
    """Prove persisted four-language fidelity, independently of call topology."""
    from app.features.plan_generation.application.presentation_authority import active_contract, presentation_blocker
    from app.features.plan_generation.application.plan_presentations import LANGUAGES
    contract = active_contract(result)
    assert contract is not None, "missing canonical English master"
    master, views = contract
    assert set((views.get("presentations") or {})) == set(LANGUAGES), "incomplete language set"
    assert views.get("master_revision") == master.get("revision"), "stale presentation set"
    blocker = presentation_blocker(result)
    assert blocker is None, blocker


def assert_presentation_set(job_id: str) -> int:
    """New generation authors and verifies all four views within its three calls.

    Separate translation/fidelity calls belong only to an explicit later edit
    refresh. Counting obsolete per-locale requests cannot prove fidelity of the
    persisted artifact and would require unauthorized extra generation calls.
    """
    from app.db.database import SessionLocal
    from app.models.plan_generation_job import PlanGenerationJob
    rows = presentation_rows(job_id)
    assert rows == [], ("extra generation presentation dispatch", rows)
    with SessionLocal() as db:
        job = db.get(PlanGenerationJob, job_id)
        assert job is not None
        assert_four_current_views(job.result_json or {})
    return 0


def clinical_calls(found: dict[str, Any], job_id: str) -> int:
    """Physical calls of the clinical stages: the ledger less its presentation operations."""
    return found["llm"]["physical_calls"] - len(presentation_rows(job_id))


def assert_c10_clean(job_id: str, *, min_calls: int = 3) -> dict[str, Any]:
    """C10, and proof it was not vacuous: calls were ledgered, only C1 stages."""
    found = condition(job_id)
    assert found["violations"] == [], f"C10 {job_id}: {found['violations']}"
    assert found["llm"]["physical_calls"] >= min_calls, (
        f"{job_id}: {found['llm']['physical_calls']} ledgered calls; a run that ledgers "
        "nothing satisfies C10 without proving it"
    )
    assert set(found["llm"]["by_stage"]) <= C1_STAGES, found["llm"]["by_stage"]
    assert_presentation_set(job_id)
    return found


def _rows(sql: str, job_id: str) -> list[dict[str, Any]]:
    from app.db.database import engine

    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(text(sql), {"j": job_id})]


def ledger(job_id: str) -> list[dict[str, Any]]:
    """The write-ahead call ledger (plan_generation_calls), every attempt, in order."""
    return _rows(
        "SELECT attempt_no, stage, provider, routing_tier, max_output_tokens, outcome, "
        "started_at, ended_at FROM plan_generation_calls WHERE job_id = :j ORDER BY id",
        job_id,
    )


def job_row(job_id: str) -> dict[str, Any]:
    return _rows(
        "SELECT status, progress_step, worker_id, heartbeat_at, attempt_count, completed_at, "
        "error_code FROM plan_generation_jobs WHERE id = :j",
        job_id,
    )[0]


def footprint(job_id: str) -> dict[str, Any]:
    """Everything a worker could still write for one job."""
    job = _rows(
        "SELECT status, progress_step, worker_id, heartbeat_at, attempt_count, completed_at, "
        "result_json FROM plan_generation_jobs WHERE id = :j",
        job_id,
    )[0]
    counts = {
        table: _rows(f"SELECT count(*) AS n FROM {table} WHERE job_id = :j", job_id)[0]["n"]
        for table in ("plan_generation_calls", "llm_usage_logs", "plan_generation_events")
    }
    return {"job": job, **counts}


def percentile(values: list[float], q: float) -> float:
    """Nearest rank: the smallest value with at least q of the sample at or below it."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]
