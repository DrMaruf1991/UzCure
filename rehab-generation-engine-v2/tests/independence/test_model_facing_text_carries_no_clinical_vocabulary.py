"""What the engine itself tells the model carries no clinical knowledge (owner's no-hardcoded-clinical-data rule).

The pipeline is run offline end to end under the deployed staging policy bundle (bench doubles: schema-driven
provider, bench registry and evidence; no provider, no network) in all four languages. Every system prompt
and tool schema it sends is recorded and scanned for clinical vocabulary: a disease, drug or emergency term
in engine-authored text is a clinical example or rule written into code. The patient's case and the
registry vocabulary travel in the user message, which is not scanned here.
"""
import asyncio
import json
import re
from pathlib import Path

import pytest

from tests.independence.test_no_hardcoded_clinical_data import DISEASES, DRUGS, EMERGENCY, _hits

POLICY = Path(__file__).resolve().parents[2] / "policy_bundles" / "uzcure-rehab-policy-2026-10-03.staging.json"
# The case is irrelevant to this guard (only engine-authored text is scanned); it carries no clinical term.
NEUTRAL_CASE = " ".join(["The clinician requests a rehabilitation plan for this person."] * 5)
# Words that only ever appear in a clinical example (procedures and findings used as illustrations).
EXAMPLE_TERMS = {"arthroplasty", "copd", "ischemic", "ischaemic", "hemiparesis", "aphasia", "dysphagia", "spasticity"}


def _model_facing_text(language: str) -> str:
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate_hooks import HOOKS
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    sent: list[str] = []

    class Recording(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            sent.append(json.dumps(req.system, ensure_ascii=False))
            sent.append(json.dumps(_authored(req.tool_schema), ensure_ascii=False))
            return await super().call_with_tool(req)

    pipeline = CandidatePipeline(
        llm=Recording(hooks=dict(HOOKS), word="alfa" if language in {"en", "uz"} else "алфа"),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(json.loads(POLICY.read_text(encoding="utf-8"))),
        provider_name="openai",
    )
    outcome = asyncio.run(pipeline.run(case_text=NEUTRAL_CASE, target_language=language, source_ids=["src-1"]))
    # The schema-driven double cannot satisfy the staging contract past Call 1; Call 1's system and schema
    # are scanned here, every stage is scanned by the replay test below when the corpus is present.
    assert "assess_patient_context" in {call.logical_stage for call in outcome.calls}, (
        outcome.disposition, outcome.failure)
    return "\n".join(sent)


def _authored(schema):
    """The schema without enum/const values: those are registry ids and case-derived ids, not engine text."""
    if isinstance(schema, dict):
        return {k: _authored(v) for k, v in schema.items() if k not in ("enum", "const")}
    if isinstance(schema, list):
        return [_authored(v) for v in schema]
    return schema


def _assert_clean(text: str) -> None:
    found = _hits(text, DISEASES | DRUGS | EMERGENCY | EXAMPLE_TERMS)
    where = [text[max(0, m.start() - 160): m.end() + 60] for term in sorted(found)
             for m in [re.search(rf"(?i)(?<![a-z]){re.escape(term)}(?![a-z])", text)] if m]
    assert found == set(), (
        f"clinical vocabulary in engine-authored prompts/schemas: {sorted(found)}\n" + "\n---\n".join(where)
    )


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_call_one_text_names_no_disease_drug_or_emergency(language):
    _assert_clean(_model_facing_text(language))


def test_every_stage_text_names_no_disease_drug_or_emergency_on_recorded_cases():
    """All three calls (and repair/recheck) as v2 builds them, driven by the recorded staging answers."""
    from tests.replay.staging_corpus import RecordedProvider, load_corpus, replay

    jobs = [job for job in load_corpus() if job.job.get("status") == "succeeded"]
    if not jobs:
        pytest.skip("protected staging replay corpus not supplied")
    sent: list[str] = []
    original = RecordedProvider.call_with_tool

    async def recording(self, req):
        sent.append(json.dumps(req.system, ensure_ascii=False))
        sent.append(json.dumps(_authored(req.tool_schema), ensure_ascii=False))
        return await original(self, req)

    RecordedProvider.call_with_tool = recording
    try:
        stages = set()
        for job in jobs:
            stages |= set(replay(job).stages)
    finally:
        RecordedProvider.call_with_tool = original
    assert {"assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"} <= stages
    _assert_clean("\n".join(sent))
