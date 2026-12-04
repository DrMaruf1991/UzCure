"""Agent G — tenant isolation and cache keys in the generation pipeline.

The premise the candidate four-stage design inherits: a clinic must never see
another clinic's patient, plan, evidence pack, registry customisation or cached
artifact.

Two questions per read site:
  1. is the clinic predicate IN THE QUERY, or applied earlier in Python?
  2. does every cache key carry a tenant discriminator?

The answers matter more than usual here because the generation worker runs on a
bare `SessionLocal()` with NO RLS clinic context (jobs/worker.py:308, 359, 575,
823), and the shipped Postgres policy is allow-when-unset
(docs/RLS_FAIL_CLOSED_HARDENING.md:11-19). So inside the pipeline the database
enforces nothing: the query predicate is the ONLY isolation there is.

NO network, NO provider, NO live database.
"""

from __future__ import annotations

import inspect
import ast
import pathlib
import re

import pytest

PKG = pathlib.Path(__file__).resolve().parents[2] / "app" / "features" / "plan_generation"


def _src(rel: str) -> str:
    return (PKG / rel).read_text(encoding="utf-8")


# ── 1. the worker runs with NO tenant context on its DB session ───────────


def test_agentG_the_generation_worker_now_binds_its_tenant():
    """FIXED 2026-09-03. This test asserted the defect.

    Nothing in the whole `plan_generation` feature called `set_current_clinic`,
    so `_set_clinic_guc` (db/rls_session.py) took its `clinic_id is None ->
    allow-all` branch and `app.clinic_id` was unset for every query the pipeline
    issued: inside the worker the predicate written into a query was the entire
    tenancy.

    The worker now binds the claimed job's clinic for the duration of the
    generation and releases it afterwards. Under the permissive policy shipping
    today this changes nothing — the per-clinic flag still decides — and it is
    what makes the fail-closed policy actually enforce inside the worker.
    Behaviour is asserted in tests/unit/test_worker_reliability_fixes.py.
    """
    binders = {
        p.relative_to(PKG.parents[2]).as_posix()
        for p in PKG.rglob("*.py")
        for line in p.read_text(encoding="utf-8").splitlines()
        if "set_current_clinic" in line or "set_bypass_rls" in line
    }
    assert binders == {
        "app/features/plan_generation/jobs/worker.py",
        # Same clinic-scoped transaction discipline for the separately durable
        # edited-master refresh; no service-wide bypass is added.
        "app/features/plan_generation/jobs/presentation_refresh.py",
    }, (
        f"the tenant binding moved or spread: {sorted(binders)}"
    )

    worker_src = _src("jobs/worker.py")
    assert "_clinic_token = set_current_clinic(cmd.clinic_id)" in worker_src
    assert "reset_current_clinic(_clinic_token)" in worker_src, (
        "a worker that never releases the context leaks one tenant into the next"
    )


def test_agentG_the_shipped_rls_policy_is_allow_when_unset():
    """Pinned from the project's own proof document, so the premise above is
    sourced rather than assumed."""
    doc = (PKG.parents[2] / "docs" / "RLS_FAIL_CLOSED_HARDENING.md").read_text(
        encoding="utf-8"
    )
    flat = " ".join(doc.split())
    assert "**NOT yet applied**" in flat, "the staged rollout status changed"
    assert "it sees **every clinic**" in flat


def test_agentG_the_rls_listener_returns_early_without_a_clinic():
    """An unset context asserts no clinic: it states only whether it is a
    system session (bypass) or a web one (none), and never by consulting the
    runtime's belief about the policy (DA-5, OM-33; behaviour pinned in
    test_every_session_states_its_tenant_kind_whatever_the_policy.py)."""
    src = (PKG.parents[2] / "app" / "db" / "rls_session.py").read_text(encoding="utf-8")
    start = src.index("if _current_bypass.get() or not web:")
    branch = src[start: src.index("            return", start)]
    assert "app.clinic_id" not in branch
    assert "def _strict_enabled" not in src and "strict_rls_enabled()" not in src


# ── 2. patient reads: predicate at the query, or applied earlier? ──────────


def test_agentG_every_patient_extra_table_now_carries_a_clinic_predicate():
    """FIXED 2026-09-03. This test asserted the defect: 11 reads, 2 scoped.

    Nine of the eleven reads in `_load_extras` filtered on `patient_id` alone,
    justified by the ordering of an earlier call. Ordering is not a predicate:
    it makes each read depend on a previous call having happened with the same
    arguments, and it leaves the query with nothing a row policy can enforce.

    None of those nine tables has a `clinic_id` column, so the predicate is an
    EXISTS against `patients` — the only table in the read set that knows the
    tenant. All eleven now carry it.
    """
    src = _src("infrastructure/patient_repo.py")
    body = src.split("def history_context", 1)[1].split("\n        return _build_clinical_context", 1)[0]
    scoped = len(re.findall(r"in_clinic[,)]", body))
    total_queries = len(re.findall(r"self\._db\.query\(", body))
    # Ten since OM-87 removed the unread patient_medications read (c254378);
    # seven since C5-7: the patient, baseline, allergy and current-lab reads
    # here repeated the snapshot's own and are gone (scoped there, tested in
    # test_patient_context_snapshot).
    assert (total_queries, scoped) == (7, 7), (
        f"{total_queries} history reads, only {scoped} clinic-scoped"
    )
    assert "Patient.clinic_id == clinic_id" in src.split("def _patient_of_clinic", 1)[1]


def test_agentG_ATTACK_a_transferred_patient_still_carries_the_old_clinic_history():
    """PARTIALLY fixed 2026-09-03, and the residue is stated here deliberately.

    Every read now carries a clinic predicate, so a caller that names the wrong
    clinic — or reaches `_load_extras` without the resolution that was supposed
    to precede it — gets nothing. That is the half a repository can close.

    The half it cannot: `patients.clinic_id` is mutable and none of these nine
    tables records the clinic that authored the row, so when a patient moves,
    the EXISTS matches the NEW clinic and clinic B still reads the allergies,
    baseline, labs, daily logs, outcomes, caregiver links, vitals, observations
    and nurse visits clinic A authored — while `patient_medications` and
    `rehab_plans`, which carry their own clinic, go blank at the same boundary.
    An incoherent clinical picture as well as a tenancy leak.

    Closing it needs a `clinic_id` on nine tables and every writer in the
    application populating it, plus a clinical decision about which of a
    transferred patient's records should follow them — allergies arguably must.
    Neither is a change the generation feature can make on its own.
    """
    import app.models  # noqa: F401 - registers every table; never rely on incidental imports
    from app.db.database import Base

    history_tables = [
        "baseline_assessments",
        "patient_allergies",
        "patient_lab_results",
        "outcome_assessments",
        "caregiver_links",
        "patient_vital_signs",
        "caregiver_observations",
        "nurse_visits",
    ]
    without_clinic = [
        name
        for name in history_tables
        if "clinic_id" not in Base.metadata.tables[name].columns
    ]
    # RC-033 (v1217): daily_logs.clinic_id is the patient's clinic at write
    # time (trigger + ORM hook). history_context still scopes it by patient.
    assert "clinic_id" in Base.metadata.tables["daily_logs"].columns
    assert without_clinic == history_tables, (
        "a history table gained a clinic_id: re-audit whether history_context can "
        f"now scope the row itself rather than the patient — {without_clinic}"
    )

    src = _src("infrastructure/patient_repo.py")
    assert "What this does NOT close" in src, (
        "the residual transfer leak must stay stated where the reads are"
    )


def test_agentG_the_patient_entry_point_itself_is_scoped():
    """The one predicate everything else leans on must be present."""
    src = _src("infrastructure/patient_repo.py")
    assert "Patient.id == patient_id, Patient.clinic_id == clinic_id" in src


# ── 3. the exercise registry has no tenant column at all ──────────────────


def test_agentG_the_exercise_registry_is_global_and_the_repo_takes_no_clinic():
    """There is no per-clinic registry customisation today.

    `exercise_library` carries no clinic_id, and none of `pool_for`, `get` or
    `vocabulary` accepts one. Adding clinic-specific registry rows later
    without changing these signatures leaks every clinic's customisation to
    every other clinic, silently and by default.
    """
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
    from app.models.exercise_library import ExerciseLibrary

    assert "clinic_id" not in ExerciseLibrary.__table__.columns
    for name in ("pool_for", "get", "vocabulary"):
        params = inspect.signature(getattr(SqlExerciseRepo, name)).parameters
        assert "clinic_id" not in params, f"{name} unexpectedly takes clinic_id"


def test_agentG_the_ai_suggestion_write_path_does_carry_a_clinic():
    """The one registry-adjacent table that IS tenant-scoped, on write.

    Its one writer is job_repo._append_registry_gaps, inside the job's terminal
    transaction, taking the clinic from the job row (the uncalled
    SqlExerciseRepo.log_ai_suggested copy was removed, ledger C5-7)."""
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_job import AiSuggestedExercise

    assert "clinic_id" in AiSuggestedExercise.__table__.columns
    source = inspect.getsource(job_repo._append_registry_gaps)
    assert "clinic_id=job.clinic_id" in source


# ── 4. caches: does every key carry a tenant discriminator? ───────────────


@pytest.mark.asyncio
async def test_agentG_the_evidence_memo_key_has_no_tenant_and_is_only_safe_when_job_scoped():
    """`PubMedEvidenceRetriever._run_memo` is keyed on the clinical question
    only (evidence_retriever.py:686-692). Sharing ONE retriever across jobs
    therefore serves clinic B the articles fetched for clinic A.

    That is currently prevented by lifetime alone -- `build_evidence_retriever`
    is called once per generation (jobs/worker.py:968) and returns a fresh
    instance. This test proves BOTH halves: the key omits the tenant, and the
    builder does not memoise.
    """
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        PubMedEvidenceRetriever,
        build_evidence_retriever,
    )

    calls: list[str] = []

    class _Shared(PubMedEvidenceRetriever):
        async def _retrieve_for(self, query):  # noqa: ANN001
            calls.append(query.condition)
            return []

    shared = _Shared()
    q = EvidenceQuery(condition="lateral ankle sprain", domain="rehabilitation", intervention="exercise")
    await shared.retrieve(q)
    await shared.retrieve(
        EvidenceQuery(condition="lateral ankle sprain", domain="rehabilitation", intervention="exercise")
    )
    assert calls == ["lateral ankle sprain"], (
        "the second clinic's identical question was served from the first "
        "clinic's memo -- the key carries no tenant discriminator"
    )

    a, b = build_evidence_retriever(None), build_evidence_retriever(None)
    assert a is not b, "the builder memoised; the memo is no longer job-scoped"


def test_agentG_the_provider_chain_and_breakers_are_process_wide_not_per_tenant():
    """`llm_factory._cache['chain']` and `_breakers[<provider>]` are keyed
    without a tenant (llm_factory.py:56-71).

    Not a data leak -- the chain carries no clinic state -- but it IS shared
    fate: one clinic's burst of provider failures opens the breaker for every
    other clinic on the process, and there is no per-tenant quota anywhere to
    stop the burst.
    """
    from app.features.plan_generation.infrastructure import llm_factory

    assert set(llm_factory._cache.keys()) <= {"chain"}
    src = _src("infrastructure/llm_factory.py")
    assert '_cache["chain"] = (time.monotonic(), provider)' in src
    # The per-provider breakers went with the failover chain (LM-23).
    assert "_breakers:" not in src and "RedisCircuitBreaker" not in src


def test_agentG_no_lru_cache_in_the_pipeline_holds_tenant_data():
    """Two process-wide caches exist and neither holds tenant data: the
    settings singleton, and the tiktoken encoder (`_encoder`,
    context_estimator.py:108). A third would need re-auditing."""
    hits = []
    for path in PKG.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
                if name in {"cache", "lru_cache"}:
                    hits.append(f"{path.relative_to(PKG.parents[2]).as_posix()}:{node.name}")
    hits.sort()
    assert hits == [
        "app/features/plan_generation/application/context_estimator.py:_encoder",
        # Reviewed 2026-10-12 (four-language AUTHOR wire): keyed by a plan SCHEMA path
        # (key names and "0" list markers, e.g. ("phases", "0", "goal")), valued by a
        # bool from the entity schema; never a value, tenant or patient datum.
        "app/features/plan_generation/application/plan_presentations.py:_presentable",
        # Reviewed 2026-10-10 (S4, fae4ffc): takes no arguments and holds only the
        # shared openFDA pacing limiter (rate + Redis key), never tenant or patient data.
        "app/features/plan_generation/infrastructure/drug_label_source.py:get_openfda_rate_limiter",
        "app/features/plan_generation/settings.py:get_plan_v2_settings",
    ], f"a new process-wide cache appeared in the pipeline: {hits}"


# ── 5. job rows and plan writes ───────────────────────────────────────────


def test_agentG_every_doctor_facing_job_read_names_both_doctor_and_clinic():
    """`get`, `poll_fingerprint`, `list_for_doctor`, `cancel`, `claim_for_approval`
    and `release_approval_claim` are the tenant-facing entry points."""
    src = _src("infrastructure/job_repo.py")
    for method in (
        "async def get(",
        "async def poll_fingerprint(",
        "async def list_for_doctor(",
        "async def cancel(",
        "async def claim_for_approval(",
        "async def release_approval_claim(",
    ):
        params = src.split(method, 1)[1][:400]
        assert "doctor_id" in params and "clinic_id" in params, method


def test_agentG_the_worker_side_job_writes_are_fenced_on_worker_not_tenant():
    """Deliberate: these run inside the worker, which has no tenant identity.
    They are fenced on worker_id instead, which is the correct control THERE --
    but it means a defect in job_id derivation has no second line of defence."""
    src = _src("infrastructure/job_repo.py")
    for method in ("async def mark_succeeded(", "async def mark_failed(", "async def record_usage("):
        # Sliced at the next method definition, not at a byte count: a docstring
        # that grew pushed the fence out of a fixed 2600-char window and made
        # this read as though the fence had been removed.
        body = src.split(method, 1)[1].split("\n    async def ", 1)[0]
        # The worker fence is claim_fence: worker_id plus the claim's attempt (P2-T4).
        assert "claim_fence(job_id" in body, method
        assert "PlanGenerationJob.id == job_id" in body, method
        # Canonical usage reads are additionally tenant-scoped. That predicate
        # must not be confused with the worker-owned job mutation boundary.
        from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
        parameters = inspect.signature(getattr(SqlJobRepo, method.split()[2].split("(")[0])).parameters
        assert "clinic_id" not in parameters and "doctor_id" not in parameters
    fence = src.split("def claim_fence(", 1)[1].split("\ndef ", 1)[0]
    assert "PlanGenerationJob.worker_id ==" in fence


def test_agentG_the_plan_write_lock_is_per_clinic_and_patient():
    """Two clinics approving concurrently must not serialise on each other, and
    two doctors in ONE clinic on one patient must."""
    src = _src("infrastructure/plan_writer.py")
    assert 'f"plan_current:{clinic_id}:{patient_id}"' in src


def test_agentG_the_job_language_lookup_has_no_clinic_predicate():
    """`_resolve_output_language` (plan_writer.py:522-536) reads
    `plan_generation_jobs` by id alone. Safe only because
    `_resolve_patient_id` (line 508) already asserted the clinic on the SAME
    row a few lines earlier -- ordering, not a predicate."""
    src = _src("infrastructure/plan_writer.py")
    body = src.split("def _resolve_output_language", 1)[1][:900]
    assert "PlanGenerationJob.id == job_id" in body
    assert "clinic_id" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("claim_raises", [False, True])
async def test_refresh_binds_its_clinic_and_restores_context_on_claim_exit(monkeypatch, claim_raises):
    from app.db.rls_session import get_current_clinic, set_current_clinic, reset_current_clinic
    from app.features.plan_generation.jobs import presentation_refresh as worker

    seen = []
    async def transaction(fn):
        seen.append(get_current_clinic())
        if claim_raises:
            raise RuntimeError("mock claim outage")
        return None
    monkeypatch.setattr(worker, "_transaction", transaction)
    token = set_current_clinic(99)
    try:
        assert await worker.run_presentation_refresh("refresh-id", clinic_id=11, policy=None) is False
        assert seen == [11]
        assert get_current_clinic() == 99
    finally:
        reset_current_clinic(token)
