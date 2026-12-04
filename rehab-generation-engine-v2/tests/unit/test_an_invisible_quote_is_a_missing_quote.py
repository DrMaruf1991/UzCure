"""A quotation made only of invisible characters is a missing quotation.

LEDGER A07-3. `_normalise_quote` folds U+200B to nothing, so a `source_quote`
of one zero-width space passed the `.strip()` emptiness check (Python does not
count format characters as whitespace), normalised to "", and the validator's
`normalized_quote[0]` raised IndexError — after Call 1 had been paid for, with
no outcome and no disclosure.

Root: emptiness was decided on the raw string and indexing on the normalised
one. The validator now decides emptiness on the normalised quotation (the one
it compares), and every Unicode format character (category Cf: zero-width
space/joiners, word joiner, BOM, soft hyphen, direction marks) is folded on
both sides, since none of them is ever a clinical difference.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import (
    align_source_quote,
    validate_assessed_fact_source_quotes,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Walking with a frame, pain 4/10."
)
INVISIBLE = ["​", "​‌", "﻿", "⁠­", " ​ "]


@pytest.mark.parametrize("quote", INVISIBLE, ids=[repr(q) for q in INVISIBLE])
def test_the_validator_reports_it_missing_instead_of_raising(quote):
    issues = validate_assessed_fact_source_quotes(
        [{"source_id": "s", "source_quote": quote}], {"s": CASE}
    )
    assert [row["code"] for row in issues] == ["SOURCE_QUOTE_MISSING"]
    assert align_source_quote(quote, CASE) is None


def test_a_format_character_inside_a_quote_is_not_a_clinical_difference():
    quote = "Walking with⁠ a fr­ame, pain 4/10."
    assert validate_assessed_fact_source_quotes([{"source_id": "s", "source_quote": quote}], {"s": CASE}) == []


def test_the_pipeline_survives_a_zero_width_quote_after_call_one():
    """THE REPRODUCTION, through the real pipeline: one fact quoting U+200B
    must not end the paid run in an exception; the fact is dropped and
    disclosed and the plan is still generated."""

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"].append({**value["facts"][0], "value": "pain", "source_quote": "​"})
        return value

    hooks = {**candidate_hooks.HOOKS, "assess_patient_context": assess}
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=hooks),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(
            case_text=CASE,
            target_language="en",
            source_ids=["case_history"],
            source_texts={"case_history": CASE},
        )
    )
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert any(f.get("kind") == "fact_source_quote_invalid" for f in outcome.findings if isinstance(f, dict))
