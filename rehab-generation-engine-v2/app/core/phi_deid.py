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
  * Free-floating names WITHOUT a label are matched only when the caller knows
    them: `known_identifiers` carries the names the patient record holds (the
    patient and the caregivers linked to them, worker._patient_known_identifiers),
    and each is withheld in either script and in inflected forms. A name the
    record does not hold, written without a label, is NOT detected: there is no
    NER pass (the earlier "tracked as follow-up" never existed; ledger OM-103).
    That residual is stated here rather than implied away.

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
# PERSON-NAME FIELD LABELS, in every language the product accepts (en, ru, uz
# Latin, uz Cyrillic). A label is a form-field word, not clinical vocabulary.
# The label must start a field: it may not follow another word, so
# "Drug name:", "Exercise name:" and "Brand name:" are not person fields
# (they wiped medicine lines before, register DA-2).
_NAME_FIELD_LABELS = (
    r"patient\s*name|full\s*name|family\s*name|last\s*name|first\s*name|given\s*name|"
    r"middle\s*name|surname|patronymic|name|"
    r"ф\.?\s*и\.?\s*о\.?|фио|фамилия|имя|отчество|"
    r"f\.?\s*i\.?\s*sh\.?|ф\.?\s*и\.?\s*ш\.?|"
    r"bemorning\s*ismi|беморнинг\s*исми|otasining\s*ismi|отасининг\s*исми|"
    r"familiyasi|familiya|фамилияси|ismi|исми|ism|исм|sharifi|шарифи"
)
_LABELED_NAME = re.compile(
    rf"(?i)(?<!\w)(?<!\w[ \t])(?P<prefix>(?P<label>{_NAME_FIELD_LABELS})\s*[:\-—]\s*)"
    r"(?P<value>[^\n,;]{1,60})"
)
_LABELED_PATIENT = re.compile(
    r"(?i)\b(?P<prefix>(?:patient|пациент(?:ка)?|bemor|бемор)"
    r"(?:[ \t]*[:–—][ \t]*|[ \t]+-[ \t]*|-[ \t]+|(?P<compact_hyphen>-)(?=\S)))"
)
# Preserve only positively recognized, verbatim demographic spans. Arbitrary
# trailing prose can contain names, so it cannot be released by recognizing its
# first sentence. Language grammar is separate from clinical policy/taxonomies.
_AGE = (
    r"\d{1,3}(?:\s+yosh(?:li)?|\s+ёш(?:ли)?|\s+(?:лет|года?|год)"
    r"|[-\s]+(?:years?|yrs?)(?:[-\s]+old)?|\s*y/?o)"
)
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


# "MRN: 12345", "passport AA1234567", "паспорт ...", "ID No: ...", and the
# record-number labels doctors write in Russian and Uzbek ("№ истории болезни",
# "Kasallik tarixi №"), whose 5-6 digit values passed before (register DA-4).
_LABELED_ID = re.compile(
    r"(?i)(?:\bmrn|\bmedical\s*record(?:\s*(?:no|number|#))?|\bpassport|\bпаспорт|\bpasport|"
    r"\bid\s*(?:no|number|#)?|\brecord\s*(?:no|number|#)|"
    r"№\s*(?:истории\s*болезни|медицинской\s*карты|карты|амбулаторной\s*карты)|"
    r"\b(?:история\s*болезни|номер\s*истории(?:\s*болезни)?|медкарта|"
    r"kasallik\s*tarixi|касаллик\s*тарихи|tibbiy\s*karta|тиббий\s*карта)\s*(?:№|n|no)?)"
    r"\s*[:\-—]?\s*[A-Za-z]{0,2}[\s-]?\d[\d\s-]*\d"
)
# A LABELLED exact date of birth and a LABELLED home address are identifiers
# (fact_categories files both under `identifier`, "never forwarded"). Generation
# keeps calendar dates for the clinical timeline (keep_dates=True), so a birth
# date is withheld by its label, before dates are shielded; age stays wherever
# the doctor wrote it. A label must start a field, as for names: "Surgery date:"
# or "the address of the clinic" are not these fields.
_BIRTH_DATE_LABELS = (
    r"date\s*of\s*birth|birth\s*date|birthdate|d\.?\s*o\.?\s*b\.?|"
    r"дата\s*рождения|д\.\s*р\.?|д/р|"
    r"tug['ʻʼ‘’`]?ilgan\s*(?:sana|kun)(?:si|i)?|туғилган\s*(?:сана|кун)(?:си|и)?"
)
_LABELED_BIRTH_DATE = re.compile(
    rf"(?i)(?<!\w)(?<!\w[ \t])(?P<prefix>(?:{_BIRTH_DATE_LABELS})\s*[:\-—–]\s*)"
    r"(?P<value>[^\n;]+)"
)
_ADDRESS_LABELS = (
    r"home\s*address|residential\s*address|address|"
    r"адрес(?:\s*(?:проживания|регистрации|прописки))?|место\s*жительства|прописка|"
    r"(?:yashash\s*)?manzil(?:i)?|yashash\s*joyi|(?:яшаш\s*)?манзил(?:и)?|яшаш\s*жойи"
)
_LABELED_ADDRESS = re.compile(
    rf"(?i)(?<!\w)(?<!\w[ \t])(?P<prefix>(?:{_ADDRESS_LABELS})\s*[:\-—–]\s*)"
    r"(?P<value>[^\n;]+)"
)
ADDRESS = "[ADDRESS]"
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
# IDENTIFIER-SHAPED DIGITS ONLY (register DA-1). The earlier rule took ANY run
# of digits joined by spaces, hyphens, dots or parentheses as one identifier
# once it held 7 digits, so "Metformin 1000-2000 mg", "Hb 128 132 135 g/L" and
# "Barthel 45 (2025-03) -> 60" became "[ID]" and the model received a case
# with its doses and series erased. An identifier is now one of:
#   * an unbroken run of >= 7 digits (record, passport, phone without spaces);
#   * a phone-shaped group: optional "+" and an optional "(area)", then digit
#     groups split by single spaces, hyphens or dots, 9-15 digits in total,
#     at least one group of exactly 2 digits (how phone numbers are written),
#     and not followed by a unit of measurement.
_CONTIGUOUS_ID = re.compile(r"(?<![\w.,])\+?\d{7,}(?![\w.,]?\d)")
_PHONE_SHAPED = re.compile(
    r"(?<![\w.,])(?P<num>\+?(?:\(\d{1,4}\)[ .-]?)?\d{1,4}(?:[ .-]\d{1,4}){2,})(?![\w.,]?\d)"
)
# Units that make a number sequence a measurement, never an identifier.
_UNIT_AFTER = re.compile(
    r"\s*(?:mg|mcg|µg|ug|g|kg|ml|l|mmol|mkmol|µmol|umol|mmhg|iu|units?|bpm|cm|mm|kcal|%|"
    r"мг|мкг|г|кг|мл|л|ммоль|мкмоль|ед|мм|см|ккал|уд)(?![^\W\d_])",
    re.IGNORECASE,
)


def _digit_count(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


def _is_phone_shaped(number: str) -> bool:
    groups = re.findall(r"\d+", number)
    total = sum(len(g) for g in groups)
    if not 9 <= total <= 15:
        return False
    return number.startswith("+") or any(len(g) == 2 for g in groups[1:])


def _redact_long_digits(text: str, redactions: list[dict] | None = None) -> str:
    hits = 0

    def phone(m: re.Match[str]) -> str:
        nonlocal hits
        number = m.group("num")
        if _UNIT_AFTER.match(text, m.end()) or not _is_phone_shaped(number):
            return m.group(0)
        hits += 1
        return IDNUM

    out = _PHONE_SHAPED.sub(phone, text)

    def contiguous(m: re.Match[str]) -> str:
        nonlocal hits
        if _UNIT_AFTER.match(out, m.end()):
            return m.group(0)
        hits += 1
        return IDNUM

    out = _CONTIGUOUS_ID.sub(contiguous, out)
    if hits and redactions is not None:
        redactions.append({"reason": "identifier", "clinical_content_may_have_been_withheld": False})
    return out


# ── the patient's own known identity (register DA-3) ────────────────────────
# A regex cannot tell an unlabelled name from clinical prose, but the system
# KNOWS the patient's name: it is on the patient record. Every token of the
# case that matches a part of that name, in Latin or Cyrillic script and in
# the inflected forms Russian and Uzbek give a name, is withheld.
_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "қ": "q", "л": "l", "м": "m",
    "н": "n", "о": "o", "ў": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "x", "ҳ": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "",
    "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}
_APOSTROPHES = "'ʻʼ‘’`"
_NAME_TOKEN = re.compile(rf"[^\W\d_]+(?:[{_APOSTROPHES}][^\W\d_]+)*")


def _name_skeleton(token: str) -> str:
    """One spelling for a name across Uzbek/Russian Latin and Cyrillic."""
    out = "".join(_CYR_TO_LAT.get(ch, ch) for ch in token.lower())
    for apostrophe in _APOSTROPHES:
        out = out.replace(apostrophe, "")
    return (
        out.replace("kh", "x").replace("zh", "j").replace("yo", "o")
        .replace("ye", "e").replace("iy", "i").replace("yy", "y")
    )


def _identity_parts(known_identifiers) -> list[str]:
    parts: set[str] = set()
    for identifier in known_identifiers or ():
        for token in _NAME_TOKEN.findall(str(identifier or "")):
            skeleton = _name_skeleton(token)
            if len(skeleton) >= 2:
                parts.add(skeleton)
    return sorted(parts, key=len, reverse=True)


def _matches_identity(token: str, parts: list[str]) -> bool:
    # Case is not an identity boundary. The supplied record identity is the
    # evidence; lower-case and all-caps spellings must get the same protection.
    skeleton = _name_skeleton(token)
    for part in parts:
        if skeleton == part:
            return True
        # Inflected forms (Иванову, Karimovga, Алишерни): the name part plus a
        # short case ending. Short parts must match exactly.
        if len(part) >= 4 and skeleton.startswith(part) and len(skeleton) - len(part) <= 3:
            return True
    return False


def _redact_known_identity(text: str, known_identifiers, redactions: list[dict] | None) -> str:
    identifiers = tuple(known_identifiers or ())
    parts = _identity_parts(identifiers)
    if not parts:
        return text
    # Prefer complete multi-token identity spans. An isolated token has no
    # semantic proof that it is a name rather than clinical content, even when
    # capitalized. It still cannot leave the privacy boundary, but the possible
    # loss must be disclosed to every model stage and the doctor's review gate.
    sequences = sorted({
        tuple(_name_skeleton(token) for token in _NAME_TOKEN.findall(str(identifier or "")))
        for identifier in identifiers
    }, key=len, reverse=True)
    sequences = [sequence for sequence in sequences if len(sequence) > 1 and all(len(p) >= 2 for p in sequence)]
    tokens = list(_NAME_TOKEN.finditer(text))
    pieces = []
    cursor = index = 0
    full_hits = isolated_hits = 0
    while index < len(tokens):
        token = tokens[index]
        matched = 0
        for sequence in sequences:
            window = tokens[index:index + len(sequence)]
            if len(window) != len(sequence):
                continue
            if not all(_matches_identity(item.group(), [part]) for item, part in zip(window, sequence)):
                continue
            if not all(re.fullmatch(r"[\s-]+", text[left.end():right.start()]) for left, right in zip(window, window[1:])):
                continue
            matched = len(sequence)
            break
        if matched or _matches_identity(token.group(), parts):
            end = tokens[index + matched - 1].end() if matched else token.end()
            pieces.extend((text[cursor:token.start()], NAME))
            cursor = end
            full_hits += bool(matched)
            isolated_hits += not bool(matched)
            index += matched or 1
        else:
            index += 1
    pieces.append(text[cursor:])
    out = "".join(pieces)
    out = re.sub(rf"{re.escape(NAME)}(?:[ \t]+{re.escape(NAME)})+", NAME, out)
    if redactions is not None:
        if full_hits:
            redactions.append({"reason": "known_patient_identifier", "clinical_content_may_have_been_withheld": False})
        if isolated_hits:
            redactions.append({"reason": "ambiguous_known_identifier", "clinical_content_may_have_been_withheld": True})
    return out


def deidentify(
    text: str | None,
    *,
    keep_dates: bool = False,
    redactions: list[dict] | None = None,
    release_label_line=None,
    known_identifiers=None,
) -> str:
    """Return ``text`` with high-precision direct identifiers redacted.

    ``known_identifiers`` are identity strings from the patient record (the
    patient's and their linked caregivers' names). Every case token that matches a part of them,
    in either script and in inflected forms, is withheld, labelled or not.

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
        out = _redact_known_identity(text, known_identifiers, redactions)
        out = _redact_patient_descriptors(out, redactions, release_label_line)
        out, named = _LABELED_NAME.subn(lambda m: m.group("prefix") + NAME, out)
        if named and redactions is not None:
            redactions.append({"reason": "labelled_name", "clinical_content_may_have_been_withheld": False})
        def redact_field(match, placeholder, *, birth=False):
            value = match.group("value")
            # A recognized date has a provable token boundary: retain adjacent
            # age or clinical prose. Never guess an address boundary from a
            # vocabulary of clinical phrases, streets or population terms.
            date = (_DATE_NUMERIC.match(value) or _DATE_ALPHA.match(value)) if birth else None
            if date:
                if redactions is not None:
                    redactions.append({"reason": "identifier", "clinical_content_may_have_been_withheld": False})
                return match.group("prefix") + placeholder + value[date.end():]
            # Unstructured field text may mix identifiers and clinical facts.
            # Withhold it privately and stop at the existing no-dispatch source
            # preparation boundary; do not silently assess an incomplete case.
            if redactions is not None:
                redactions.append({"reason": "source_preparation_failed", "clinical_content_may_have_been_withheld": True})
            return match.group("prefix") + placeholder

        out = _LABELED_BIRTH_DATE.sub(lambda m: redact_field(m, DATE, birth=True), out)
        out = _LABELED_ADDRESS.sub(lambda m: redact_field(m, ADDRESS), out)
        out, labelled_ids = _LABELED_ID.subn(lambda m: _label_prefix(m.group(0)) + IDNUM, out)
        out, emails = _EMAIL.subn(EMAIL, out)
        if (labelled_ids or emails) and redactions is not None:
            redactions.append({"reason": "identifier", "clinical_content_may_have_been_withheld": False})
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
        out, passports = _PASSPORT.subn(IDNUM, out)
        if passports and redactions is not None:
            redactions.append({"reason": "identifier", "clinical_content_may_have_been_withheld": False})
        out = _redact_long_digits(out, redactions)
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
