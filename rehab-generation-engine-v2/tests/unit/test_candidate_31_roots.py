"""Candidate 31 (2026-10-17): the roots Fable (FABLE-C28-AUDIT) and Astra (ASTRA-C28-SCREENS) proved on
the candidate-28 staging run (API bdd97936, jobs 853398da, 1a956aa8, c7c1decf, 522998e0), each fixed at
its owner and guarded here. Every test states the deployed behaviour it replaces in its name."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ A. adoption is bound to the budget policy
def test_an_answer_bought_below_the_current_base_effort_is_not_adopted(monkeypatch):
    """Jobs c7c1decf/522998e0 adopted the 11:35 jobs' effort-low assessments under a changed effort
    policy: prompt, schema and policy hashes were identical. The effort that bought an answer is part
    of what is adopted; the contract hash stays what the calls send."""
    from dataclasses import replace
    from app.features.plan_generation.application import candidate_budget
    from app.features.plan_generation.infrastructure import candidate_checkpoint as cc

    stage = "assess_patient_context"
    assert candidate_budget._BASE[stage].thinking_effort == "medium"
    assert cc._bought_below_the_current_base_effort(stage, "low") is True
    assert cc._bought_below_the_current_base_effort(stage, "medium") is False
    assert cc._bought_below_the_current_base_effort(stage, "high") is False
    assert cc._bought_below_the_current_base_effort(stage, None, "anthropic") is True, "an unrecorded effort from an effort-capable provider is not this build's answer (Fable F4)"
    assert cc._bought_below_the_current_base_effort(stage, None, "bench") is False, "a provider without effort is not judged by it"
    assert cc._bought_below_the_current_base_effort(stage, None, None) is False
    monkeypatch.setitem(candidate_budget._BASE, stage, replace(candidate_budget._BASE[stage], thinking_effort="low"))
    assert cc._bought_below_the_current_base_effort(stage, "low") is False


# ------------------------------------------------------------------ B. the assessment contract requires what the plan is built from
def test_the_assessment_contract_requires_needs_targeting_and_safety_rows():
    """Job 853398da (schema-guided): every optional key omitted, no registry search, one exercise."""
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA as STORED
    from app.features.plan_generation.application.pipeline.registry_orchestration import assessment_fields_absent_findings
    from jsonschema import Draft202012Validator

    S = assessment_schema(["case_history"])
    for key in ("retrieval_needs", "registry_targeting", "safety_domain_relevance", "evidence_queries"):
        assert key in S["required"], key
    # the stored contract keeps recorded answers valid (checkpoints, adoption); only new answers are held to it
    assert "retrieval_needs" not in STORED["required"]
    silent = {"contract_version": "assess/3", "facts": [], "evidence_queries": []}
    errors = {e.message.split("'")[1] for e in Draft202012Validator(S).iter_errors(silent) if "is a required property" in e.message}
    assert {"retrieval_needs", "registry_targeting", "safety_domain_relevance"} <= errors, errors
    # the recorded note no longer names contract identifiers to the doctor
    finding = assessment_fields_absent_findings(silent)[0]
    assert "subjects" not in finding and "paths" not in finding and set(finding["absent_fields"]) >= {"retrieval_needs"}


# ------------------------------------------------------------------ C. the English reviewed text carries the metric literal its locales carry
def test_the_metric_literal_migration_data_resolves_the_locales_numbers():
    """Job 1a956aa8: ACL_STEP_UP_001 "4 inches" vs "10 см" read as numeric drift and closed every
    non-English presentation of a verified plan. With the English carrying "(10 cm)" every locale's
    literal is one of the English literals, the fidelity verifier is reached, nothing is skipped."""
    from app.features.plan_generation.application.numeric_equivalence import can_resolve_words, same_literal_numbers
    import importlib.util

    data_path = ROOT / "alembic/data/registry_exercise_text_v1226_metric.json"
    raw = data_path.read_bytes()
    spec = importlib.util.spec_from_file_location("v1226", ROOT / "alembic/versions/v1226_metric_literal_in_english_text.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    assert hashlib.sha256(raw).hexdigest() == module.DATA_SHA256
    rows = json.loads(raw)
    assert set(rows) == {"ACL_STEP_UP_001", "HIP_OA_BRIDGE_MARCH_001"}
    for exercise_id, row in rows.items():
        for locale, text in row["locales"].items():
            lang = {"uz-Latn": "uz", "uz-Cyrl": "uz-cyrl"}.get(locale, locale)
            assert not can_resolve_words(row["before"], text, lang), (exercise_id, locale, "the deployed English reads as drift")
            # equal literal sets: no verifier alignment is needed (candidate 32: an English carrying
            # "4 inches (10 cm)" left the dropped 4 unprovable and the bench ru view UNVERIFIED)
            assert same_literal_numbers(row["after"], text, lang), (exercise_id, locale, "the metric English carries the locales' literal")
        assert "inch" not in row["after"] and "inch" in row["before"]


# ------------------------------------------------------------------ D. watchdog truth
def test_w06_on_a_ready_presentation_asks_and_never_blocks():
    """Job 853398da: W-06 BLOCK on "twice" -> "2 раза"/"2 marta" the fidelity gate had judged."""
    from app.features.plan_generation.application.watchdog import ATTENTION, BLOCK, audit

    master = {"phases.0.goal": "Walk twice a day for ten minutes with the stick"}
    body = {"status": "succeeded", "outcome": "completed_four_language", "result": {"case_facts": [], "findings": [], "__meta": {}},
            "generation_completion": {"locale_states": {"ru": "READY"}},
            "timing": {"end_to_end_seconds": 100.0, "slo_objective_seconds": 240, "slo_exceeded": False, "four_language_slo_met": True},
            "stage_timeline": [], "clinical_stages": [], "phases": [{"phase": 1}]}
    report = audit(body, master_texts=master, presentations={"ru": {"phases.0.goal": "Ходить 2 раза в день по десять минут с тростью"}})
    w06 = [v for v in report["verdicts"] if v["check"] == "W-06"]
    assert w06 and all(v["severity"] == ATTENTION for v in w06), w06
    assert not any(v["severity"] == BLOCK for v in w06)


def test_four_language_slo_met_is_false_on_an_incomplete_draft():
    """Job 853398da: timing said four_language_slo_met true on a draft_incomplete record while the
    watchdog's W-11 read the outcome - two definitions on one build."""
    from app.features.plan_generation.application import generation_timing as gt
    import inspect

    src = inspect.getsource(gt)
    assert 'outcome == COMPLETED_FOUR_LANGUAGE' in src.split('"four_language_slo_met"')[1][:400], "met only by the complete outcome"


# ------------------------------------------------------------------ E. the effort bound reads the language ratio
def test_the_effort_bound_scales_the_measured_seconds_by_the_language_ratio():
    """Measured 2026-10-17 (candidate_budget._ASSESS_TIME_RATIO): a medium assessment takes
    93.0 s in English, 122.7 s in Uzbek, 138.0 s in Uzbek Cyrillic. The bound reads the
    measured time ratio, not the prose output ratio (Fable, FABLE-C34-PRE-AUDIT F1)."""
    from app.features.plan_generation.application.candidate_budget import budget_for, stage_deadline
    from tests.unit.test_the_author_effort_is_bounded_by_its_deadline import _signal

    table = {"low": 24.0, "medium": 93.0, "high": 180.0}
    reserve = 300 - stage_deadline("assess_patient_context", remaining_s=300)
    en = budget_for("assess_patient_context", _signal("moderate"), language="en", remaining_job_seconds=reserve + 120, effort_seconds=table)
    uz = budget_for("assess_patient_context", _signal("moderate"), language="uz", remaining_job_seconds=reserve + 120, effort_seconds=table)
    assert en.thinking_effort == "medium" and uz.thinking_effort == "low", (en, uz)
    assert any(d.startswith("effort_capped_by_deadline:medium->low") for d in uz.drivers)
    roomy = budget_for("assess_patient_context", _signal("moderate"), language="uz", remaining_job_seconds=reserve + 160, effort_seconds=table)
    assert roomy.thinking_effort == "medium", "93 x 1.32 x 1.25 = 153.5 s fits 160 s"
    cyr = budget_for("assess_patient_context", _signal("moderate"), language="uz-Cyrl", remaining_job_seconds=reserve + 160, effort_seconds=table)
    assert cyr.thinking_effort == "low", "93 x 1.48 x 1.25 = 172 s does not fit 160 s"
    from app.features.plan_generation.application.candidate_budget import _ASSESS_TIME_RATIO
    assert _ASSESS_TIME_RATIO == {"ru": 1.32, "uz": 1.32, "uz-Cyrl": 1.48, "uz-cyrl": 1.48}


# ------------------------------------------------------------------ F. one way to name a task
def test_the_wire_offers_a_task_only_as_a_retrieval_need():
    """Every current assessment takes per-need retrieval, which never reads
    registry_targeting.functional_targets (sources.py `_registry_candidates`, scope
    "per_need_retrieval"), while the prompt promised the server would match those phrases
    against registry names: a task the model wrote there was lost without a finding."""
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA as STORED
    from app.features.plan_generation.application import llm_functions
    from jsonschema import Draft202012Validator

    wire = assessment_schema(["case_history"])
    assert "functional_targets" not in wire["properties"]["registry_targeting"]["properties"]
    assert "functional_targets" in STORED["properties"]["registry_targeting"]["properties"], "recorded answers stay valid"
    recorded = {"specialties": ["generic"], "body_regions": ["knee"], "functional_targets": ["sit to stand"]}
    assert not list(Draft202012Validator(STORED["properties"]["registry_targeting"]).iter_errors(recorded))
    assert list(Draft202012Validator(wire["properties"]["registry_targeting"]).iter_errors(recorded)), "the wire refuses the retired field"
    import inspect
    prompt = inspect.getsource(llm_functions)
    assert "registry_targeting.functional_targets" not in prompt and "legacy functional_targets brevity rule" not in prompt


# ------------------------------------------------------------------ G. one conditional question per exercise need, on the record
def test_a_bench_run_searches_one_conditional_question_per_exercise_need(monkeypatch):
    """Owner retrieval contract 2026-10-13 (registry_orchestration.conditional_exercise_questions):
    one targeted literature question per exercise need is searched before Author, whether rows
    were offered or not (staging job 1a956aa8: gap:knee_rom, gap:quad_strength, gap:stairs).
    The bench never showed it because its assessment stated no need; now it states one."""
    import asyncio
    from tests.bench import candidate_hooks
    from tests.bench.fixtures import BenchEvidence
    from tests.bench.schema_double import SchemaDrivenProvider
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchExerciseRepo, bench_pool
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    evidence = BenchEvidence()
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)), evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)), policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert outcome.disposition == "PROCEED", outcome.failure
    assert [q.query_id for q in evidence.need_retrievals] == ["gap:need-exercise"]
    assert all(not str(q.query_id).startswith("gap:") for q in evidence.retrievals)
    rows = [r for r in outcome.registry_targeting["conditional_evidence"] if r.get("need_id") == "need-exercise"]
    assert rows and rows[0]["query_id"] == "gap:need-exercise" and rows[0]["source"] == "server_derived"


# ------------------------------------------------------------------ H. no reviewed registry text drifts between English and its locales
def test_no_registry_text_row_drifts_once_the_metric_migrations_apply():
    """Fable F3 (FABLE-C34-PRE-AUDIT): four v1143 rows carried a converted unit only in their locales;
    v1226 and v1227 close them. The guard scans every entry with the engine's own literal rule."""
    from app.features.plan_generation.application.numeric_equivalence import same_literal_numbers

    rows = json.loads((ROOT / "alembic/data/registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    english = {ex: row["instructions"]["en"] for ex, row in rows.items() if isinstance(row.get("instructions"), dict) and "en" in row["instructions"]}
    for name in ("registry_exercise_text_v1226_metric.json", "registry_exercise_text_v1227_metric.json"):
        for ex, patch in json.loads((ROOT / "alembic/data" / name).read_text(encoding="utf-8")).items():
            assert english[ex] == patch["before"], (name, ex, "the migration names the exact v1143 English")
            english[ex] = patch["after"]
    drifting = []
    for ex, en in english.items():
        for loc, text in rows[ex]["instructions"].items():
            if loc == "en" or not isinstance(text, str):
                continue
            lang = {"uz-Latn": "uz", "uz-Cyrl": "uz-cyrl"}.get(loc, loc)
            if not same_literal_numbers(en, text, lang):
                drifting.append((ex, loc))
    assert drifting == [], drifting


# ------------------------------------------------------------------ I. the stage budget reads the case's language
def test_the_stage_budget_reads_the_cases_language_under_the_english_master_contract(monkeypatch):
    """Staging run on 762eccf9 (2026-10-18 01:48 UTC): under the English-master contract the
    budget keyed its measured seconds on the orchestration language "en", so the uz assessment
    was served at medium with English seconds and timed out at 118 s (41,249 output tokens)."""
    import asyncio
    from app.features.plan_generation.application import candidate_pipeline as cp
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.plan_presentations import MASTER_CONTRACT
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    seen = []
    real = cp.budget_for
    def recording(stage, signal, **kwargs):
        seen.append((stage, kwargs.get("language"))); return real(stage, signal, **kwargs)
    monkeypatch.setattr(cp, "budget_for", recording)
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS), word="alfa"), evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)), policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text="Bemor tizza almashtirish operatsiyasidan keyin yurishda qiynaladi.", target_language="uz",
        source_ids=["src-1"], presentation_contract_version=MASTER_CONTRACT,
    ))
    assert outcome.presentation_master is True
    languages = {stage: language for stage, language in seen}
    assert languages.get("assess_patient_context") == "uz", seen
    assert languages.get("author_grounded_rehabilitation_plan") == "uz", seen
