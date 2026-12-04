"""A realigned quotation always comes back as the whole sentence it came from.

LEDGER C3-1 (P1, clinical-meaning inversion). The validator refuses
"Current seizure." against "No current seizure." because case is not folded.
The aligner then searched windows of the quotation's own length and returned
the best one, "current seizure." — a VERBATIM span, so the validator accepted
it on the second pass, and the fact travelled to the author and the verifier
with its negation gone. The string routine re-opened exactly the hole the
case-sensitive comparison had closed.

The root is that an aligned span could start or end inside a source sentence,
so the words it dropped were whatever the similarity score preferred to drop.
The aligner still locates the passage by the same windows and the same floor
and digits guards, then returns the WHOLE SENTENCES around the matched window
(a sentence ends at a line break, or at terminal punctuation followed by
something that is not a lower-case letter). No word the quotation left out of
its sentence is dropped, whichever word carries the meaning. This is
typography, not vocabulary: no word list, in any language, decides anything.
"""

from __future__ import annotations

import asyncio
import json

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
    "No current seizure. Walking with a frame, pain 4/10."
)


def _run_with_fact(extra_fact: dict) -> tuple[object, list[dict]]:
    seen: list[dict] = []

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"].append({**value["facts"][0], **extra_fact})
        return value

    def author(req, value):
        seen.extend(json.loads(req.user_message or "{}").get("accepted_facts") or [])
        return candidate_hooks.author(req, value)

    hooks = {
        **candidate_hooks.HOOKS,
        "assess_patient_context": assess,
        "author_grounded_rehabilitation_plan": author,
    }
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
    return outcome, seen


def test_the_pipeline_never_forwards_a_quote_that_lost_its_negation():
    """THE REPRODUCTION, through the real pipeline: Call 1 quotes the sentence
    without its first word; what reaches Call 2 must not be the negation-free
    span, and the plan is still generated."""
    outcome, forwarded = _run_with_fact({"value": "current seizure", "source_quote": "Current seizure."})
    quotes = [str(fact.get("source_quote") or "") for fact in forwarded]
    assert "current seizure." not in quotes, quotes
    for quote in quotes:
        if "seizure" in quote.lower():
            assert quote == "No current seizure.", quote
    assert outcome.artifact is not None


def test_the_aligner_widens_to_the_whole_sentence_or_refuses():
    assert align_source_quote("Current seizure.", "No current seizure.") == "No current seizure."
    assert align_source_quote("Current seizure.", CASE) == "No current seizure."
    # A postposed qualifier is the same hole from the other side.
    source = "Seizure activity absent today. Walks 60 m."
    assert align_source_quote("seizure activity", source) in (None, "Seizure activity absent today.")
    # A quotation that is part of a longer sentence comes back as the whole
    # sentence, so whatever it left out (here, the negation three words
    # earlier) travels with it.
    long_source = "Seen today. Patient denies any current seizure activity since the admission last week."
    assert (
        align_source_quote("Current seizure activity since the admission", long_source)
        == "Patient denies any current seizure activity since the admission last week."
    )


def test_every_aligned_span_is_whole_sentences_and_passes_the_validator():
    """Only quotations the validator refused reach the aligner; a quotation
    that is already verbatim is the model's own citation and is returned as
    written (the validator is source membership, not entailment)."""
    for quote in ("Current seizure.", "Current seizure", "No current seizures", "no current seizure"):
        assert validate_assessed_fact_source_quotes([{"source_id": "s", "source_quote": quote}], {"s": CASE})
        aligned = align_source_quote(quote, CASE)
        if aligned is None:
            continue
        assert aligned in CASE
        assert not validate_assessed_fact_source_quotes(
            [{"source_id": "s", "source_quote": aligned}], {"s": CASE}
        )
        start = CASE.index(aligned)
        assert start == 0 or CASE[start - 2] in ".!?", aligned


def test_an_abbreviation_does_not_end_the_sentence_before_the_negation():
    """'h.o.' followed by a lower-case word is not a sentence end, so the
    widening walks past it to the negation."""
    source = "No h.o. seizure. Walks 60 m."
    assert align_source_quote("H.o. seizure.", source) in (None, "No h.o. seizure.")
