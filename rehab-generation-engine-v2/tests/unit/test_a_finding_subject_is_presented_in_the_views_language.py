"""Astra A-03 (staging ru job 695a472f, uz job 91da94ab, 2026-10-16): review
notes quoted `findings[].subject` in English inside the Russian and Uzbek
views, tagged as the reader's language.

A plan-origin subject is the English master leaf at `claim_path`; the view
already holds that leaf's verified translation, so the subject is presented
from the presented body (never translated anew). A subject that is not the
leaf keeps its words and states its language; case/assessment words stay
untagged (their language is not in the record).
"""

from __future__ import annotations

from copy import deepcopy

from app.features.plan_generation.application.presentation_authority import present_finding_subjects

MASTER = {"phases": [{"exercises": [{"notes": "Stop if chest pain appears."}]}],
          "goals": ["Walk 400 m without an aid."]}


def _projected(findings):
    body = deepcopy(MASTER)
    body["phases"][0]["exercises"][0]["notes"] = "Прекратите при появлении боли в груди."
    body["goals"] = ["Пройти 400 м без опоры."]
    return {**body, "findings": findings, "__meta": {}}


def test_a_plan_origin_subject_is_presented_from_the_views_own_leaf():
    projected = _projected([
        {"finding_id": "f1", "code": "X", "claim_path": "phases.0.exercises.0.notes",
         "subject": "Stop if chest pain appears.", "subject_source": "plan"},
        {"finding_id": "f2", "code": "Y", "claim_path": "goals.0",
         "subject": "Walk 400 m without an aid.", "subject_source": "plan"},
    ])
    present_finding_subjects(projected, MASTER, "ru")
    f1, f2 = projected["findings"]
    assert f1["subject"] == "Прекратите при появлении боли в груди." and f1["subject_language"] == "ru"
    assert f2["subject"] == "Пройти 400 м без опоры." and f2["subject_language"] == "ru"


def test_a_subject_that_is_not_the_leaf_keeps_its_english_words_and_says_so():
    projected = _projected([
        {"finding_id": "f3", "code": "X", "claim_path": "phases.0.exercises.0.notes",
         "subject": "chest pain", "subject_source": "plan"},
        {"finding_id": "f4", "code": "X", "claim_path": "", "subject": "Walk 400 m without an aid.", "subject_source": "plan"},
    ])
    present_finding_subjects(projected, MASTER, "uz")
    f3, f4 = projected["findings"]
    assert f3["subject"] == "chest pain" and f3["subject_language"] == "en"
    assert f4["subject"] == "Walk 400 m without an aid." and f4["subject_language"] == "en"


def test_case_and_evidence_subjects_and_the_english_view_are_untouched():
    rows = [
        {"finding_id": "f5", "code": "X", "claim_path": "goals.0", "subject": "Ходит 50 м", "subject_source": "case"},
        {"finding_id": "f6", "code": "X", "claim_path": "goals.0", "subject": "PMID 1", "subject_source": "evidence"},
        "not-a-row",
    ]
    projected = _projected(deepcopy(rows))
    present_finding_subjects(projected, MASTER, "ru")
    assert projected["findings"] == rows
    english = {**deepcopy(MASTER), "findings": [{"finding_id": "f7", "code": "X", "claim_path": "goals.0",
                                                 "subject": "Walk 400 m without an aid.", "subject_source": "plan"}]}
    present_finding_subjects(english, MASTER, "en")
    assert english["findings"][0]["subject"] == "Walk 400 m without an aid."
    assert english["findings"][0]["subject_language"] == "en"
