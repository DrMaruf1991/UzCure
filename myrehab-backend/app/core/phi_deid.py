"""PHI de-identification for text leaving the trust boundary (e.g. the free-text
case narrative sent to an external LLM).

This is DISTINCT from `prompt_sanitizer.sanitize_for_prompt`, which is a
prompt-injection filter, NOT a de-identifier. This module removes directly
identifying tokens that a clinician may paste into a case narrative.

Design constraints (why it is conservative):
  * It must NOT corrupt clinical meaning. Blood pressure ("120/80"), rep schemes
    ("2x10"), lab values ("HbA1c 8.2"), ICD codes ("M17.0"), and doses are NOT
    identifiers and are preserved. We therefore redact only high-precision PHI
    shapes: emails, full calendar dates, long digit runs (MRN / phone / passport
    numbers), passport-style IDs, and values that follow an explicit
    name/MRN/passport LABEL (incl. RU/UZ "ФИО").
  * Free-floating full names WITHOUT a label are not reliably matchable with a
    regex and are a documented residual risk — a downstream NER pass is the
    correct place to close that (tracked as follow-up), and this module leaves a
    single, honest seam (`deidentify`) for it to hook into.

Deterministic and side-effect-free. Never raises on normal input.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

EMAIL = "[EMAIL]"
DATE = "[DATE]"
IDNUM = "[ID]"
NAME = "[NAME]"

# ── high-precision patterns (order matters: labels & emails & dates first) ──

# Explicit name fields and generic patient descriptors have different semantics.
_LABELED_NAME = re.compile(
    r"(?i)\b(?P<prefix>(?P<label>patient\s*name|full\s*name|name|ф\.?и\.?о\.?|фио|bemorning\s*ismi|беморнинг\s*исми|ismi|исми)\s*[:\-—]\s*)"
    r"(?P<value>[^\n,;]{1,60})"
)
_LABELED_PATIENT = re.compile(
    r"(?i)\b(?P<prefix>(?:patient|пациент(?:ка)?|bemor|бемор)"
    r"(?:[ \t]*[:–—][ \t]*|[ \t]+-[ \t]*|-[ \t]+|(?P<compact_hyphen>-)(?=\S)))"
)
# Preserve only positively recognized, verbatim demographic spans. Arbitrary
# trailing prose can contain names, so it cannot be released by recognizing its
# first sentence. Language grammar is separate from clinical policy/taxonomies.
_AGE = r"\d{1,3}(?:\s+yosh(?:li)?|\s+ёш(?:ли)?|\s+(?:лет|года?|год)|[-\s]+years?[-\s]+old)"
_SEX = r"(?:ayol|erkak|аёл|эркак|мужчина|женщина|man|woman|male|female|boy|girl)"
_DEMOGRAPHIC_SPAN = re.compile(
    rf"(?<!\w)(?:{_SEX}[\s,;:()-]+{_AGE}|{_AGE}(?:[\s,;:()-]+{_SEX})?)(?!\w)",
    re.IGNORECASE,
)


# WHAT A PATIENT LABEL'S VALUE HOLDS IS NOT DECIDABLE HERE. Without semantic
# knowledge this module cannot tell "john smith" or "ALISHER has knee pain" from
# "knee pain for 3 weeks" or "taking Apixaban 5 mg": letter case does not
# separate names from clinical words (a 3 Oct 2026 attempt to separate by case
# released lower-case and all-capitals names and still withheld a capitalised
# drug). So the value is withheld whole unless it is only positively
# recognised demographics, and the ambiguity is resolved where someone can
# resolve it: `ambiguous_patient_label_lines` lets admission refuse the request
# and name each line before anything is dispatched, and the doctor restates the
# line or explicitly chooses to generate without it.


def _descriptor_withholds(value: str) -> bool:
    """True when a label's value holds anything beyond recognised demographics."""
    spans = list(_DEMOGRAPHIC_SPAN.finditer(value))
    if not spans:
        return bool(value.strip())
    cursor = 0
    for span in spans:
        if value[cursor:span.start()].strip(" \t.,;:()-"):
            return True
        cursor = span.end()
    return bool(value[cursor:].strip(" \t.,;:()-"))


def _redact_patient_descriptor(prefix: str, value: str, redactions: list[dict] | None) -> str:
    spans = list(_DEMOGRAPHIC_SPAN.finditer(value))
    if not spans:
        # A generic label does not prove that its value is solely a name.
        # Conservative removal must remain visible even without demographics.
        if value.strip() and redactions is not None:
            redactions.append({"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True})
        return prefix + NAME
    pieces: list[str] = []
    cursor = 0
    ambiguous = False
    for span in spans:
        gap = value[cursor:span.start()]
        if gap.strip(" \t.,;:()-"):
            pieces.append(NAME + " ")
            ambiguous = True
        else:
            pieces.append(gap)
        pieces.append(span.group(0))
        cursor = span.end()
    tail = value[cursor:]
    if tail.strip(" \t.,;:()-"):
        pieces.append(" " + NAME)
        ambiguous = True
    else:
        pieces.append(tail)
    if ambiguous and redactions is not None:
        redactions.append({"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True})
    return prefix + "".join(pieces)


def _patient_descriptors(text: str):
    """(label match, value start, value end) for every patient label `text` holds.

    The one reading of where a label and its value are: redaction and the
    admission check both iterate this, so they cannot disagree about a line.
    """
    cursor = 0
    # Match only the label, so skipping a narrative compound cannot consume a
    # later inline label. Each accepted descriptor still owns its whole line.
    for match in _LABELED_PATIENT.finditer(text):
        if match.start() < cursor:
            continue
        value_start = match.end()
        # Unicode case semantics preserve lowercase compounds (Patient-reported)
        # without introducing a language-specific name or clinical word list.
        if match.group("compact_hyphen") and text[value_start:value_start + 1].islower():
            continue
        value_end = text.find("\n", value_start)
        if value_end == -1:
            value_end = len(text)
        yield match, value_start, value_end
        cursor = value_end


def _line_of(text: str, position: int, value_end: int) -> str:
    """The whole line holding `position`, exactly as written."""
    return text[text.rfind("\n", 0, position) + 1:value_end]


def _redact_patient_descriptors(
    text: str, redactions: list[dict] | None, release=None,
) -> str:
    pieces: list[str] = []
    cursor = 0
    for match, value_start, value_end in _patient_descriptors(text):
        pieces.append(text[cursor:match.start()])
        if release is not None and release(_line_of(text, match.start(), value_end)):
            # The doctor confirmed this exact line holds no name or identifier
            # (the caller binds that to the line's content); it is sent as
            # written. The identifier passes in `deidentify` still apply.
            pieces.append(text[match.start():value_end])
        else:
            pieces.append(_redact_patient_descriptor(
                match.group("prefix"), text[value_start:value_end], redactions,
            ))
        cursor = value_end
    pieces.append(text[cursor:])
    return "".join(pieces)


def ambiguous_patient_label_line_texts(text: str | None) -> list[tuple[int, str]]:
    """(1-based line number, exact line text) of each line `deidentify` withholds from."""
    if not text:
        return []
    rows = text.split("\n")
    return [(number, rows[number - 1]) for number in ambiguous_patient_label_lines(text)]


def ambiguous_patient_label_lines(text: str | None) -> list[int]:
    """1-based numbers of the lines whose patient-label value `deidentify` withholds.

    Exactly the lines that would lose text before dispatch. Line numbers only:
    nothing of the line is returned, so the result can travel in an error.
    """
    if not text:
        return []
    return sorted({
        text.count("\n", 0, match.start()) + 1
        for match, value_start, value_end in _patient_descriptors(text)
        if _descriptor_withholds(text[value_start:value_end])
    })


# "MRN: 12345", "passport AA1234567", "паспорт ...", "ID No: ..."
_LABELED_ID = re.compile(
    r"(?i)\b(?:mrn|medical\s*record(?:\s*(?:no|number|#))?|passport|паспорт|pasport|"
    r"id\s*(?:no|number|#)?|record\s*(?:no|number|#))\s*[:\-—]?\s*[A-Za-z]{0,2}[\s-]?\d[\d\s-]{2,}"
)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
# Full calendar dates: DD/MM/YYYY, DD.MM.YYYY, DD-MM-YYYY, YYYY-MM-DD (and 2-digit year).
_DATE_NUMERIC = re.compile(
    r"\b("
    r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"  # 01/02/1950
    r"|\d{4}[./-]\d{1,2}[./-]\d{1,2}"  # 1950-02-01
    r")\b"
)
# "1 Jan 1950", "Jan 1, 1950", "01 January 1950" (EN month names — cheap, high-precision).
_DATE_ALPHA = re.compile(
    r"(?i)\b("
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{2,4}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{2,4}"
    r")\b"
)
# Passport-style: 1-2 letters + 6-9 digits (e.g. UZ "AA1234567").
_PASSPORT = re.compile(r"\b[A-Za-z]{1,2}\d{6,9}\b")
# Any run of ≥7 digits (optionally +/separators) → phone / MRN / passport number.
# 7-digit floor keeps clinical values safe: BP (3), reps (2), most labs (<5).
_LONG_DIGITS = re.compile(r"(?<![\w])\+?\d[\d\s().-]{5,}\d(?![\w])")


def _digit_count(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


def _redact_long_digits(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        # Only redact if it truly carries ≥7 digits — avoids eating "120/80" or
        # spaced dose text that happens to match the loose separator class.
        return IDNUM if _digit_count(m.group(0)) >= 7 else m.group(0)

    return _LONG_DIGITS.sub(repl, text)


def deidentify(
    text: str | None,
    *,
    keep_dates: bool = False,
    redactions: list[dict] | None = None,
    release_label_line=None,
) -> str:
    """Return ``text`` with high-precision direct identifiers redacted.

    ``release_label_line`` (line text -> bool) names patient-label lines the
    doctor confirmed hold no name or identifier; their value is kept as
    written. The caller owns the binding to exact content; this module only
    asks.

    ``keep_dates=True`` leaves calendar dates in place. Rehabilitation
    generation needs the clinical timeline (stroke onset, surgery, last
    review): replacing every date with ``[DATE]`` made layer 1 report a
    "chronology cannot be verified" contradiction against the clinician's
    dated addendum (staging chain 853edf65, 2026-09-05). Dates are a
    quasi-identifier at most; names, ids, emails and long digit runs are
    still redacted.

    Safe on ``None``/empty (returns ""). Never raises on normal input.
    """
    if not text:
        return ""
    try:
        out = _redact_patient_descriptors(text, redactions, release_label_line)
        out = _LABELED_NAME.sub(lambda m: m.group("prefix") + NAME, out)
        out = _LABELED_ID.sub(lambda m: _label_prefix(m.group(0)) + IDNUM, out)
        out = _EMAIL.sub(EMAIL, out)
        kept: list[str] = []
        if keep_dates:
            # Shield each date from the long-digit pass below, which would
            # otherwise read "03.08.2026" (eight digits) as an identifier.
            def _shield(m: re.Match[str]) -> str:
                kept.append(m.group(0))
                return f"\x00DATE{len(kept) - 1}\x00"

            out = _DATE_NUMERIC.sub(_shield, out)
            out = _DATE_ALPHA.sub(_shield, out)
        else:
            out = _DATE_NUMERIC.sub(DATE, out)
            out = _DATE_ALPHA.sub(DATE, out)
        out = _PASSPORT.sub(IDNUM, out)
        out = _redact_long_digits(out)
        for index, value in enumerate(kept):
            out = out.replace(f"\x00DATE{index}\x00", value)
        return out
    except Exception:  # noqa: BLE001 — de-id must fail SAFE, never emit raw PHI
        # Fail-closed for PHI: if anything unexpected happens, drop the narrative
        # rather than leak it. The drop is recorded, never silent: a caller that
        # collects redactions learns that the whole source was withheld, and the
        # generation pipeline stops before any model call instead of assessing
        # an empty narrative as though it were the case.
        logger.warning("phi_deid_source_preparation_failed")
        if redactions is not None:
            redactions.append({"reason": "source_preparation_failed", "clinical_content_may_have_been_withheld": True})
        return "[REDACTED]"


def _label_prefix(matched: str) -> str:
    """Keep the label keyword (clinically useful context) but drop its value.

    "Name: John Smith" -> "Name: " ; "MRN: 12345" -> "MRN: ".
    """
    m = re.match(r"(?i)\s*([^:\-—]*[:\-—]\s*)", matched)
    return m.group(1) if m else ""
