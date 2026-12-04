"""Evidence retrieval must query a TERM, not a clinical narrative.

`condition` reaching the retriever is `patient.diagnosis` — unconstrained free
text, max_length=500 — or, when that is empty, the entire case history. PubMed
free-text search ANDs every token inside the `(condition)` group, so a narrative
can only narrow toward zero.

Measured against live NCBI, 5 realistic narratives across 5 specialties, same
query template, same day:

    narrative (150-243 chars)  ->    0 hits, every one
    clinical term              ->  169-952 hits

This is the whole class, not one unlucky query. In production it meant
`v4_evidence_reranked merged=0 kept=0` on 122 consecutive generations, which in
turn meant RETRIEVED_EVIDENCE never entered the prompt and every invented
exercise shipped ungrounded.

The normalisation under test is STRUCTURAL and holds no clinical knowledge — it
cannot name a disease, drug or body region, and must not learn to. A
keyword->condition table here would be a hardcoded disease-specific rule, which
the charter forbids.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.infrastructure.evidence_retriever import (
    condition_candidates,
    normalise_condition,
)

# The five narratives whose live behaviour is quoted above.
NARRATIVES = {
    "stroke": (
        "Ischemic stroke (L MCA) 6 weeks post-onset with right hemiparesis and Broca "
        "aphasia. Comorbid: type 2 diabetes on metformin+glimepiride, hypertension on "
        "lisinopril, atrial fibrillation on warfarin, stage 3a CKD (eGFR 52), obesity BMI 34."
    ),
    "heart_failure": (
        "HFrEF EF 28% post-anterior STEMI with PCI 4 weeks ago, NYHA III. Comorbid: CKD "
        "stage 4 (eGFR 24), anemia Hb 9.1, type 2 diabetes on insulin."
    ),
    "sci": (
        "Traumatic incomplete SCI C6 ASIA D, 10 weeks post-injury. Neurogenic bladder on "
        "intermittent catheterization, autonomic dysreflexia episodes."
    ),
    "knee_oa": (
        "Bilateral knee osteoarthritis Kellgren-Lawrence grade 3, 8 months of mechanical "
        "pain (VAS 6/10), BMI 32, quadriceps atrophy."
    ),
    "copd": (
        "COPD GOLD III, FEV1 42% predicted, mMRC 3, two exacerbations in 12 months, on "
        "tiotropium and salbutamol."
    ),
}


# ── the defect, as a class ──────────────────────────────────────────────────
@pytest.mark.parametrize("key", sorted(NARRATIVES))
def test_narrative_is_reduced_to_a_bounded_term(key):
    """Every realistic narrative must come out short enough to match anything."""
    out = normalise_condition(NARRATIVES[key])
    assert out, "normalisation must not empty a real diagnosis"
    assert len(out.split()) <= 4, f"{out!r} still too many ANDed terms"
    assert len(out) < 60, f"{out!r} still narrative-length"


@pytest.mark.parametrize("key", sorted(NARRATIVES))
def test_no_digit_bearing_tokens_survive(key):
    """Doses, grades, scores, percentages and stages are never indexed concepts,
    and each one ANDed into the query removes results."""
    out = normalise_condition(NARRATIVES[key])
    assert not any(ch.isdigit() for ch in out), f"{out!r} retains a numeric token"


@pytest.mark.parametrize("key", sorted(NARRATIVES))
def test_brackets_are_removed(key):
    """Unbalanced brackets — '(eGFR 24)' inside the query's own '(...)' — corrupt
    the PubMed query grammar independently of length."""
    out = normalise_condition(NARRATIVES[key])
    for ch in "()[]":
        assert ch not in out, f"{out!r} retains bracket {ch!r}"


def test_leading_diagnosis_is_preserved_not_discarded():
    """Reduction must keep the PRIMARY diagnosis, not an arbitrary fragment."""
    assert normalise_condition(NARRATIVES["stroke"]).lower().startswith("ischemic stroke")
    assert "osteoarthritis" in normalise_condition(NARRATIVES["knee_oa"]).lower()


# ── progressive relaxation ──────────────────────────────────────────────────
@pytest.mark.parametrize("key", sorted(NARRATIVES))
def test_candidates_are_ordered_most_specific_first(key):
    cands = condition_candidates(NARRATIVES[key])
    assert cands, "must produce at least one candidate"
    lengths = [len(c.split()) for c in cands]
    assert lengths == sorted(lengths, reverse=True), f"{cands} not most-specific-first"


@pytest.mark.parametrize("key", sorted(NARRATIVES))
def test_relaxation_never_reaches_a_single_token(key):
    """Measured live: 'Traumatic incomplete SCI' returns 1 article, 'Traumatic'
    alone returns 155 — of general trauma rehabilitation, not spinal cord injury.
    Abundant-but-irrelevant evidence is worse than thin-but-topical, because the
    plan is grounded in whatever comes back."""
    for cand in condition_candidates(NARRATIVES[key]):
        assert len(cand.split()) >= 2, f"{cand!r} relaxed to a single generic token"


# ── inputs that must not break it ───────────────────────────────────────────
def test_already_short_term_is_left_usable():
    assert normalise_condition("stroke") == "stroke"
    assert normalise_condition("knee osteoarthritis") == "knee osteoarthritis"


def test_empty_and_junk_inputs_yield_empty_not_garbage():
    for junk in ("", "   ", "42", "3/5", "(((", "..."):
        assert normalise_condition(junk) == "", f"{junk!r} produced a query"


def test_candidates_empty_when_nothing_searchable():
    assert condition_candidates("") == []
    assert condition_candidates("28% 4/5 (eGFR 24)") == []


def test_non_latin_diagnosis_is_not_destroyed():
    """Diagnoses are entered in Russian and Uzbek too. Structural rules must not
    silently empty them — that would trade a bad query for no query at all."""
    out = normalise_condition("Ишемический инсульт левой средней мозговой артерии")
    assert out, "cyrillic diagnosis must survive normalisation"
    assert len(out.split()) <= 4
