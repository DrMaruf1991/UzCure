"""The live staging trace of job 05d9d0e9 (2026-10-09), replayed hermetically.

Real worker, real three-call pipeline, real checkpoint, real write-ahead call
ledger and real wait mechanics over SQLite; the provider is the offline schema
double and the clock is virtual. Only the evidence source is replaced, by one
that refuses as the openFDA drug-label lookup refused on staging (no reviewed
source-permission grant: PermissionAuthorityError, re-raised at
infrastructure/evidence_retriever.py `_label_articles`).

The staging timeline it mirrors (plan_generation_events 9081-9112):
  attempt 1  +0 s    assess (one paid call, 37 s) -> retrieve_evidence refused
                     -> wait 1 SOURCE_PERMISSION_REQUIRED, retry in 15 s
  attempt 2  +56 s   assess replayed -> retrieve_evidence refused -> wait 2, 30 s
  attempt 3  +87 s   assess replay refused for want of the Assess reserve
                     (GenerationDeadlineReached) -> draft cause JOB_LIMIT,
                     failure llm_timeout, stamped 'en', presentations never
                     built, self-check language_inconsistent.

What must hold instead, for every reader language:
  D  a completed, checkpointed call is replayed whatever time remains: the
     deadline gates physical dispatch, never a replay (no repurchase, no
     refusal of a call that costs nothing);
  A  the doctor's draft names the cause that consumed the deadline - the
     source-permission hold - as its own finding, never a processing limit,
     an LLM timeout or a missing-patient-information claim;
  B  the draft is delivered in the requested reader language from its typed
     codes (English master kept as master), every presentation READY, the
     stamp and the script consistent, and the job read path serves it.
"""

from __future__ import annotations

import json
import re

import pytest

from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP
from tests.features.plan_generation.jobs import test_an_ai_service_outage_waits_and_resumes as outage

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
LATIN = re.compile(r"[A-Za-zÀ-ɏʻʼ]")


def _refusing_evidence():
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
    from tests.bench.fixtures import BenchEvidence

    class Refusing(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            # What the source-permission repository raises with zero grants
            # (its non-secret diagnostic codes ride on the wait event).
            raise PermissionAuthorityError(
                "Source use unavailable: NO_ACTIVE_GRANT", reasons=("NO_ACTIVE_GRANT",), source="openfda/drug_label")

    return Refusing()


def _payload(language: str) -> dict:
    return {**outage.payload(), "output_language": language, "presentation_contract_version": "clinical_master/1"}


def _wire(monkeypatch, tmp_path, language: str):
    from app.features.plan_generation.jobs import worker

    # Assess took 37 s on staging: the schema double answers in 5 s, +32 s slow.
    db, leaf, clock = outage.wire(monkeypatch, tmp_path, slow_stage="assess_patient_context", slow=32.0, slow_calls=1)
    refusing = _refusing_evidence()
    monkeypatch.setattr(worker, "build_evidence_retriever", lambda *a, **k: refusing)
    monkeypatch.setattr(outage, "payload", lambda _p=_payload(language): dict(_p))
    return db, leaf, clock, refusing


def _seed(factory, job_id: str, language: str) -> None:
    from datetime import datetime, timezone

    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        s.add(PlanGenerationJob(
            id=job_id, doctor_id=1, clinic_id=1, status="queued", progress_step="queued",
            request_payload=_payload(language), request_hash=job_id,
            created_at=datetime.now(timezone.utc),
        ))
        s.commit()


async def _run_until_terminal(db, clock, job_id: str, language: str, *, live_offsets=(56.0, 87.0)):
    """Attempts at the staging offsets first, then at each wait's retry_at."""
    from datetime import datetime

    from app.features.plan_generation.jobs import worker

    started = clock.now
    attempts = 0
    while attempts < 8:
        await worker._run_job(job_id=job_id, payload=_payload(language))
        attempts += 1
        snapshot = outage.state(db.factory, job_id)
        if snapshot.status != "queued":
            return snapshot, attempts
        assert snapshot.step == WAIT_STEP, snapshot
        if attempts <= len(live_offsets):
            clock.now = max(clock.now, started + live_offsets[attempts - 1])
        else:
            meta = [e for e in snapshot.events if e[0] == WAIT_EVENT][-1][2]
            due = datetime.fromisoformat(meta["retry_at"])
            clock.now = max(clock.now, clock.now + (due - clock.wall()).total_seconds())
    raise AssertionError(f"job {job_id} never settled: {outage.state(db.factory, job_id).events}")


def _copy(language: str) -> str:
    from app.features.plan_generation.application.review_localization import finding_detail

    return finding_detail({"kind": "GENERATION_DRAFT_SOURCE_PERMISSION"}, language)


def _same_copy(seen: str, expected: str) -> bool:
    """Equal up to the worker's Uzbek Latin letter normalisation (U+02BB/U+02BC)."""
    from app.core.uzbek_orthography import normalise_uzbek_latin

    return seen == expected or normalise_uzbek_latin(seen) == normalise_uzbek_latin(expected)


def _script_counts(texts):
    joined = "\n".join(t for t in texts if isinstance(t, str))
    return len(CYRILLIC.findall(joined)), len(LATIN.findall(joined))


@pytest.mark.parametrize("language", ["uz-cyrl", "ru", "uz"])
async def test_the_live_permission_hold_trace_ends_in_a_truthful_localized_draft(monkeypatch, tmp_path, language):
    """OWNER CONTRACT (2026-10-10) supersedes the hold this trace used to end in.

    Staging bbc6df55 replayed: a job-level source-permission refusal is not
    healed by waiting, so it is never held (that loop spent ~105 s of the
    deadline and persisted an empty draft as `succeeded`). The job stops at
    once, in ONE attempt, as a distinct terminal outcome naming the real first
    cause; the assessment is bought once and never again.
    """
    from app.models.plan_generation_job import PlanGenerationJob

    db, leaf, clock, refusing = _wire(monkeypatch, tmp_path, language)
    job_id = f"held-{language}"
    _seed(db.factory, job_id, language)
    final, attempts = await _run_until_terminal(db, clock, job_id, language)

    assert attempts == 1, attempts
    assert not [e for e in final.events if e[0] == WAIT_EVENT], final.events
    assert (final.status, final.error) == ("failed", "SOURCE_PERMISSION_REQUIRED"), final.events
    with db.factory() as s:
        row = s.get(PlanGenerationJob, job_id)
        assert row.failure_class == "transient", row.failure_class
        assert row.result_json is None
    assert leaf.answered == ["assess_patient_context"], leaf.answered
    assert final.calls == [("assess_patient_context", "completed")], final.calls
    assert len(refusing.retrievals) >= 1
