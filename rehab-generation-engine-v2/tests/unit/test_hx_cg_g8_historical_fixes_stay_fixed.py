"""Named regressions for the historical fixes of ledger row HX CG G8 (part 2).

Each test fails on its defect (proven by mutation, ledger/resolutions/open47-pg.json) and
passes on HEAD. The other ids of the row have named regressions elsewhere:
CG G8 / H2-1.4 / H2-1.3 / D T-17 in
tests/features/plan_generation/api/test_review_and_terminal_writes_are_fenced.py, H2-2.3 in
tests/migrations/test_v1100_repairs_a_real_invalid_index.py, CG G10 in
tests/unit/test_durable_job_usage.py, F§1 in
tests/features/plan_generation/infrastructure/test_plan_writer_language.py, H1-N9 in
tests/test_rate_limit_retry_provider.py, A C-2 in
tests/unit/test_agentA_clinical_evidence_adjudication.py, RL _operator_free in
tests/unit/test_what_approval_waits_on_the_doctor_can_see.py.
"""
from __future__ import annotations

import asyncio
import json
import typing

import pytest

from app.core.config import Settings
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.llm_functions import FUNCTION_CONTRACTS, LLMFunction
from app.features.plan_generation.application.patient_projection import patient_phase_row
from app.features.plan_generation.infrastructure import openai_provider


# ── H2-5.5: usage rows lost their job id across the executor hop ─────────────


def test_a_usage_row_written_in_the_executor_carries_its_job(monkeypatch):
    """`_record_generation_usage` runs through db_in_thread. run_in_executor does not copy
    contextvars, so the call ledger's job id read as None in the thread and every
    llm_usage_logs row was written job_id NULL (audit H2). db_in_thread copies the context."""
    from app.core.db_thread import db_in_thread
    from app.features.plan_generation.jobs import worker

    written: list[dict] = []
    monkeypatch.setattr(worker, "log_llm_usage", lambda **kwargs: written.append(kwargs))
    totals = {"call_entries": [{"model": "gpt-5.6-terra", "input_tokens": 10, "output_tokens": 5,
                                "latency_ms": 1, "generation_stage": "assess_patient_context",
                                "physical_call_id": 1}]}

    async def run() -> None:
        call_ledger.begin("job-h2-5-5", 1)
        try:
            # A non-Session db skips the claim read; the write path is the real one.
            await db_in_thread(lambda: worker._record_generation_usage(
                object(), 7, 5, 3, totals, success=True))
        finally:
            call_ledger._CONTEXT.set(None)

    asyncio.run(run())
    assert [row["job_id"] for row in written] == ["job-h2-5-5"]
    assert written[0]["attempt_no"] == 1


# ── C-C3(b) / CG G7 / G§2: a routed model costed from the default row ────────


def test_every_model_the_engine_can_route_to_has_its_own_price():
    """The authoring model ran for weeks on _DEFAULT_OPENAI_PRICING with no warning
    (audit G): spend was an estimate nobody knew was one. Every model the router, the
    author trial or the fallback setting can select has an explicit pricing row."""
    trial = [m for m in typing.get_args(Settings.model_fields["OPENAI_REHAB_AUTHOR_MODEL"].annotation) if m]
    models = [*openai_provider.routing_models().values(), *trial,
              Settings.model_fields["OPENAI_GENERATION_MODEL"].default]
    coverage = openai_provider.pricing_coverage(models)
    assert coverage and all(coverage.values()), {m: ok for m, ok in coverage.items() if not ok}


# ── FB regression_criteria: the step-back rule was never written ─────────────


def test_the_phase_row_carries_the_step_back_rule():
    """phase_progression reads rehab_phases.regression_criteria to step a patient back;
    nothing wrote it, so it was NULL for every phase ever delivered."""
    row = patient_phase_row(
        {"phase_name": "Early", "regression_criteria": "Pain above 5/10 for two sessions"},
        phase_number=1,
    )
    assert row["regression_criteria"] == "Pain above 5/10 for two sessions"
    assert patient_phase_row({"phase_name": "Early"}, phase_number=1)["regression_criteria"] is None


# ── E-F11: a Russian case was transliterated before the model read it ────────

RU_CASE = (
    "Пациентка 65 лет, ишемический инсульт три недели назад, живёт в Ғиждувоне; "
    "щадящий режим, ходит с тростью, давление 150/90, принимает аспирин 75 мг."
)


def test_a_russian_case_reaches_call_1_in_its_own_script():
    """routes.py converted a case history Cyrillic->Latin with the Uzbek table whenever the
    output was uz and the text held one Uzbek letter (ў/қ/ғ/ҳ): a Russian case naming one
    Uzbek place reached the model as pseudo-Latin Russian ("щadyaщiy rejim"). The case now
    reaches Call 1 exactly as the doctor wrote it, whatever the output language."""
    from tests.bench import candidate_hooks
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import _pipeline

    seen: dict[str, dict] = {}

    def capture(stage, hook):
        def wrapped(req, value):
            seen[stage] = json.loads(req.user_message or "{}")
            return hook(req, value)
        return wrapped

    hooks = {stage: capture(stage, hook) for stage, hook in candidate_hooks.HOOKS.items()}
    asyncio.run(_pipeline(SchemaDrivenProvider(hooks=hooks)).run(
        case_text=RU_CASE, target_language="uz", source_ids=["case_history"],
        source_texts={"case_history": RU_CASE},
    ))
    assert seen["assess_patient_context"]["case"] == RU_CASE


# ── RL uz-Cyrl warning: safety wording for uz-cyrl came back in Latin ────────


@pytest.mark.parametrize("function", [LLMFunction.ASSESS_PATIENT_CONTEXT])
def test_the_call_that_writes_the_safety_wording_is_told_uz_cyrl_is_cyrillic(function):
    """The assessment writes the acute-review reasons the doctor reads. Its prompt never
    defined the script of "uz-cyrl", so the uz-cyrl warning text arrived in Latin."""
    prompt = FUNCTION_CONTRACTS[function].system_prompt
    assert '"uz-cyrl" is Uzbek in Cyrillic script, "uz" in Latin' in prompt
    assert "all clinician-facing prose uses the target script" in prompt
