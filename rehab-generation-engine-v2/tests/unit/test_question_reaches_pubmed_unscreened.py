"""No word list stands between an evidence question and PubMed (owner's no-hardcoded-clinical-data rule).

The retriever used to trim questions with a narrative vocabulary (laterality, chronicity, "history", ...)
and to screen returned titles against a clinical noise list ("postoperative", "acute", "elderly", ...).
Both were clinical knowledge written into code. A question now reaches PubMed in its own words, and its
articles are judged by PubMed's term mapping and by the Call 3 verifier against each passage.
"""
from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as retriever


def test_a_question_reaches_pubmed_in_its_own_words():
    for condition in ("Bilateral knee osteoarthritis", "Chronic left shoulder pain history"):
        term = retriever.build_pubmed_term(EvidenceQuery(condition=condition, domain="exercise"))
        for word in condition.split():
            assert word in term, (word, term)


def test_the_retriever_carries_no_clinical_vocabulary():
    for name in ("_RELEVANCE_NOISE", "_NARRATIVE_STOPWORDS", "evidence_title_matches_query", "normalise_condition"):
        assert not hasattr(retriever, name), name
