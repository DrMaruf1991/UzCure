"""HX A#14-15, A§4.3b, F4a, CC (keyword maps): the server adds no search word to a question.

`evidence_retriever._DOMAIN_INTERVENTION` mapped a query's domain label to PubMed terms the
question never contained ("rehabilitation", "diet therapy", "dietary supplement",
"clinical practice guideline", "drug interaction"), and a domain-only exercise query was
searched under PubMedService's "(rehabilitation OR physical therapy)" clause. Hardcoded
clinical search vocabulary chose what literature a patient's question could reach. Every
question is now searched as written: its own condition, intervention and drugs, nothing else.

Runs the real PubMedEvidenceRetriever.retrieve; only the outbound PubMed call is captured.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as er
from tests.fixture_schema import copy_tables, create_tables, sqlite_portable

QUESTION_WORDS = {"qzalpha", "qzbeta", "qzgamma", "qzdelta", "and", "or"}


def _sent(query: EvidenceQuery) -> list[tuple[str, str, dict]]:
    sent: list[tuple[str, str, dict]] = []
    retriever = er.PubMedEvidenceRetriever()

    async def capture(service, condition, intervention, **kwargs):
        sent.append((condition, intervention, kwargs))
        return [], None, False

    retriever._shared_pubmed_search = capture
    asyncio.run(retriever.retrieve(query))
    return sent


@pytest.mark.parametrize("domain", ["exercise", "drug_interaction", "supplement", "diet", "safety_policy"])
@pytest.mark.parametrize("structured", [False, True])
def test_every_word_searched_is_a_word_of_the_question(domain, structured):
    extra = {"query_id": "Q1", "intervention": "qzgamma"} if structured else {}
    query = EvidenceQuery(condition="qzalpha qzbeta", domain=domain, drugs=("qzdelta",), **extra)
    sent = _sent(query)
    assert sent, "the question reached PubMed"
    for condition, intervention, kwargs in sent:
        words = set(re.findall(r"[a-z]+", f"{condition} {intervention}".lower()))
        assert words <= QUESTION_WORDS, f"server-added search words: {sorted(words - QUESTION_WORDS)}"
        assert not kwargs.get("restrict_to_rehab"), "the rehabilitation clause was welded on"


def test_the_engine_carries_no_domain_to_search_term_map():
    assert not hasattr(er, "_DOMAIN_INTERVENTION")


def test_a_short_registry_word_never_matches_inside_a_longer_one():
    """The old pool's 3-character substring floor admitted 'hippocampal' for 'hip' (HX A#14-15).
    v2 matches whole registry tokens only; pinned here beside the keyword-map proof."""
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
    from app.models.exercise_library import ExerciseLibrary
    import sqlalchemy as sa
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_tables(engine, sqlite_portable(copy_tables(sa.MetaData(), ExerciseLibrary)))
    with Session(engine) as db:
        for identifier, condition in (("HIP_ROW", "hip"), ("HIPPO_ROW", "hippocampal_sclerosis")):
            db.add(ExerciseLibrary(exercise_id=identifier, canonical_name=identifier, specialty="neuro",
                                   applicable_conditions=[condition], is_active=True,
                                   approval_status="approved", video_status="unavailable"))
        db.commit()
        pool = asyncio.run(SqlExerciseRepo(db).pool_for(specialties=[], condition_keywords=["hip"], limit=40))
        assert [r.exercise_id for r in pool] == ["HIP_ROW"]
    engine.dispose()
