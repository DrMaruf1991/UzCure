"""F1 (staging uz job 91da94ab, 2026-10-16): a quotation assembled from verbatim
pieces must not delete the fact it quotes.

The assessment quoted a current medication as two spans of the same source
line joined with "; "; the validator refused the composed quotation, the
aligner found no single window for it, and the fact was dropped — the
schedule lost gabapentin 300 mg three times daily and the plan told the
doctor its intake was "not confirmed". Two more facts (amputation level,
prosthesis timing: three pieces on two lines, out of order) died the same way.

Every piece was verbatim. Pieces split at "; ", an elision mark or a sentence
end that are each verbatim come back as the source's own sentences; a piece
not found still drops the fact, disclosed as before.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    QUOTE_ELLIPSIS,
    _normalise_quote,
    align_source_quote,
    validate_assessed_fact_source_quotes,
)


def _n(text: str) -> str:
    """Typography-folded comparison (the aligner returns the folded source)."""
    return _normalise_quote(text)

# Synthetic case lines in the shape of the staging case (no patient data).
SOURCE = "\n".join([
    "Diagnoz: oʻng boldir amputatsiyasi, protezgacha boʻlgan bosqich.",
    "Dorilar: insulin glargin 24 birlik kechqurun; klopidogrel 75 mg kuniga bir marta; "
    "gabapentin 300 mg kuniga uch marta, fantom ogʻriq uchun; paratsetamol 1 g kuniga uch marta. "
    "Bemor kunduzgi uyquchanlik tufayli kunduzgi gabapentin dozasini baʼzan oʻtkazib yuboradi. "
    "Allergiya qayd etilmagan.",
    "Protez ustaxonasi oʻlchov olish uchun kultya hajmi barqarorlashishini kutmoqda; protez qachon tayyor boʻlishi hozircha nomaʼlum.",
    "Kultya: silikon gilza bilan shakllantirish hali boshlanmagan, chunki gilza buyurtma qilinmagan. Yara yopilgan.",
])

MEDICATION = ("gabapentin 300 mg kuniga uch marta, fantom ogʻriq uchun; "
              "Bemor kunduzgi uyquchanlik tufayli kunduzgi gabapentin dozasini baʼzan oʻtkazib yuboradi.")
PROSTHESIS = ("Protez ustaxonasi oʻlchov olish uchun kultya hajmi barqarorlashishini kutmoqda; "
              "protez qachon tayyor boʻlishi hozircha nomaʼlum. ... silikon gilza bilan shakllantirish "
              "hali boshlanmagan, chunki gilza buyurtma qilinmagan.")


def _valid(quote: str) -> bool:
    return validate_assessed_fact_source_quotes([{"source_id": "case", "source_quote": quote}], {"case": SOURCE}) == []


def test_the_composed_quotation_is_refused_as_quoted_and_rescued_as_the_source_sentences():
    assert not _valid(MEDICATION), "the composed quotation is not one verbatim span"
    aligned = align_source_quote(MEDICATION, SOURCE)
    assert aligned is not None
    # One line, in order: the contiguous sentences from the dose to the missed-dose sentence.
    assert _n(aligned).startswith(_n("Dorilar:")) and _n(aligned).endswith(_n("oʻtkazib yuboradi."))
    assert _n("gabapentin 300 mg kuniga uch marta") in _n(aligned) and QUOTE_ELLIPSIS not in aligned
    assert _valid(aligned), "the rescued quotation is verbatim"


def test_pieces_on_two_lines_out_of_order_come_back_as_their_own_sentences_in_source_order():
    assert not _valid(PROSTHESIS)
    aligned = align_source_quote(PROSTHESIS, SOURCE)
    assert aligned is not None and QUOTE_ELLIPSIS in aligned
    first, second = aligned.split(QUOTE_ELLIPSIS)
    assert _n(first).startswith(_n("Protez ustaxonasi")) and _n(first).endswith(_n("nomaʼlum."))
    assert _n(second).startswith(_n("Kultya:")) and _n(second).endswith(_n("buyurtma qilinmagan."))
    assert _valid(aligned), "every piece of the elided quotation is verbatim"


def test_a_piece_that_is_not_in_the_source_still_drops_the_quotation():
    invented = "gabapentin 600 mg kuniga uch marta; Bemor kunduzgi gabapentin dozasini baʼzan oʻtkazib yuboradi."
    assert align_source_quote(invented, SOURCE) is None
    assert not _valid(invented)


def test_a_verbatim_quotation_is_untouched():
    verbatim = "gabapentin 300 mg kuniga uch marta, fantom ogʻriq uchun"
    assert align_source_quote(verbatim, SOURCE) == verbatim and _valid(verbatim)
