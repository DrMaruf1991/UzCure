"""A quotation that slipped by a word is realigned, not bought again.

FOURTH SEMANTIC CALL, REMOVED. `validate_assessed_fact_source_quotes` requires a
fact's `source_quote` to appear verbatim in its own source. When layer 1 dropped
a comma, folded two clauses or shortened a phrase, the pipeline dispatched
`source_quote_recovery` — a whole extra provider call whose only job was to ask
the model to write the quotation again. Staging job d51540bf (Uzbek Cyrillic,
build c2c7133, 2026-09-07) paid 9.5 s and a full dispatch for exactly one fact,
and the mandate allows no fourth semantic layer.

Finding the span of a text that a near-copy came from is string work. The
alignment returns a VERBATIM SPAN OF THE SOURCE and can therefore never invent
clinical content — the worst it can do is refuse, which is the behaviour that
already existed for a quotation nothing could rescue.

THE GUARD THAT MATTERS IS THE DIGITS. A dose, a count, a degree of flexion, a
blood pressure: those are the parts of a clinical sentence a string routine must
never "correct". An alignment that would add, drop or change any number is
refused outright, whatever its similarity.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    align_source_quote,
    validate_assessed_fact_source_quotes,
)

SOURCE = (
    "Bemor: 66 yoshli ayol. Tashxis: o'ng tizza bo'g'imining total endoprotezlash "
    "operatsiyasidan keyingi holat, 18 kun oldin bajarilgan. Og'riq VAS shkalasi "
    "bo'yicha tinch holatda 3/10, harakatda 5/10. To'rt boshli mushak kuchi 3+/5. "
    "Yordamchi bilan 60 metr yuradi."
)


def test_a_quotation_missing_its_comma_is_aligned_to_the_source():
    """The ordinary slip, and the one that cost a provider call."""
    aligned = align_source_quote(
        "Og'riq VAS shkalasi bo'yicha tinch holatda 3/10 harakatda 5/10", SOURCE
    )
    assert aligned == "Og'riq VAS shkalasi bo'yicha tinch holatda 3/10, harakatda 5/10."
    assert aligned in SOURCE, "the result must be a verbatim span of the source"


def test_the_aligned_quotation_then_passes_the_validator():
    """END TO END: alignment exists to make the validator pass without a call."""
    fact = {"source_id": "case_history", "source_quote": "Yordamchi bilan 60 metr yuradi"}
    assert validate_assessed_fact_source_quotes([fact], {"case_history": SOURCE}) == []
    slipped = {"source_id": "case_history", "source_quote": "Yordamchi bilan 60 metr yuradi."}
    assert validate_assessed_fact_source_quotes([slipped], {"case_history": SOURCE}) == []
    broken = {
        "source_id": "case_history",
        "source_quote": "Og'riq VAS shkalasi bo'yicha tinch holatda 3/10 harakatda 5/10",
    }
    assert validate_assessed_fact_source_quotes([broken], {"case_history": SOURCE})
    repaired = {**broken, "source_quote": align_source_quote(broken["source_quote"], SOURCE)}
    assert validate_assessed_fact_source_quotes([repaired], {"case_history": SOURCE}) == []


def test_a_changed_number_is_refused_however_similar():
    """THE SAFETY PROPERTY. One digit apart from the source is a different
    clinical statement, and string similarity must never be allowed to decide
    that a dose was a typo."""
    assert (
        align_source_quote(
            "Og'riq VAS shkalasi bo'yicha tinch holatda 4/10, harakatda 5/10", SOURCE
        )
        is None
    )
    assert align_source_quote("Yordamchi bilan 90 metr yuradi", SOURCE) is None
    assert align_source_quote("To'rt boshli mushak kuchi 4+/5", SOURCE) is None


def test_a_different_sentence_is_refused():
    assert align_source_quote("Bemor qandli diabet bilan kasallangan", SOURCE) is None
    assert align_source_quote("insultdan keyingi holat", SOURCE) is None


def test_an_empty_or_absent_side_is_refused():
    assert align_source_quote("", SOURCE) is None
    assert align_source_quote("Yordamchi bilan 60 metr yuradi", "") is None


def test_a_quotation_that_is_already_verbatim_is_returned_unchanged():
    assert align_source_quote("18 kun oldin bajarilgan", SOURCE) == "18 kun oldin bajarilgan"
