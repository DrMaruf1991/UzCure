"""A safety question is Call 1's typed answer, never a word found in its domain (SPEC-X5).

`safety_query_ids` read a keyword regex ("safety"/"stop") over the model's
free-text `domain`, a language lexicon over model text the independence guard
forbids. It now reads only the structured boolean `safety_question` each
evidence question carries.
"""
import pytest
from app.features.plan_generation.application.candidate_pipeline import safety_query_ids


@pytest.mark.parametrize("domain", [
    "exercise safety", "safety_policy", "exercise safety and stop criteria", "STOP-criteria",
    "patient_safety", "stop/criteria", "(safety)", "Safety", "stop", "postoperative spine rehabilitation",
])
def test_a_domain_word_never_makes_a_safety_question(domain):
    assert safety_query_ids({"evidence_queries": [{"query_id": "q", "domain": domain}]}) == set()
    assert safety_query_ids(
        {"evidence_queries": [{"query_id": "q", "domain": domain, "safety_question": False}]}
    ) == set()


@pytest.mark.parametrize("domain", ["gait rehabilitation", "anticoagulation", "", "ходьба"])
def test_the_typed_answer_alone_makes_a_safety_question(domain):
    assert safety_query_ids(
        {"evidence_queries": [{"query_id": "q", "domain": domain, "safety_question": True}]}
    ) == {"q"}


@pytest.mark.parametrize("value", ["true", 1, "yes", None])
def test_only_the_boolean_true_counts(value):
    assert safety_query_ids(
        {"evidence_queries": [{"query_id": "q", "domain": "safety", "safety_question": value}]}
    ) == set()


def test_the_dead_need_kind_branch_is_gone():
    assert safety_query_ids({"evidence_queries": [{
        "query_id": "q", "domain": "postoperative rehabilitation", "need_kind": "safety",
    }]}) == set()


def test_no_query_identity_cannot_create_a_phantom_need():
    assert safety_query_ids({"evidence_queries": [{"domain": "safety", "safety_question": True}]}) == set()


def test_the_wire_asks_every_question_for_its_typed_answer():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )

    item = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["evidence_queries"]["items"]
    assert item["properties"]["safety_question"]["type"] == "boolean"
    # Optional server-side, so a recorded assessment stays valid; the strict wire asks for it.
    assert "safety_question" not in item["required"]
    assert "status REQUIRED and safety_question true; set safety_question false on every" in (
        ASSESS_PATIENT_CONTEXT_PROMPT
    )


def test_the_keyword_regex_is_deleted():
    from app.features.plan_generation.application.pipeline import verify_support

    assert not hasattr(verify_support, "_SAFETY_NEED_LABEL")
