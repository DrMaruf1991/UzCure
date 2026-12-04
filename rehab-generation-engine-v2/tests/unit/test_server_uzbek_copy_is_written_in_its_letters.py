"""The server's own Uzbek-Latin sentences are written in Uzbek letters (R3, 2026-10-12).

Every doctor-facing sentence the server words itself (review records, case-safety
gate records, API messages) is a four-language catalogue entry. Its Uzbek-Latin text
was typed with U+2018 / U+2019 / ASCII apostrophes standing in for the letters oʻ, gʻ
(U+02BB) and the tutuq belgisi (U+02BC): 316 in review_localization, 36 in the gate
catalogue, 11 in core/messages (measured on next-c a2dd8ca), while the web and the
plan presentations write the letters (web e7ed03aa, engine R-L1). No check covered
server copy. The invariant is the engine's own normaliser: an Uzbek-Latin catalogue
value is a fixed point of normalise_uzbek_latin.
"""

from __future__ import annotations

from app.core.uzbek_orthography import normalise_uzbek_latin


def _uzbek_latin_catalogue_values():
    from app.core.messages import MESSAGES
    from app.features.plan_generation.application import review_localization, review_localization_gate

    uz = review_localization._LANGUAGES.index("uz")
    for code, row in review_localization._TEXT.items():
        yield f"review_localization._TEXT[{code}]", row[uz]
    for code, row in review_localization_gate.GATE_TEXT.items():
        yield f"review_localization_gate.GATE_TEXT[{code}]", row[uz]
    for key, row in MESSAGES.items():
        if isinstance(row, dict) and isinstance(row.get("uz"), str):
            yield f"messages.MESSAGES[{key}]", row["uz"]


def test_every_server_uzbek_latin_sentence_is_written_in_uzbek_letters():
    values = list(_uzbek_latin_catalogue_values())
    assert len(values) > 50, "the catalogues were read"
    wrong = [where for where, text in values if normalise_uzbek_latin(text) != text]
    assert wrong == [], f"{len(wrong)} Uzbek-Latin catalogue values use apostrophes for letters: {wrong[:10]}"
