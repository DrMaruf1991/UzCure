"""Fable audit 9 / Astra NEW-1 (live 1996918): 7 of 11 language refusals were numeric_prose_drift on pairs VERIFY
judged equivalent AND proved: "Twice daily" -> ru "Ежедневно 2 раза", uz-Cyrl "Ҳар куни 2 марта"; "in a day" ->
uz "1 sutkada". The proof prompt asks for quantifier-inclusive spans ("include number words/ordinals/quantifiers
needed to explain a word/digit change"); the validator refused any span that holds a digit but is not exactly the
number token (numeric_equivalence.valid_alignments), so every such proof failed and the language closed.

Invariant: a span may hold its number with the words that quantify it, when exactly one whole number token lies
inside it and that token's own literal value is the claimed value; a changed value, two numbers in one span or a
token cut by the span's edge is still refused."""
import pytest

from app.features.plan_generation.application.numeric_equivalence import valid_alignments


def row(source_span, target_span, value, target_value=None, so=0, to=0):
    return {"source_span": source_span, "source_occurrence": so, "source_value": value,
            "target_span": target_span, "target_occurrence": to, "target_value": target_value or value}


@pytest.mark.parametrize("source,target,lang,alignment", [
    ("Twice daily", "Ежедневно 2 раза", "ru", row("Twice", "2 раза", "2")),
    ("Twice daily", "Ҳар куни 2 марта", "uz-cyrl", row("Twice", "2 марта", "2")),
    ("no more than 2 g in a day", "1 sutkada 2 g dan oshmasin", "uz",
     [row("2", "2", "2"), row("a day", "1 sutkada", "1")]),
])
def test_a_quantifier_span_with_its_number_is_proof(source, target, lang, alignment):
    alignments = alignment if isinstance(alignment, list) else [alignment]
    assert valid_alignments(source, target, alignments, lang) is True


@pytest.mark.parametrize("source,target,lang,alignments", [
    ("Twice daily", "Ежедневно 3 раза", "ru", [row("Twice", "3 раза", "2")]),            # value changed
    ("Twice daily", "Ежедневно 3 раза", "ru", [row("Twice", "3 раза", "2", "3")]),       # claimed unequal
    ("Twice daily", "2 или 3 раза", "ru", [row("Twice", "2 или 3 раза", "2")]),          # two numbers in a span
    ("Take 12 steps", "Сделайте 12 шагов", "ru", [row("12", "2 шагов", "12")]),          # a cut token
])
def test_a_changed_or_ambiguous_quantifier_span_is_refused(source, target, lang, alignments):
    assert valid_alignments(source, target, alignments, lang) is False
