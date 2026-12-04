"""Language compliance check for LLM output.

Cheap heuristic — only fails when the dominant script is clearly the wrong
one. Tolerates mixed-script content (medical abbreviations like BNP/NYHA,
ICD codes, brand names, patient identifiers) that legitimately appears in
all three target languages.
"""

from __future__ import annotations

import re
from typing import Sequence, Any

from app.features.plan_generation.domain import PlanLanguage

CYRILLIC_RANGE = (0x0400, 0x04FF)



# Script each PlanLanguage must actually be WRITTEN in. Separate from the
# language itself: uz and uz-cyrl are the same language in two scripts, and the
# script is the half that silently degraded without anything noticing.
_EXPECTED_SCRIPT: dict[PlanLanguage, str] = {
    PlanLanguage.EN: "latin",
    PlanLanguage.UZ: "latin",
    PlanLanguage.RU: "cyrillic",
    PlanLanguage.UZ_CYRILLIC: "cyrillic",
}


def expected_script(language: PlanLanguage) -> str:
    """The script `language` must be written in ('latin' | 'cyrillic')."""
    return _EXPECTED_SCRIPT.get(language, "latin")


_REQUIRED_SCRIPT_NOTE: dict[str, str] = {
    "en": "English written in LATIN script",
    "ru": "Russian written in CYRILLIC script",
    "uz": "Uzbek written in LATIN script",
    "uz-cyrl": "Uzbek written in CYRILLIC script",
}


def required_script_note(language: Any) -> str:
    """Name the exact script a language demands, for correction feedback."""

    code = str(getattr(language, "value", language) or "").strip().lower()
    return _REQUIRED_SCRIPT_NOTE.get(code, f"the script required by {code}")


def observed_script(text: str) -> str:
    """The script `text` is ACTUALLY written in.

    Reports what is there, not what should be — the whole point is to compare the
    two. 'unknown' when there are no cased letters at all (an empty or numeric
    plan), so a caller can tell "no evidence" apart from "wrong script".
    """
    if not text:
        return "unknown"
    cyr = sum(1 for ch in text if CYRILLIC_RANGE[0] <= ord(ch) <= CYRILLIC_RANGE[1])
    lat = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total = cyr + lat
    if total == 0:
        return "unknown"
    # A 0.20 floor: Latin medical abbreviations (NYHA, BNP), units and drug
    # brands legitimately sit inside Cyrillic prose.
    return "cyrillic" if (cyr / total) >= 0.20 else "latin"


# Machine identifiers, provenance, drug names/doses and source titles are not
# localized prose. Everything else in a generated plan is patient/clinician
# copy and must obey the requested script field by field.
_SCRIPT_EXEMPT_KEYS = frozenset(
    {
        # THE FIELD THAT EXISTS TO HOLD NAMES IN ANOTHER SCRIPT. Every entry in
        # `untranslated_terms` is, by definition, a published name the author was
        # required to keep in its original form, so scoring it against the
        # plan's expected script flags the field for doing its job: staging job
        # 1139ecc2 (Russian, 2026-09-07) reported `wrong-script fields:
        # untranslated_terms.7` about a correctly declared Latin drug name.
        "untranslated_terms",
        "actions",
        "approve_button",
        "claim_path",
        "section_keys",
        "decision",
        "dose",
        "dose_times",
        "evidence_level",
        "evidence_pmids",
        # Identifier lists the plan carries (DrugInteraction.evidence_ids /
        # patient_fact_ids, OmittedPlanSection.fact_ids): ids, never prose. They
        # were walked as prose, so the presentations asked for a "translation"
        # of every fact id and the four-language AUTHOR wire would have asked
        # the model to write one (2026-10-12).
        "evidence_ids",
        "patient_fact_ids",
        "fact_ids",
        "evidence_source",
        "exercise_id",
        "need_id",
        # Every plan row's server identity (domain/plan_rows, V5 + 4.1) and the
        # cross-phase link of a continued exercise (domain/phase_continuity, 4.4).
        "occurrence_id",
        "continues_occurrence",
        "frequency_code",
        "id",
        "medication",
        "origin",
        "output_language",
        "patient_id",
        "patient_name",
        "plan_status",
        "provider",
        "reject_button",
        "severity",
        "source",
        "start_date",
        "time",
        "trend_direction",
        "unit",
        "url",
        "verdict",
        "video_url",
    }
)
# Whole branches that are never authored prose. `case_facts` is server-owned
# (P1-T15): its rows are the layer-1 enums (category, presence, temporality,
# certainty, laterality) and the doctor's OWN sentence quoted verbatim
# (source_quote), in whatever script the doctor wrote. Scoring those against
# the plan's script reported `case_facts.N.source_quote` / `.presence` /
# `.category` as wrong-script on 52% of delivered staging plans and escalated
# every one of them for nothing (audit 2026-09-29).
# `registry_provenance` (REG-2) is the server's record of a registry row's id,
# version and catalogue labels: identifiers and the row's own English labels,
# not prose authored in the plan's language.
_SCRIPT_EXEMPT_BRANCHES = frozenset({"__meta", "claim_provenance", "case_facts", "registry_provenance"})

# Server finding rows carry an id, an upper-case code, a corpus key the UI
# localizes, and the server's own English diagnostic text. They are exempt at
# ANY depth (the hold presentation carries them under `source_provenance`,
# and the worker's self-check saw `findings.N.finding_id` / `.code` /
# `.message_key` as foreign-script fields), but only when the value has that
# shape: a clinical string that happens to sit under a key named `findings`
# is still the patient's copy and is still checked.
_FINDING_ROW_KEYS = frozenset({"finding_id", "code", "message_key", "kind", "rule_kind"})

# THE SERVER'S RESULT ENVELOPE (ledger CF-6). The job result wraps the authored
# plan in fields the server writes itself (jobs/worker._outcome_to_result):
# routing codes and the AI-disclosure code the UI localizes. Re-checking a
# stored result read `escalation_level`, `escalation_reasons.N.code` and
# `ai_disclosure.code` as wrong-script prose in every Cyrillic plan. Top level
# only, like `findings`: a clinical string nested under one of these names is
# still checked. tests/unit/test_language_gate_reads_only_authored_prose_in_its_own_language.py
# derives the envelope from the real result builder, so a new server field
# fails that test instead of a doctor's plan.
_SERVER_ENVELOPE_KEYS = frozenset({"escalation_level", "escalation_reasons", "ai_disclosure"})


def _is_server_finding_rows(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(row, dict) and (set(row) & _FINDING_ROW_KEYS) for row in value)
    )


# Exercise fields carrying CONTROLLED VOCABULARY: their values are a closed set of
# fixed Latin tokens fully specified by the domain model
# (entities.Exercise: laterality "left"|"right"|"bilateral",
#  assistance_level "independent"|"supervised"|"assisted"|"dependent",
#  weight_bearing "NWB"|"PWB"|"WBAT"|"FWB"). They are typed `str` rather than
# Literal, so no amount of type introspection finds them - they must be named.
#
# Script-checking them demanded Cyrillic from a field whose only legal values are
# Latin identifiers, which no output can satisfy: the writer would have to emit an
# invalid enum to pass the language gate. Every Russian and Uzbek-Cyrillic
# generation that populated these optional fields therefore retried until its
# budget was gone and died LANGUAGE_MISMATCH (live jobs 6e483a43 RU, 432df39d
# UZ-Cyrillic, 2026-08-30), while runs where the model happened to omit them
# passed - which is exactly why the failure looked stochastic.
#
# The same architectural condition as RC-19: two rules that cannot both hold.
#
# DERIVED, NOT HAND-MAINTAINED -- because the list is how this recurred.
#
# The three names below are typed `str` and genuinely must be named. But
# `media_state` was added later as
# `Literal["available", "not_required", "unavailable"]`, nobody added it here,
# and it reproduced this defect exactly: live job 881063ca (ru, 2026-09-02)
# authored a complete plan over 22.8 minutes and $2.78 and was rejected
# LANGUAGE_MISMATCH on ten paths, every one of them
# `phases.N.exercises.M.media_state`. English was unaffected because English
# plans are Latin throughout, so the bug was invisible in the language everyone
# tests first.
#
# A closed set of Latin identifiers cannot be written in Cyrillic: the model
# would have to emit an invalid enum to satisfy the language gate. Any field
# annotated `Literal[...]` of strings is such a set by construction, so it is
# now found by introspection. A controlled-vocabulary field added tomorrow is
# exempt the moment it is declared, and this cannot recur a third time.
def _literal_str_fields(model: Any) -> set[str]:
    """Field names on a pydantic model whose annotation is a Literal of strings."""

    import typing

    found: set[str] = set()
    for name, field in getattr(model, "model_fields", {}).items():
        ann = field.annotation
        for candidate in (ann, *typing.get_args(ann)):
            if typing.get_origin(candidate) is typing.Literal:
                if all(isinstance(v, str) for v in typing.get_args(candidate)):
                    found.add(name)
                    break
    return found


def _controlled_vocabulary() -> tuple[frozenset[str], frozenset[tuple[str | None, str]]]:
    """(names exempt everywhere, (parent key, name) pairs exempt only there).

    A name that is a closed Latin vocabulary on every model that declares it is
    exempt wherever it appears. A name that is a Literal on one model and free
    text on another is exempt ONLY under the parent key of the model that makes
    it a Literal, so the prose field of the same name is still checked.
    The 2026-09-02 premise ("ZERO Literal names also declared as free text") stopped
    holding: `reason` is a Literal on EvidenceGap and patient-facing prose on
    Supplement and FoodAvoid; `source` is a Literal on DrugInteraction and prose
    on EvidenceGap. Exempting by name alone would have silently stopped checking
    that diet and supplement prose (test_script_check_controlled_vocabulary).
    """
    # Named explicitly: typed `str`, so no introspection can find them.
    #   laterality        "left" | "right" | "bilateral"
    #   assistance_level  "independent" | "supervised" | "assisted" | "dependent"
    #   weight_bearing    "NWB" | "PWB" | "WBAT" | "FWB"
    named = {"laterality", "assistance_level", "weight_bearing"}
    try:
        import typing

        from pydantic import BaseModel

        from app.features.plan_generation.domain import entities

        literal_at: dict[str, set[str | None]] = {}
        prose: set[str] = set()
        seen: set[Any] = set()
        pending: list[tuple[Any, str | None]] = [
            (obj, None)
            for obj in vars(entities).values()
            if isinstance(obj, type) and issubclass(obj, BaseModel)
        ]
        while pending:
            model, parent = pending.pop()
            if (model, parent) in seen:
                continue
            seen.add((model, parent))
            literals = _literal_str_fields(model)
            for name, field in model.model_fields.items():
                if name in literals:
                    literal_at.setdefault(name, set()).add(parent)
                else:
                    prose.add(name)
                for ann in (field.annotation, *typing.get_args(field.annotation)):
                    for inner in (ann, *typing.get_args(ann)):
                        if isinstance(inner, type) and issubclass(inner, BaseModel):
                            pending.append((inner, name))
        everywhere = {name for name in literal_at if name not in prose}
        # A colliding name is exempt only under a named parent. A standalone
        # model is also seeded with parent None; its fields at the top level of a
        # walk would be indistinguishable from any other object's.
        root_literals = _literal_str_fields(getattr(entities, "GeneratedPlan", None))
        pairs = {
            (parent, name)
            for name, parents in literal_at.items()
            if name in prose
            for parent in parents
            if parent is not None or name in root_literals
        }
        return frozenset(named | everywhere), frozenset(pairs)
    except Exception:  # noqa: BLE001 - never let introspection break the gate
        return frozenset(named), frozenset()


_CONTROLLED_VOCABULARY_KEYS, _CONTROLLED_VOCABULARY_PAIRS = _controlled_vocabulary()


def _parent_key(path: tuple[str, ...]) -> str | None:
    """The field that holds the current object: the last non-index key of `path`."""
    for key in reversed(path):
        if not key.isdigit():
            return key
    return None


def prose_key_exempt(path: tuple[str, ...], name: str) -> bool:
    """Whether the key `name`, under the keys `path` (list indices as digits or
    any non-key marker), holds no localized prose: the key half of the ONE
    definition `walk_prose_fields` applies to a value and the author wire
    (llm_functions.with_four_language_texts) applies to a schema. A list of
    server finding rows is the only value-dependent exemption; no author
    schema carries one (findings are server-owned)."""
    return (
        name in _SCRIPT_EXEMPT_BRANCHES
        or name in _SCRIPT_EXEMPT_KEYS
        or name in _CONTROLLED_VOCABULARY_KEYS
        or (_parent_key(path), name) in _CONTROLLED_VOCABULARY_PAIRS
        # Findings are server-owned verification diagnostics; the UI
        # localizes message_key. Their IDs and diagnostic detail are
        # not clinical prose authored in the requested language,
        # wherever the rows sit (see _is_server_finding_rows).
        or (not path and name == "findings")
        or (not path and name in _SERVER_ENVELOPE_KEYS)
    )


def walk_prose_fields(data: Any) -> list[tuple[str, str]]:
    """Every human-facing string in *data*, as (dotted path, value).

    ONE definition of "which fields carry localized prose", shared by the script
    gate and the language gate below. Duplicating the exemption sets let the two
    questions disagree about the same field, which is how a field could be
    exempt from one check and not the other.
    """

    found: list[tuple[str, str]] = []

    def walk(value: Any, path: tuple[str, ...] = ()) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                name = str(key)
                if prose_key_exempt(path, name) or (name == "findings" and _is_server_finding_rows(child)):
                    continue
                walk(child, (*path, name))
            return
        if isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, (*path, str(index)))
            return
        if isinstance(value, str) and value.strip():
            found.append((".".join(path), value))

    walk(data)
    return found


# WHICH LANGUAGE A FIELD IS WRITTEN IN IS THE VERIFIER'S JUDGEMENT (owner spec
# 2026-10-04; audit X1-X3). A word list (`language_detect._EN_MARKERS`,
# `_UZ_MARKERS`, `is_probably_english`) and a letter list
# (`_RUSSIAN_ONLY_LETTERS`, `_other_cyrillic_language`) judged it here: hardcoded
# language knowledge, which flagged a Russian sentence by the letter ы and an
# English one by counting "the" and "and". They are gone. Call 3 returns
# LANGUAGE_MEANING_ERROR per claim and the pipeline repairs or withholds that
# leaf; the server keeps only the whole-script contract below
# (`script_mismatch_paths`, Latin vs Cyrillic by Unicode range).


def _without_declared_proper_names(text: str, declared: Any) -> str:
    """Mask exact published-name spans, not their words elsewhere in prose.

    Case 7 kept Timed Up and Go / Berg Balance Scale inside correct Cyrillic
    prose. Counting their English function words mislabeled that entire field.
    The declaration is bounded and must have proper-name shape; an English
    instruction cannot exempt itself by appearing in untranslated_terms.
    """
    if not isinstance(declared, (list, tuple)):
        return text
    for term in declared[:24]:
        if not isinstance(term, str) or not 2 <= len(term.strip()) <= 120:
            continue
        phrase = term.strip()
        words = re.findall(r"[A-Za-z]+", phrase)
        if not words or len(words) > 8:
            continue
        capitals = sum(word[0].isupper() for word in words)
        if capitals * 2 < len(words):
            continue
        if any(word.islower() and len(word) > 3 for word in words):
            continue
        text = re.sub(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", " ", text)
    return text


def script_mismatch_paths(
    data: Any, language: PlanLanguage, *, strict: bool = False
) -> list[str]:
    """Return human-facing fields written in a script other than requested.

    Aggregate ratios hid the live defect this guards: a long Uzbek-Latin plan
    contained a Cyrillic phase name and goal, yet the Latin majority made the
    whole JSON pass. Latin contracts are exact after identifier/provenance
    exemptions; Cyrillic contracts retain the established tolerance for Latin
    abbreviations and brands inside otherwise Cyrillic prose.

    A LATIN VALUE IN A CYRILLIC PLAN IS WRONG ONLY IF IT HOLDS A WORD (ledger
    E-F5). A whole value "SpO2", "BP" or "RPE 11-13" is an abbreviation, unit
    or code by SHAPE (`_NOT_PROSE`), and a published name the author declared
    in `untranslated_terms` is the contract kept; neither is a wrong-script
    field. Any other Latin word, capitalised or not ("Weeks 3-6", "Straight
    Leg Raise"), still is. Flagging abbreviations reported a correct plan
    `language_inconsistent` and escalated it `plan_self_check_failed`.
    `strict=True` asks the bare script question, for catalogue data that has
    no declarations (registry display names).
    """

    expected = expected_script(language)
    declared = data.get("untranslated_terms") if isinstance(data, dict) else None
    declared = declared if isinstance(declared, list) else None
    mismatches: list[str] = []

    for path, value in walk_prose_fields(data):
        observed = observed_script(value)
        if observed == "unknown":
            continue
        if expected == "latin":
            wrong = any(CYRILLIC_RANGE[0] <= ord(ch) <= CYRILLIC_RANGE[1] for ch in value)
        else:
            wrong = observed != "cyrillic" and (
                strict
                or any(
                    not _NOT_PROSE.match(token)
                    for token in _LATIN_WORD.findall(
                        _without_declared_proper_names(value, declared or [])
                    )
                )
            )
        if wrong:
            mismatches.append(path)
    return mismatches


# A Latin token that is plausibly NOT prose: an abbreviation, a unit, a code, a
# brand or a measurement. Deliberately STRUCTURAL, never a clinical dictionary —
# the platform must not grow hidden clinical rule tables, so this reasons about
# the shape of a token, not its meaning.
_NOT_PROSE = re.compile(
    r"""^(?:
          .{1,3}                 # short: mg, ml, EF, BNP, II, kg
        | [^a-z]+                # no lowercase at all: NYHA, ICD, MRC, ADL
        | .*\d.*                 # carries a digit: ICD-10, SpO2, COVID19
        | .*[./@\\].*             # code-like punctuation: AHA/ASA, a.m.
      )$""",
    re.VERBOSE,
)

_CYRILLIC_WORD = re.compile(r"[\u0400-\u04FF]{2,}")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'\u2019-]*")


# LATIN LETTERS THAT ARE THE SAME GLYPH AS A CYRILLIC ONE. Orthography, not
# vocabulary: each pair renders identically and differs only in codepoint, which
# is why a word can be broken without looking broken. Used only to repair a word
# that is otherwise entirely Cyrillic.
_HOMOGLYPHS: dict[str, str] = {
    "a": "\u0430",  # а
    "c": "\u0441",  # с
    "e": "\u0435",  # е
    "o": "\u043e",  # о
    "p": "\u0440",  # р
    "x": "\u0445",  # х
    "y": "\u0443",  # у
    "A": "\u0410",
    "C": "\u0421",
    "E": "\u0415",
    "O": "\u041e",
    "P": "\u0420",
    "X": "\u0425",
    "Y": "\u0423",
    "B": "\u0412",
    "H": "\u041d",
    "K": "\u041a",
    "M": "\u041c",
    "T": "\u0422",
}

# A word, for this purpose, is a run of letters and digits. The hyphen SPLITS:
# "HADS-депрессия" is an acronym beside a Cyrillic word, not one broken token,
# and production job 84d52988 wrote exactly that legitimately.
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def mixed_script_words(text: str) -> list[str]:
    """Tokens containing BOTH Cyrillic and Latin letters, in order, deduplicated.

    These are broken words, not foreign ones. `foreign_prose_words` could only
    see the Latin half and reported production job 57d5ffa5's "амaliy" as an
    untranslated term, which sent the reader after a translation problem that
    did not exist.
    """
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for token in _WORD.findall(text):
        if len(token) < 2:
            continue
        if _CYRILLIC_WORD.search(token) and _LATIN_WORD.search(token):
            if token not in seen:
                seen.add(token)
                found.append(token)
    return found


def repair_homoglyphs(text: str) -> tuple[str, list[str]]:
    """Fold Latin lookalikes inside an otherwise-Cyrillic word. Returns the text
    and the tokens repaired.

    Only unambiguous words are touched: every Latin character in the token must
    be a homoglyph, and the token must already contain Cyrillic. "билaкни" (one
    Latin 'a' among six Cyrillic letters) becomes "билакни"; "амaliy" is left
    alone, because 'l', 'i' and 'y' have no Cyrillic lookalike and inventing one
    would be transliteration, which is a language decision and not the server's.
    """
    if not text:
        return text, []
    repaired: list[str] = []
    seen: set[str] = set()

    def fold(match: "re.Match[str]") -> str:
        token = match.group(0)
        if len(token) < 2 or not _CYRILLIC_WORD.search(token):
            return token
        latin = [ch for ch in token if ch.isascii() and ch.isalpha()]
        if not latin or any(ch not in _HOMOGLYPHS for ch in latin):
            return token
        if token not in seen:
            seen.add(token)
            repaired.append(token)
        return "".join(
            _HOMOGLYPHS.get(ch, ch) if ch.isascii() and ch.isalpha() else ch for ch in token
        )

    return _WORD.sub(fold, text), repaired


def declared_latin_tokens(text: str, declared: Sequence[str] | None) -> set[str]:
    """The lowercase Latin tokens a plan DECLARED it had to keep in Latin.

    Honoured only where the declared term actually appears in the plan's own
    text, so a declaration cannot exempt a word the plan never kept. The list is
    the model's, for this plan, and it is on the record — which is what keeps a
    table of clinical instrument names out of this file.
    """
    if not declared or not text:
        return set()
    haystack = text.casefold()
    out: set[str] = set()
    for term in list(declared)[:24]:
        phrase = str(term or "").strip()
        if len(phrase) < 2 or phrase.casefold() not in haystack:
            continue
        for token in _LATIN_WORD.findall(phrase):
            if token.islower() and len(token) >= 4:
                out.add(token.casefold())
    return out


_UNIT_AFTER_NUMBER = re.compile(r"\d[\s ]?([A-Za-z]{1,4})(?![A-Za-z])")
_UNIT_BY_SLASH = re.compile(r"(?<![A-Za-z])([A-Za-z]{1,4})/|/([A-Za-z]{1,4})(?![A-Za-z])")


def measurement_unit_tokens(text: str) -> set[str]:
    """Latin tokens that are units BY SHAPE AND POSITION, never by vocabulary.

    STAGING 2026-10-15/16: every plan's self-check reported `foreign prose
    words: mmol`. A short (<= 4 letters) Latin token that directly follows a
    number ("6,5 mmol", "500 mg") or is joined by "/" to another ("mmol/L",
    "mg/dl") is a measurement; a longer word after a number ("2 weeks") is
    still prose. Casefolded, for the same comparison `declared_latin_tokens`
    feeds."""
    found: set[str] = set()
    for match in _UNIT_AFTER_NUMBER.finditer(text or ""):
        found.add(match.group(1).casefold())
    for match in _UNIT_BY_SLASH.finditer(text or ""):
        found.add((match.group(1) or match.group(2)).casefold())
    return found


def _prose_shaped(token: str) -> bool:
    """A Latin token shaped like ordinary prose: four or more characters, all
    lowercase, no digit, no code punctuation. Anything else is an abbreviation,
    a unit, a code or a capitalised proper noun (see `foreign_prose_words`)."""
    return len(token) >= 4 and token.islower() and not _NOT_PROSE.match(token)


def undeclared_prose_words(text: str, declared: Sequence[str] | None = None) -> list[str]:
    """The Latin prose words in *text* that the author did not declare it kept.

    For a value that is Latin THROUGHOUT, which `foreign_prose_words` never
    reads because it looks only inside Cyrillic fragments: it tells a name the
    author had to keep ("Berg Balance Scale", "SpO2", "RPE 11-13") from a
    sentence it failed to translate. Shape and declaration only, no vocabulary.
    """
    exempt = declared_latin_tokens(text, declared) | measurement_unit_tokens(text)
    return [
        token
        for token in _LATIN_WORD.findall(text or "")
        if _prose_shaped(token) and token.casefold() not in exempt
    ]


def foreign_prose_words(
    text: str, language: PlanLanguage, declared: Sequence[str] | None = None
) -> list[str]:
    """Latin PROSE words sitting inside Cyrillic-language text.

    The script check above compares dominant script and tolerates 20% Latin so
    that BNP, NYHA, ICD-10 and drug brands do not fail a legitimate plan. That
    tolerance is right, and it is also why a stray English word survives it:
    measured on a real production plan, "reassessment" sat inside a Russian
    phase duration while the check reported consistent=True, mismatches=[].

    So this measures a different thing. It reports only tokens that look like
    ordinary prose — four or more characters, containing lowercase, no digits,
    no code punctuation — and only inside text that is genuinely Cyrillic. An
    abbreviation, a unit, a dose or a brand is excluded by shape, so no clinical
    vocabulary is encoded here and none has to be maintained.

    Returns the offending words, deduplicated, in order of appearance. Empty for
    Latin-script languages, where a Latin word is not evidence of anything.
    """
    if not text or language in (PlanLanguage.EN, PlanLanguage.UZ):
        return []

    exempt = declared_latin_tokens(text, declared) | measurement_unit_tokens(text)
    found: list[str] = []
    seen: set[str] = set()
    # Sentence-level, so a Latin-only line (a URL, a citation, an exercise code)
    # is not judged against a Cyrillic expectation it was never part of.
    for fragment in re.split(r"[.;\n]", text):
        if not _CYRILLIC_WORD.search(fragment):
            continue
        for token in _LATIN_WORD.findall(fragment):
            # A CAPITALISED Latin token inside Cyrillic prose is a proper
            # noun that legitimately stays Latin — a drug brand (Aspirin), a
            # scale, a device, a trial name. Only lowercase tokens are prose.
            # This is the structural line that keeps a brand dictionary — a
            # hidden clinical rule table — out of the codebase, at the cost of
            # missing a wrong-language sentence that opens with a capital.
            # Under-reporting is the safe direction: a false flag on every drug
            # name would make the signal worthless.
            if not _prose_shaped(token):
                continue
            # A NAME THE AUTHOR WAS REQUIRED TO KEEP. Capitalisation identifies
            # most of them ("Berg Balance Scale"), and a lowercase one does not
            # differ from leaked prose by any structural signal: measured on the
            # three cases side by side, the legitimate "6-minute walk test"
            # flags THREE tokens while the single leaked word this check was
            # written for flags ONE, so no threshold separates them. The author
            # declares them instead.
            if token.casefold() in exempt:
                continue
            key = token.lower()
            if key not in seen:
                seen.add(key)
                found.append(token)
    return found
