"""The author request carries every fact, registry value and evidence question once, and nothing that states nothing.

Measured on the 21 recorded staging successes (2026-10-04, replay corpus, medians per job): the author user
message was 90.5k characters; registry_candidates carried 5,625 characters of null/empty fields, and every
accepted fact (522 of 522, all membership-only) carried its quote twice (`source_quote` and `value`, 1,923
characters). The evidence cap chose by publication type and year, discarding PubMed's relevance order
within each question (EV-7).
"""
import asyncio
import json

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.fact_authority import SOURCE_MEMBERSHIP_ONLY, provider_source_facts
from app.features.plan_generation.application.ports import EvidenceArticle, RegistryExercise


# ── facts ──────────────────────────────────────────────────────────────────

def test_a_membership_only_fact_carries_its_quote_once_with_its_id():
    quote = "Walks 40 m indoors with a frame."
    assessment = {"facts": [{"fact_id": "fact-01", "source_id": "case_history", "source_quote": quote,
                             "value": "A paraphrase the assessor wrote.", SOURCE_MEMBERSHIP_ONLY: True}]}
    [fact] = provider_source_facts(assessment)
    assert fact == {"fact_id": "fact-01", "source_id": "case_history", "source_quote": quote,
                    "authority": "source_quote_only"}
    assert json.dumps(fact).count(quote) == 1


def test_an_accepted_structured_record_is_sent_whole():
    record = {"fact_id": "fact-02", "field": "mobility", "value": "Recorded value", "source_quote": "Recorded value",
              "temporality": "current"}
    assert provider_source_facts({"facts": [dict(record, _private="x")]}) == [record]


# ── registry rows ──────────────────────────────────────────────────────────

def _exercise(**over) -> RegistryExercise:
    values = dict(
        exercise_id="REG_1", canonical_name="Reaching practice", display_name_uz=None, display_name_ru=None,
        display_name_en=None, specialty="neuro", body_region="UL", category=None, default_sets="2",
        default_reps=None, contraindications=[], has_verified_video=True, video_url="https://example.invalid/v",
        dosage_ranges={"sets_min": 1, "sets_max": 3, "hold_max": 0, "hold_seconds": None, "rest": ""},
        precautions=[], evidence_source="Registry source", evidence_level="B",
        instructions={"en": "Sit with the arm supported.", "ru": "Сядьте, опираясь рукой."},
        allowed_phases=["chronic"], default_hold=None, progression_criteria=None, supervision_level=None,
        equipment_needed=[], evidence_pmids=[],
    )
    values.update(over)
    return RegistryExercise(**values)


def test_a_registry_row_sends_every_stated_value_and_no_unstated_key():
    row = CandidatePipeline._candidate_row(_exercise(), "ru")
    for unstated in ("contraindications", "precautions", "default_reps", "default_hold", "progression_criteria",
                     "supervision_level", "equipment_needed", "evidence_pmids", "applicable_conditions"):
        assert unstated not in row, unstated
    # Zero is a stated value; null and empty inside the ranges are not.
    assert row["dosage_ranges"] == {"sets_min": 1, "sets_max": 3, "hold_max": 0}
    assert row["default_sets"] == "2" and row["allowed_phases"] == ["chronic"]
    assert row["registry_id"] == "REG_1" and row["name"] == "Reaching practice"
    assert row["evidence_source"] == "Registry source" and row["evidence_level"] == "B"


def test_the_author_still_reads_the_instruction_text_in_the_patients_language():
    """Kept on purpose: for 125 of 840 recorded offered rows it is the only description of the movement."""
    assert CandidatePipeline._candidate_row(_exercise(), "ru")["instructions"] == {"ru": "Сядьте, опираясь рукой."}
    assert CandidatePipeline._candidate_row(_exercise(), "uz")["instructions"] == {"en": "Sit with the arm supported."}


def test_per_need_catalogue_is_lossless_and_does_not_repeat_registry_content():
    needs = [
        {"need_id": "n1", "query": "first need", "origin_ids": ["fact-1"],
         "restrictions": ["Source restriction"], "candidates": [{"exercise_id": "REG_1", "rank": 2}]},
        {"need_id": "n2", "query": "second need", "parent_need_id": "n", "component_id": "c2",
         "candidates": [{"exercise_id": "REG_1", "rank": 4}]},
    ]
    legacy = CandidatePipeline._candidates_by_need_rows(needs, [_exercise()], "ru")
    compact = CandidatePipeline._author_registry_context(needs, [_exercise()], "ru")
    assert len(compact["registry_candidates"]) == 1
    catalogue = {row["registry_id"]: row for row in compact["registry_candidates"]}
    restored = [{**need, "candidates": [{**catalogue[row["registry_id"]], "rank": row["rank"]}
                  for row in need["candidates"]]} for need in compact["registry_candidates_by_need"]]
    assert restored == legacy
    assert all(set(row) == {"registry_id", "rank"} for need in compact["registry_candidates_by_need"] for row in need["candidates"])
    assert "has_video" not in catalogue["REG_1"]
    assert json.dumps(compact, ensure_ascii=False).count("Сядьте, опираясь рукой.") == 1


# ── evidence: the cap follows PubMed's relevance rank within each question ──

def _article(pmid: str, *, strong: bool) -> EvidenceArticle:
    return EvidenceArticle(pmid=pmid, title=f"title {pmid}", journal="", year="2010" if not strong else "2025",
                           url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", passage="passage",
                           is_systematic_review=strong, is_meta_analysis=strong)


class _RankedEvidence:
    """Each question's answer in source rank order; the strongest publication types rank LAST."""

    def __init__(self, answers: dict[str, list[EvidenceArticle]]):
        self.answers = answers

    async def retrieve(self, query):
        return list(self.answers[query.query_id])


def _question(query_id: str) -> dict:
    return {"query_id": query_id, "condition": f"condition {query_id}", "domain": "exercise",
            "intervention": f"intervention {query_id}", "status": "REQUIRED"}


def _retrieve(answers: dict[str, list[EvidenceArticle]]) -> list[str]:
    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._evidence = _RankedEvidence(answers)
    pack = asyncio.run(pipe._retrieve([_question(q) for q in answers]))
    return [article.pmid for article in pack]


def test_the_capped_pack_keeps_each_questions_most_relevant_articles():
    # Three questions, ten ranked articles each; ranks 9 and 10 are systematic reviews.
    answers = {q: [_article(f"{q}{rank:02d}", strong=rank >= 9) for rank in range(1, 11)] for q in ("1", "2", "3")}
    kept = _retrieve(answers)
    assert len(kept) == 12
    # Ranks 1-4 of every question, in the planned question order; no low-ranked review displaces them.
    assert kept == [f"{q}{rank:02d}" for q in ("1", "2", "3") for rank in range(1, 5)]


def test_every_question_keeps_its_top_ranked_article_even_past_the_cap():
    # Fourteen questions (more than the cap of 12): rank 1 of each is kept, rank 2 (the stronger) is not.
    answers = {f"q{index:02d}-": [_article(f"{index:02d}1", strong=False), _article(f"{index:02d}2", strong=True)]
               for index in range(14)}
    kept = _retrieve(answers)
    assert kept == [f"{index:02d}1" for index in range(14)]


def test_an_article_two_questions_returned_occupies_one_slot():
    from app.features.plan_generation.infrastructure.evidence_retriever import select_by_relevance_rank

    first = [_article("A", strong=False), _article("B", strong=False), _article("C", strong=False)]
    second = [_article("A", strong=False), _article("D", strong=False), _article("E", strong=False)]
    assert select_by_relevance_rank([first, second], top_n=3) == ["A", "B", "D"]
    assert select_by_relevance_rank([first, second], top_n=None) == ["A", "B", "D", "C", "E"]
    assert select_by_relevance_rank([first, second], top_n=3) == select_by_relevance_rank([first, second], top_n=3)
    assert select_by_relevance_rank([]) == []
