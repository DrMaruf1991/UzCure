"""Literal evidence for semantic quantity checks in the existing VERIFY call.

Digit equality is a fast lexical check, not a parser for number words. Only an
independent semantic verdict can interpret words. This module verifies the
provenance, coverage and values of that verdict's literal span evidence; it
does not translate, rewrite prose, or infer clinical quantities.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import hashlib
import re
from typing import Any, Mapping

from app.features.plan_generation.domain.entities import PlanLanguage

CONTRACT = "numeric-equivalence/2"
MAX_ALIGNMENTS = 128
VALUE_PATTERN = r"^[+-]?[0-9]+(?:\.[0-9]+)?$"
FIELDS = ("source_span", "source_occurrence", "source_value",
          "target_span", "target_occurrence", "target_value")
_EN_LITERAL = re.compile(r"[+-]?(?:[0-9]{1,3}(?:[ ,\u00a0\u202f][0-9]{3})+|[0-9]+)(?:\.[0-9]+)?")
_LOCAL_LITERAL = re.compile(r"[+-]?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]+)?")


# The supported plan languages are the one PlanLanguage registry, never a second literal set here (a duplicated
# set drifts from the registry and reads as a language lexicon to the SPEC-A independence guard).
_PLAN_LANGUAGES = frozenset(language.value for language in PlanLanguage)


def literal_value(token: str, language: str) -> Decimal | None:
    """One detected scalar fragment, in its known language; never ambiguous readings.

    English uses comma grouping and a decimal point. The other three locales
    use space grouping and decimal comma; explicit ungrouped decimal-point
    notation is also accepted. Composite identifiers/dates retain the lexer's
    existing fragment behavior; this is not a free-prose grammar or ID parser.
    """
    if language not in _PLAN_LANGUAGES or len(token) > 64:
        return None
    grammar = _EN_LITERAL if language == "en" else _LOCAL_LITERAL
    if grammar.fullmatch(token) is None:
        return None
    compact = token.translate(str.maketrans("", "", " \u00a0\u202f"))
    compact = compact.replace(",", "") if language == "en" else compact.replace(",", ".")
    return Decimal(compact)


def literal_values(text: str, language: str) -> Counter | None:
    from .plan_presentations import _NUMBERS
    if not isinstance(text, str) or language not in _PLAN_LANGUAGES:
        return None
    values = [literal_value(match.group(), language) for match in _NUMBERS.finditer(text)]
    return None if any(value is None for value in values) else Counter(values)


def same_literal_numbers(source: str, target: str, target_language: str,
                         *, source_language: str = "en") -> bool:
    original, translated = literal_values(source, source_language), literal_values(target, target_language)
    return original is not None and translated is not None and original == translated


def can_resolve_words(source: str, target: str, target_language: str,
                      *, source_language: str = "en") -> bool:
    """Only one-way added/dropped digit spelling can have a word-span proof."""
    original, translated = literal_values(source, source_language), literal_values(target, target_language)
    return (original is not None and translated is not None
            and (original <= translated or translated <= original))


def evidence_visible_tokens(pairs) -> int:
    """Conservative visible-output reserve, only for requested mismatch pairs."""
    from .plan_presentations import _NUMBERS
    return sum(32 + 96 * (max(len(_NUMBERS.findall(source)), len(_NUMBERS.findall(target))) + 2)
               for source, target in pairs)


def alignment_schema() -> dict[str, Any]:
    properties = {}
    for side in ("source", "target"):
        properties[f"{side}_span"] = {"type": "string", "minLength": 1, "maxLength": 160}
        properties[f"{side}_occurrence"] = {"type": "integer", "minimum": 0, "maximum": 127}
        properties[f"{side}_value"] = {"type": "string", "maxLength": 64, "pattern": VALUE_PATTERN}
    return {"type": "array", "maxItems": MAX_ALIGNMENTS, "items": {
        "type": "object", "additionalProperties": False,
        "required": list(properties), "properties": properties}}


def response_schema() -> dict[str, Any]:
    return {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "language", "alignments"],
        "properties": {"id": {"type": "string"},
                       "language": {"type": "string", "enum": ["en", "ru", "uz", "uz_cyrl"]},
                       "alignments": alignment_schema()}}}


VERIFY_PROMPT = """NUMERIC MEANING. For each numeric_equivalence_required ID/language,
return one numeric_equivalence entry. Each entry carries its exact English
source (en) and target text (target): take every span from those two strings
only, never from another text. Independently identify the numerical
meaning of exact source and target spans; return source_span, target_span,
their zero-based occurrence among exact literal matches in that text, and
source_value and target_value separately, in ungrouped ASCII decimal notation.
Cover every digit token on BOTH sides exactly once, including unchanged ones;
include number words/ordinals/quantifiers needed to explain a word/digit change.
Spans must be exact contiguous substrings, never invented or rewritten. Do not
assign equal values merely to satisfy this contract. A changed value, numerical
role, unit, action granularity, logical scope, negation or condition is a
fidelity failure. An implicit quantifier is not automatically an exact count.
If equivalence is unsupported or uncertain, return false presentation_fidelity
(or false faithful on an edit check) and explain the issue. These annotations
never repair text, never establish source support, and never overrule a false
semantic verdict. Source support remains the existing clinical-verdict task.
"""
EDIT_CONTEXT_PROMPT = (
    "For numeric meaning on edits, each source.entries entry carries numeric_equivalence: "
    "its final canonical English source, final targets and required_languages. "
    "Use that entry ID and those target language keys for numeric_equivalence results. "
    "The original clinician text remains the source of the faithful judgment."
)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _value(value: Any) -> Decimal | None:
    if not isinstance(value, str) or len(value) > 64 or re.fullmatch(VALUE_PATTERN, value) is None:
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _position(text: str, span: Any, occurrence: Any) -> tuple[int, int] | None:
    if (not isinstance(span, str) or not span.strip() or len(span) > 160
            or type(occurrence) is not int or not 0 <= occurrence < MAX_ALIGNMENTS):
        return None
    matches = list(re.finditer(re.escape(span), text))
    if occurrence >= len(matches):
        return None
    match = matches[occurrence]
    from .plan_presentations import _NUMBERS
    if any(token.span() == match.span() for token in _NUMBERS.finditer(text)):
        return match.span()  # numeral suffixes/units do not make a partial token
    # A substring of a word or numeric token is not that word/token's evidence.
    if ((span[0].isalnum() and match.start() and text[match.start() - 1].isalnum())
            or (span[-1].isalnum() and match.end() < len(text) and text[match.end()].isalnum())):
        return None
    return match.span()


def valid_alignments(source: str, target: str, alignments: Any, target_language: str) -> bool:
    from .plan_presentations import _NUMBERS

    if not isinstance(alignments, list) or not 0 < len(alignments) <= MAX_ALIGNMENTS:
        return False
    if not can_resolve_words(source, target, target_language):
        return False
    occupied = {"source": [], "target": []}
    numeric = {side: {m.span(): m.group() for m in _NUMBERS.finditer(text)}
               for side, text in (("source", source), ("target", target))}
    covered = {"source": set(), "target": set()}
    conversion_directions = set()
    for row in alignments:
        if not isinstance(row, Mapping) or set(row) != set(FIELDS):
            return False
        values = [_value(row[f"{side}_value"]) for side in ("source", "target")]
        if values[0] is None or values[0] != values[1]:
            return False
        numeric_sides = set()
        for side, text, value in (("source", source, values[0]), ("target", target, values[1])):
            span = row[f"{side}_span"]
            position = _position(text, span, row[f"{side}_occurrence"])
            if position is None or any(position[0] < end and start < position[1]
                                       for start, end in occupied[side]):
                return False
            occupied[side].append(position)
            language = "en" if side == "source" else target_language
            if position in numeric[side]:
                if value != literal_value(numeric[side][position], language):
                    return False
                covered[side].add(position)
                numeric_sides.add(side)
            elif any(char.isdecimal() for char in span):
                # A QUANTIFIER SPAN HOLDS ITS NUMBER (Fable audit 9, Astra NEW-1): "2 раза" for "Twice". The prompt
                # asks for such spans; admitted only when exactly one WHOLE number token lies inside the span, no
                # token is cut by its edge, the span also carries words, and that token's own value is the value.
                inside = [token for token in numeric[side] if position[0] <= token[0] and token[1] <= position[1]]
                cut = [token for token in numeric[side] if token not in inside
                       and token[0] < position[1] and position[0] < token[1]]
                if (len(inside) != 1 or cut or not any(char.isalpha() for char in span)
                        or value != literal_value(numeric[side][inside[0]], language)):
                    return False
                covered[side].add(inside[0])
                numeric_sides.add(side)
            elif not any(char.isalpha() for char in span):
                return False
        if len(numeric_sides) == 1:
            conversion_directions.update(numeric_sides)
        if len(conversion_directions) > 1:
            return False  # no opposing conversions that hide changed digit values
    return all(covered[side] == set(numeric[side]) for side in ("source", "target"))


def bind_evidence(source: str, target: str, language: str, alignments: Any) -> dict[str, Any] | None:
    """Bind admitted evidence to the exact independently judged text pair."""
    if not valid_alignments(source, target, alignments, language):
        return None
    from copy import deepcopy
    return {"contract": CONTRACT, "source_sha256": _digest(source),
            "target_sha256": _digest(target), "language": language,
            "alignments": deepcopy(alignments)}


def valid_evidence(source: str, target: str, language: str, evidence: Any) -> bool:
    return (isinstance(evidence, Mapping)
            and set(evidence) == {"contract", "source_sha256", "target_sha256", "language", "alignments"}
            and evidence["contract"] == CONTRACT and evidence["language"] == language
            and evidence["source_sha256"] == _digest(source)
            and evidence["target_sha256"] == _digest(target)
            and valid_alignments(source, target, evidence["alignments"], language))


def numbers_verified(source: str, target: str, language: str, evidence: Any = None) -> bool:
    return (same_literal_numbers(source, target, language)
            or valid_evidence(source, target, language, evidence))
