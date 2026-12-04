"""Versioned text-only views of one immutable, independently verified plan.

Translations cannot prescribe, change identifiers or fill missing content. A
structurally valid translation is still UNVERIFIED until an independent check
accepts every text pair. No presentation request regenerates a plan.

At generation the four presentations are DERIVED from the three paid calls
(`derive_presentations`): the author writes each English text with its three
translations and the verifier judges them in its one call. A doctor's edit is
propagated by `presentation_propagation`: no request when no presented sentence
changed, otherwise one translation and one independent check.
"""

from __future__ import annotations

from copy import deepcopy
import functools
import hashlib
import json
import logging
import math
import re
from decimal import Decimal
from typing import Any, Mapping

from app.features.plan_generation.domain.entities import PlanLanguage


logger = logging.getLogger(__name__)

MASTER_CONTRACT = "clinical_master/1"
PRESENTATION_CONTRACT = "plan_presentations/1"
# THE PRESENTATIONS COME FROM THE THREE CALLS (owner, 2026-10-09): derived at
# generation, two requests at most for a doctor edit (presentation_propagation).
PRESENTATION_SCHEDULING_CONTRACT = "three-call-derived/1"
# The plan languages, master first, from the one canonical type.
LANGUAGES = tuple(language.value for language in PlanLanguage)

# TOKENS A PRESENTATION NEEDS PER ENGLISH TOKEN, the largest measured on reviewed
# clinical text: the registry's 2,409 instructions held in all four languages
# (preview 2026-10-07, the engine's own tokenizer): ru max 2.77 (p99 2.34),
# uz (Latin) max 3.64 (p99 2.78), uz-cyrl max 3.83 (p99 3.19). A translation's
# output ceiling is its source's tokens times its language's bound; the ceiling
# used to be the source's CHARACTERS times two, read as tokens, so every
# translation reserved the 24,576-token wire cap (preview: 9,592 measured).
PRESENTATION_TOKEN_EXPANSION = {"ru": 2.8, "uz": 3.7, "uz-cyrl": 3.9}
# One verification item ("path": true) per path and language, measured at
# most ~2.2 visible tokens; 6 is the bound, plus the envelope.
VERIFICATION_TOKENS_PER_ITEM = 6
VERIFICATION_ENVELOPE_TOKENS = 256
TRANSLATION_ENVELOPE_TOKENS = 64


def wrong_script(source: str, translation: str, language: str) -> bool:
    """A translation written in the other script (preview 2026-10-07: one uz-cyrl
    answer of 26 came back in Latin, 21 sentences). A translation identical to its
    English source (a code, a drug name) carries no script of its own."""
    from app.features.plan_generation.infrastructure.language_check import expected_script, observed_script

    if translation.strip() == source.strip():
        return False
    observed = observed_script(translation)
    return observed != "unknown" and observed != expected_script(PlanLanguage(language))


def presented_text(text: Any, language: str, declared: Any = ()) -> Any:
    """A presentation text as it is stored: Uzbek Latin written with its letters.

    R-L1: the worker normalises Uzbek Latin only for a plan whose language is
    "uz"; with the English master that is never the case, so derived uz texts
    kept ASCII ' or U+2019 for oʻ/gʻ. Every uz text is normalised here as it
    enters a READY row (before the row's revision and the artifact signature are
    computed). Characters only, never meaning; spans the author declared as
    published Latin (`untranslated_terms`) keep their bytes; other languages
    are returned unchanged.
    """
    if language != PlanLanguage.UZ.value or not isinstance(text, str):
        return text
    from app.core.uzbek_orthography import normalise_uzbek_latin

    keep = tuple(term for term in declared if isinstance(term, str)) if isinstance(declared, (list, tuple)) else ()
    return normalise_uzbek_latin(text, keep)


UNTRANSLATED_REASON = "The translation is the untranslated English source."


def untranslated_copy(source: str, translation: str, declared: Any = (), language: str | None = None) -> bool:
    """A presented text that IS its English source while that source holds prose.

    Identity is legitimate for what carries no language of its own - a code, a
    unit, an abbreviation, a name the author declared in `untranslated_terms` -
    and `wrong_script` exempts it for that reason. It is not legitimate for
    prose: an English sentence returned unchanged is the silent English
    fallback (W4). A Cyrillic locale applies the server's one whole-script rule
    for authored prose (`script_mismatch_paths`, the generation gate's own); in
    Uzbek Latin, where no script differs, the structural prose shape
    (`undeclared_prose_words`). Shape, script and the plan's own declarations
    only - never a vocabulary.
    """
    from app.features.plan_generation.infrastructure.language_check import (
        expected_script, script_mismatch_paths, undeclared_prose_words,
    )

    if translation.strip() != source.strip():
        return False
    names = [term for term in declared if isinstance(term, str)] if isinstance(declared, (list, tuple)) else []
    if language is not None and expected_script(PlanLanguage(language)) == "cyrillic":
        return bool(script_mismatch_paths({"text": translation, "untranslated_terms": names}, PlanLanguage(language)))
    return bool(undeclared_prose_words(source, names))


# A flagged sentence's reason: at most ~80 tokens, reserved for at most this
# share of the judged items (measured flag rates 1.8-6.4%, preview 2026-10-07).
VERIFICATION_ISSUE_TOKENS = 80
VERIFICATION_ISSUE_SHARE = 0.15


def verification_visible_tokens(items: int) -> int:
    """The visible output a fidelity check of `items` (path, language) pairs can need."""
    issues = math.ceil(items * VERIFICATION_ISSUE_SHARE) * VERIFICATION_ISSUE_TOKENS
    return items * VERIFICATION_TOKENS_PER_ITEM + VERIFICATION_ENVELOPE_TOKENS + issues
TRANSLATE_STAGE = "translate_plan_presentations"
VERIFY_STAGE = "verify_plan_presentations"
# The largest source one edit propagation translates (presentation_propagation).
MAX_SOURCE_CHARS = 36000
MIN_ADAPTER_SECONDS = 25.0
# A number in prose, with the grouping each presented locale writes: "1,000"
# (en), "1 000" with a space, no-break or narrow no-break space (ru, uz), and a
# decimal point or comma ("0.5" / "0,5").
_NUMERIC_FRAGMENT = r"(?:\d{1,3}(?:[ \u00a0\u202f,]\d{3})+|\d+)(?:[.,]\d+)?"
# Keep existing sign/range behavior, while also reading digits embedded in
# codes/identifiers. Their full semantic identity still belongs to VERIFY.
_NUMBERS = re.compile(r"(?<!\w)[+-]?" + _NUMERIC_FRAGMENT + "|" + _NUMERIC_FRAGMENT)
def content_revision(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def presentation_revision(master_revision: str, language: str, texts: Any,
                          numeric_evidence: Any = None) -> str:
    parts = [master_revision, language, texts]
    if numeric_evidence:
        parts.append(numeric_evidence)
    return content_revision(parts)


def _plan_schema() -> dict[str, Any]:
    from app.features.plan_generation.domain.entities import GeneratedPlan
    return GeneratedPlan.model_json_schema()


def _declared_string_paths(plan: Mapping[str, Any]) -> set[str]:
    """Public decorations cannot expand a translator's typed field authority."""
    root = _plan_schema()
    found = set()

    def walk(value: Any, schema: Mapping[str, Any], path: str) -> None:
        if "$ref" in schema:
            resolved = root
            for key in str(schema["$ref"]).removeprefix("#/").split("/"):
                resolved = resolved[key]
            walk(value, resolved, path)
            return
        for key in ("anyOf", "oneOf", "allOf"):
            if key in schema:
                for option in schema[key]:
                    walk(value, option, path)
                return
        if isinstance(value, dict):
            for key, child in value.items():
                child_schema = (schema.get("properties") or {}).get(key)
                if isinstance(child_schema, dict):
                    walk(child, child_schema, f"{path}.{key}" if path else key)
        elif isinstance(value, list) and isinstance(schema.get("items"), dict):
            for index, child in enumerate(value):
                walk(child, schema["items"], f"{path}.{index}")
        elif isinstance(value, str) and "enum" not in schema and "const" not in schema:
            kind = schema.get("type")
            if kind == "string" or isinstance(kind, list) and "string" in kind:
                found.add(path)

    walk(plan, root, "")
    return found


def _declared_string_leaf(keys: tuple[str, ...]) -> bool:
    """`_declared_string_paths` for a path instead of a value: whether the plan
    entity declares a (non-enum, non-const) string at `keys` (digits index lists)."""
    root = _plan_schema()

    def walk(schema: Mapping[str, Any], rest: tuple[str, ...]) -> bool:
        if "$ref" in schema:
            resolved: Any = root
            for key in str(schema["$ref"]).removeprefix("#/").split("/"):
                resolved = resolved[key]
            return walk(resolved, rest)
        for key in ("anyOf", "oneOf", "allOf"):
            if key in schema:
                return any(walk(option, rest) for option in schema[key] if isinstance(option, Mapping))
        if not rest:
            kind = schema.get("type")
            return ("enum" not in schema and "const" not in schema
                    and (kind == "string" or isinstance(kind, list) and "string" in kind))
        head, tail = rest[0], rest[1:]
        if head.isdigit():
            items = schema.get("items")
            return isinstance(items, Mapping) and walk(items, tail)
        child = (schema.get("properties") or {}).get(head)
        return isinstance(child, Mapping) and walk(child, tail)

    return walk(root, keys)


# MedicationScheduleEntry.time: a human-facing label the key walk exempts and
# `presentation_texts` recovers (unless it is an exact clock time).
_TIME_LABEL = ("medication_schedule", "0", "time")
_CLOCK_TIME = re.compile(r"\s*\d{1,2}:\d{2}\s*(?:AM|PM)?\s*", re.I)


def presentable_path(keys: Any) -> bool:
    """Whether a plan leaf at `keys` is a presented text, decided by its PATH.

    The schema half of the one definition `presentation_texts` applies to a
    plan value: the same key exemptions (language_check.prose_key_exempt, the
    walk `walk_prose_fields` uses), the same declared-string authority
    (`_declared_string_paths`) and the same medication time label. List
    indices may be given as digits or "*". What `presentation_texts` adds on a
    value is only the value's own condition: a blank string and an exact clock
    time are not presented. The AUTHOR wire (llm_functions.with_four_language_texts)
    writes exactly these leaves in four languages.
    """
    return _presentable(tuple("0" if str(key) == "*" or str(key).isdigit() else str(key) for key in keys))


@functools.lru_cache(maxsize=4096)
def _presentable(path: tuple[str, ...]) -> bool:
    """`presentable_path` of a normalized path: a pure function of the entity schema."""
    from app.features.plan_generation.infrastructure.language_check import prose_key_exempt

    if not path or not _declared_string_leaf(path):
        return False
    if path == _TIME_LABEL:
        return True
    return not any(prose_key_exempt(path[:index], key) for index, key in enumerate(path) if not key.isdigit())


def presented_value(keys: Any, value: Any) -> bool:
    """The value half: a presentable path's text is presented when it is not blank
    and, for the medication time label, not an exact clock time."""
    if not isinstance(value, str) or not value.strip():
        return False
    path = tuple("0" if str(key) == "*" or str(key).isdigit() else str(key) for key in keys)
    return not (path == _TIME_LABEL and _CLOCK_TIME.fullmatch(value))


def presentation_texts(plan: Mapping[str, Any]) -> dict[str, str]:
    from app.features.plan_generation.infrastructure.language_check import walk_prose_fields

    texts = dict(walk_prose_fields(plan))
    # MedicationScheduleEntry.time is a human-facing label; exact dose_times
    # remain scheduling authority. The script walk exempts both, so recover
    # only this typed label rather than translating arbitrary control fields.
    for index, medication in enumerate(plan.get("medication_schedule") or []):
        value = medication.get("time") if isinstance(medication, dict) else None
        if isinstance(value, str) and value.strip() and not _CLOCK_TIME.fullmatch(value):
            texts[f"medication_schedule.{index}.time"] = value
    allowed = _declared_string_paths(plan)
    return {path: text for path, text in texts.items() if path in allowed}


def _registry_bindings(plan: Mapping[str, Any], rows: Any) -> dict[str, Any]:
    from .registry_naming import registry_display_name
    from app.core.exercise_locale import stored_instruction

    registry = {str(row.exercise_id): row for row in rows}
    bindings = {}
    for pi, phase in enumerate(plan.get("phases") or []):
        for ei, exercise in enumerate(phase.get("exercises") or []):
            identifier = str(exercise.get("exercise_id") or "")
            if not identifier:
                continue
            row = registry.get(identifier)
            digest = str(getattr(row, "registry_content_sha256", "") or "")
            for field in ("name", "instructions"):
                if not isinstance(exercise.get(field), str) or not exercise[field].strip():
                    continue
                texts = {
                    lang: (registry_display_name(row, lang) if field == "name"
                           else stored_instruction(getattr(row, "instructions", None), lang))
                    for lang in LANGUAGES
                }
                bound = bool(row is not None and digest and texts["en"] == exercise[field])
                bindings[f"phases.{pi}.exercises.{ei}.{field}"] = {
                    "registry_id": identifier, "registry_content_sha256": digest,
                    "state": "BOUND" if bound else "MISSING",
                    "text_by_language": texts if bound else {},
                }
    return bindings


def _master_revision(plan: Mapping[str, Any], bindings: Mapping[str, Any],
                     localized_edit: Mapping[str, Any] | None = None) -> str:
    if localized_edit:
        # A master holding a doctor's not-yet-normalized sentences is a different
        # revision from any English master, and its pending text is signed with it.
        return content_revision({"plan": plan, "registry_text_bindings": bindings,
                                 LOCALIZED_EDIT_KEY: localized_edit})
    return content_revision({"plan": plan, "registry_text_bindings": bindings}) if bindings else content_revision(plan)


# A DOCTOR EDITS IN THE LANGUAGE THEY READ (requirement 1). Sentences the doctor
# changed in a presentation are held here, verbatim and with their language,
# until a presentation refresh translates them into the English master and an
# independent check confirms the English keeps their meaning. While this key is
# present no presentation of the master is current - not even English, whose
# changed sentences are not English yet - so nothing pending can be approved,
# delivered or shown as a verified translation.
LOCALIZED_EDIT_KEY = "localized_edit"


def pending_localized_edit(master: Mapping[str, Any]) -> dict[str, Any] | None:
    """The doctor's sentences awaiting normalization into English, or None."""
    value = master.get(LOCALIZED_EDIT_KEY) if isinstance(master, Mapping) else None
    return dict(value) if isinstance(value, Mapping) and value else None


def master_revision_of(master: Mapping[str, Any]) -> str:
    """The revision `master` must carry: plan, registry bindings and any pending edit."""
    return _master_revision(master.get("plan") or {}, master.get("registry_text_bindings") or {},
                            pending_localized_edit(master))


# SERVER-OWNED REVIEW RECORDS ARE NOT CLINICAL MASTER CONTENT. Verification
# findings are the server's records about the plan: re-identified when their
# subject changes (review_binding), never translated (no presented path), never
# authored. A copy frozen inside the master overrode the live record on every
# projection - read, approval, write - so a re-identified finding was shown and
# decided under its retired id (candidate b7a64ef: stored 6de34d2e998b, read
# c4dose000001). One source of truth: the stored result.
SERVER_OWNED_RESULT_FIELDS = frozenset({"findings"})


def clinical_body(plan: Mapping[str, Any]) -> dict[str, Any]:
    """`plan` without the server-owned review records the master never holds."""
    return {key: value for key, value in dict(plan).items() if key not in SERVER_OWNED_RESULT_FIELDS}


def make_master(plan: Mapping[str, Any], registry_rows: Any = ()) -> dict[str, Any]:
    body = deepcopy(clinical_body(plan))
    bindings = _registry_bindings(body, registry_rows)
    return {"contract_version": MASTER_CONTRACT, "language": "en",
            "revision": _master_revision(body, bindings), "plan": body,
            "registry_text_bindings": bindings}


def revise_master(plan: Mapping[str, Any], previous_master: Mapping[str, Any],
                  registry_rows: Any = ()) -> dict[str, Any]:
    """A doctor edit keeps exact, unchanged stored registry text bindings and binds
    the registry rows it was given (the exercises the doctor selected)."""
    revised = make_master(plan, registry_rows)
    before = presentation_texts(previous_master.get("plan") or {})
    after = presentation_texts(plan)
    previous = previous_master.get("registry_text_bindings") or {}
    for path, binding in revised["registry_text_bindings"].items():
        prior = previous.get(path)
        if (binding.get("state") != "BOUND" and isinstance(prior, dict) and before.get(path) == after.get(path)
                and prior.get("registry_id") == binding["registry_id"]):
            revised["registry_text_bindings"][path] = deepcopy(prior)
    revised["revision"] = _master_revision(revised["plan"], revised["registry_text_bindings"])
    return revised


def _reviewed_paths(master: Mapping[str, Any]) -> set[str]:
    """Paths whose English is exactly a reviewed registry text (state BOUND).

    Only those are presented from the registry's stored translations. Any other
    binding names a text that is not the registry's - the doctor edited it, or no
    registry row was bound - so it is authored English, translated and verified
    like every other sentence (locale audit D3/D4: one edited instruction used to
    close every presented language)."""
    return {path for path, binding in (master.get("registry_text_bindings") or {}).items()
            if isinstance(binding, dict) and binding.get("state") == "BOUND"}


def _authored_texts(master: Mapping[str, Any]) -> dict[str, str]:
    registry_paths = _reviewed_paths(master)
    return {path: text for path, text in presentation_texts(master["plan"]).items() if path not in registry_paths}


# THE PLAN'S OWN REVIEWED WORDING IS ITS TERMINOLOGY. Each translation call used
# to see only its English sentences, so a rehab term with no one-word equivalent
# was rendered anew in every sentence - "weight-bearing" as weight loss,
# "armrests" as crutches - beside the registry's reviewed text for the same
# exercise on the same screen. Preview A/B 2026-10-07 (4 flagged chunks, 2 runs,
# same checker): 23 flagged sentences without this reference, 7 with it, no
# added latency (roots/evidence-2026-10-07/ab-registry-reference.json).
def _stored_locale(master: Mapping[str, Any], language: str) -> dict[str, str]:
    texts = {}
    bindings = master.get("registry_text_bindings") or {}
    for path in _reviewed_paths(master):
        binding = bindings[path]
        text = (binding.get("text_by_language") or {}).get(language)
        # A reviewed text without its reviewed translation is never synthesized.
        if not binding.get("registry_content_sha256") or not text:
            raise ValueError("registry locale unavailable")
        texts[path] = text
    return texts


def empty_presentations(master: Mapping[str, Any], requested: str) -> dict[str, Any]:
    if requested not in LANGUAGES:
        raise ValueError("unsupported presentation language")
    revision = str(master["revision"])
    rows = {lang: {"language": lang, "state": "READY" if lang == "en" else "MISSING",
                   "master_revision": revision, "revision": content_revision([revision, lang, {}]),
                   "text_by_path": {}, "reason": "canonical_english" if lang == "en" else "not_attempted"}
            for lang in LANGUAGES}
    return {"contract_version": PRESENTATION_CONTRACT, "scope": "plan_body",
            "requested_language": requested, "displayed_language": "en",
            "master_revision": revision, "presentations": rows}


TYPED_COPY_REASON = "server_typed_copy"


def typed_presentations(master: Mapping[str, Any], requested: str,
                        typed: Mapping[str, Mapping[str, str]]) -> dict[str, Any] | None:
    """Every locale of a body whose authored texts are all the server's typed copy.

    A doctor draft's body holds no model-authored text: its one sentence is the
    typed cause (review_localization._TEXT), reviewed in all four languages. Its
    presentations are that copy, selected by code - nothing is translated, so
    there is nothing to verify and no provider is called. None when any authored
    path is not typed copy, or the master's English is not exactly the typed
    English (then the body is presented like any other plan).
    """
    source = _authored_texts(master)
    if not source or any(path not in typed or typed[path].get("en") != text for path, text in source.items()):
        return None
    result = empty_presentations(master, requested)
    for lang in LANGUAGES[1:]:
        row = result["presentations"][lang]
        try:
            _stored_locale(master, lang)
        except ValueError:
            row.update(state="MISSING", reason="registry_locale_unavailable")
            continue
        texts = {path: presented_text(str(typed[path].get(lang) or ""), lang) for path in source}
        try:
            _validate_text_map(source, texts, language=lang, check_language=False)
        except ValueError:
            row.update(state="MISSING", reason="typed_copy_unavailable", text_by_path={})
            continue
        row.update(state="READY", reason=TYPED_COPY_REASON, text_by_path=texts,
                   revision=content_revision([master["revision"], lang, texts]))
    if result["presentations"][requested]["state"] == "READY":
        result["displayed_language"] = requested
    return result


def _replace_text(plan: dict[str, Any], path: str, text: str) -> None:
    parts = path.split(".")
    node: Any = plan
    for part in parts[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    if isinstance(node, list):
        node[int(parts[-1])] = text
    else:
        node[parts[-1]] = text


def materialize_presentation(master: Mapping[str, Any], presentation: Mapping[str, Any],
                             *, expected_language: str) -> dict[str, Any]:
    # Bind the selected map key to the signed row, not merely the row to itself.
    # Otherwise a valid English row copied under "ru" can authorize Russian delivery.
    if not isinstance(master, Mapping) or not isinstance(presentation, Mapping):
        raise ValueError("invalid presentation contract")
    if expected_language not in LANGUAGES or presentation.get("language") != expected_language:
        raise ValueError("presentation language mismatch")
    if master.get("contract_version") != MASTER_CONTRACT or master.get("language") != "en":
        raise ValueError("invalid clinical master")
    plan = master.get("plan")
    if not isinstance(plan, dict) or master_revision_of(master) != master.get("revision"):
        raise ValueError("master revision mismatch")
    if pending_localized_edit(master):
        raise ValueError("localized edit awaiting normalization")
    if presentation.get("state") != "READY" or presentation.get("master_revision") != master["revision"]:
        raise ValueError("presentation unavailable or stale")
    language = presentation.get("language")
    texts = presentation.get("text_by_path")
    if language not in LANGUAGES or not isinstance(texts, dict):
        raise ValueError("invalid presentation")
    numeric = presentation.get("numeric_evidence_by_path") or {}
    if not isinstance(numeric, dict):
        raise ValueError("invalid numeric presentation evidence")
    if presentation.get("revision") != presentation_revision(master["revision"], language, texts, numeric):
        raise ValueError("presentation revision mismatch")
    if language == "en":
        if texts:
            raise ValueError("English master cannot be replaced by a presentation")
        return deepcopy(plan)
    _validate_text_map(_authored_texts(master), texts, language=str(language),
                       declared=plan.get("untranslated_terms") or (), numeric_evidence=numeric)
    result = deepcopy(plan)
    for path, text in _stored_locale(master, str(language)).items():
        from .numeric_equivalence import numbers_verified
        english = presentation_texts(plan).get(path, "")
        if not numbers_verified(english, text, str(language), numeric.get(path)):
            raise ValueError("numeric prose drift")
        _replace_text(result, path, text)
    for path, text in texts.items():
        _replace_text(result, path, text)
    return result


def _validate_text_map(source: Mapping[str, str], texts: Mapping[str, Any], *,
                       language: str, declared: Any = (), check_language: bool = True,
                       numeric_evidence: Mapping[str, Any] | None = None) -> None:
    """The deterministic contract every presented text meets, wherever it came
    from: a fresh translation, a reused verified one or a stored row. With the
    locale named, the text must also be written in that locale - its script,
    and not the English source returned unchanged."""
    if set(source) != set(texts):
        raise ValueError("presentation path coverage mismatch")
    for path, original in source.items():
        translated = texts[path]
        if not isinstance(translated, str) or not translated.strip():
            raise ValueError("empty presentation text")
        from .numeric_equivalence import numbers_verified
        if not numbers_verified(original, translated, str(language), (numeric_evidence or {}).get(path)):
            raise ValueError("numeric prose drift")
        if check_language and untranslated_copy(original, translated, declared, language):
            raise ValueError("untranslated presentation text")
        if check_language and wrong_script(original, translated, language):
            raise ValueError("presentation script mismatch")


def _readings(token: str) -> frozenset[Decimal]:
    """Every value a written number can mean in the presented locales.

    Group separators are dropped; the last "." or "," is a decimal mark unless
    it groups exactly three digits, which reads both ways ("1,500" is one
    thousand five hundred in English and one and a half in Russian).
    """
    sign = "-" if token.startswith("-") else ""
    digits = token.lstrip("+-").replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
    readings = set()
    head, mark, tail = max(digits.rpartition("."), digits.rpartition(","), key=lambda part: len(part[0]))
    if mark:
        readings.add(Decimal(sign + head.replace(",", "").replace(".", "") + "." + tail))
        if len(tail) == 3:
            readings.add(Decimal(sign + digits.replace(",", "").replace(".", "")))
    else:
        readings.add(Decimal(sign + digits))
    return frozenset(readings)


def same_numbers(original: str, translated: str) -> bool:
    """Whether a presentation states exactly the numbers of its English source.

    Compared as values, in any order: a translation regroups digits, writes a
    decimal comma and reorders a sentence ("2 sets of 10" / "10 raz, 2 podkhoda"),
    and none of that changes a dose. A changed, dropped or added number does.
    """
    source = [_readings(token) for token in _NUMBERS.findall(original)]
    target = [_readings(token) for token in _NUMBERS.findall(translated)]
    if len(source) != len(target):
        return False
    remaining = list(target)
    # Unambiguous source numbers first, so an ambiguous one cannot take the
    # only partner an exact one has.
    for readings in sorted(source, key=len):
        match = next((i for i, other in enumerate(remaining) if readings & other), None)
        if match is None:
            return False
        remaining.pop(match)
    return True


def _verified_texts(previous_master: Mapping[str, Any] | None, previous: Mapping[str, Any],
                    language: str) -> dict[str, dict[str, str]] | None:
    """{path: {"en": English source, "text": verified text}} a prior presentation
    proves for `language`.

    A READY row counts only if it still materializes against its own master (so
    every deterministic check and its verifier acceptance stand); any other row
    (STALE after an edit; UNVERIFIED or BUDGET_EXHAUSTED after an incomplete
    run) carries forward only the pairs that were verified. Each pair
    names the exact English it translates, so reuse is decided by that sentence
    alone and never by a path that now holds different English. None: no
    prior proof for this locale at all (an empty dict is proof of no text).
    """
    row = (previous.get("presentations") or {}).get(language) if isinstance(previous, Mapping) else None
    if not isinstance(row, Mapping):
        return None
    if row.get("state") == "READY" and isinstance(previous_master, Mapping):
        try:
            if previous.get("master_revision") != previous_master.get("revision"):
                return None
            materialize_presentation(previous_master, row, expected_language=language)
        except (ValueError, KeyError, TypeError, IndexError):
            return None
        source = _authored_texts(previous_master)
        numeric = row.get("numeric_evidence_by_path") or {}
        # Decision 2: a sentence the row HOLDS was never confirmed; a refresh
        # translates and checks it again instead of reusing it.
        held = row.get("held_paths") if isinstance(row.get("held_paths"), Mapping) else {}
        return {path: {"en": source[path], "text": text,
                       **({"numeric_evidence": deepcopy(numeric[path])} if path in numeric else {})}
                for path, text in row["text_by_path"].items() if path not in held}
    if row.get("state") != "READY" and isinstance(row.get("verified_text_by_path"), Mapping):
        return {path: dict(pair) for path, pair in row["verified_text_by_path"].items()
                if isinstance(pair, Mapping) and isinstance(pair.get("en"), str) and isinstance(pair.get("text"), str)}
    return None


def reusable_texts(master: Mapping[str, Any], pairs: Mapping[str, Mapping[str, str]]) -> dict[str, str]:
    """The verified texts whose exact English sentence the master still states
    at the same path (N3.4: reuse what the edit did not affect)."""
    source = _authored_texts(master)
    return {path: pair["text"] for path, pair in pairs.items()
            if path in source and source[path] == pair.get("en")}


def invalidate_presentations(master: Mapping[str, Any], previous: Mapping[str, Any],
                             previous_master: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The presentations of a revised master (N3.2-N3.5).

    A locale none of whose presented sentences the revision changed is not
    affected: its verified text is rebound to the new revision and stays READY,
    with no translation request. A locale with any changed or new sentence is
    STALE until a refresh translates and verifies exactly those sentences; the
    verified pairs it can reuse travel with it. Without the previous master's
    evidence nothing is reused.
    """
    result = empty_presentations(master, str(previous.get("requested_language") or "en"))
    source = _authored_texts(master)
    bound = {path: str(binding.get("registry_content_sha256") or "")
             for path, binding in (master.get("registry_text_bindings") or {}).items()
             if isinstance(binding, dict) and binding.get("state") == "BOUND"}
    for lang in LANGUAGES[1:]:
        row = result["presentations"][lang]
        pairs = _verified_texts(previous_master, previous, lang)
        reused = reusable_texts(master, pairs or {})
        numeric = {path: deepcopy(pair["numeric_evidence"]) for path, pair in (pairs or {}).items()
                   if path in reused and pair.get("numeric_evidence")}
        # R7: a reviewed registry text is presented only where a check proved
        # this exact reviewed content (same path, same registry digest).
        proofs = registry_proofs(previous, lang)
        proved = {path: digest for path, digest in bound.items() if digest and proofs.get(path) == digest}
        prior_numeric = ((previous.get("presentations") or {}).get(lang) or {}).get("numeric_evidence_by_path") or {}
        numeric.update({path: deepcopy(prior_numeric[path]) for path in proved if path in prior_numeric})
        if proved:
            row["registry_verified_evidence"] = dict(proved)
        if pairs is not None and set(reused) == set(source) and set(proved) == set(bound):
            # These are already verified final bytes. Normalizing them again
            # can invalidate an immutable registry-authoritative text/proof.
            candidate = {**row, "state": "READY", "reason": "unchanged_verified_text", "text_by_path": reused,
                         "revision": presentation_revision(master["revision"], lang, reused, numeric),
                         "registry_verified": dict(proved)}
            if numeric:
                candidate["numeric_evidence_by_path"] = numeric
            candidate.pop("registry_verified_evidence", None)
            try:
                materialize_presentation(master, candidate, expected_language=lang)
            except (ValueError, KeyError, TypeError, IndexError):
                pass
            else:
                result["presentations"][lang] = candidate
                continue
        row.update(state="STALE", reason="master_changed")
        if reused:
            row["verified_text_by_path"] = {path: {"en": source[path], "text": text,
                                                   **({"numeric_evidence": numeric[path]} if path in numeric else {})}
                                            for path, text in reused.items()}
        if numeric:
            row["numeric_evidence_by_path"] = numeric
    if result["presentations"][result["requested_language"]]["state"] == "READY":
        result["displayed_language"] = result["requested_language"]
    if isinstance(previous.get("review"), dict):
        # The doctor-facing review (disclosures, safety review, open requirements) is not plan-body text: a plan
        # edit does not change it, so its per-language rows stay (Fable audit 7 F2).
        result["review"] = deepcopy(previous["review"])
    return result


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}


def valid_final_presentation_body(body: Mapping[str, Any]) -> bool:
    """Validate the projection of an already bound, independently checked master.

    Media is frozen master structure, outside the translator's path authority.
    Reapplying the Author-only media prohibition here rejected every bound view.
    """
    from .pipeline.plan_body import validate_plan_body

    if not presented_schema_valid(body):
        return False
    return not validate_plan_body(body, doctor_completable=True, server_bound_media=True)


def presented_schema_valid(body: Mapping[str, Any]) -> bool:
    """The plan schema, applied to a presented (translated) body.

    A character bound on authored prose (PlanGoal.text 500, .measure 300)
    bounds the English AUTHOR's output; the master is validated against it. A
    faithful translation needs more characters: the reviewed catalogue's
    Russian instructions are longer than their English in 75% of exercises
    (median 1.059x, max 2.268x), so a goal inside the English bound was refused
    in Russian as `presentation_body_contract_invalid` and the locale was lost.
    Only that error kind, only on presented prose paths, is not a refusal;
    every structural, type and enum error still is.
    """
    from pydantic import ValidationError
    from app.features.plan_generation.domain.entities import GeneratedPlan

    try:
        GeneratedPlan.model_validate(body)
    except ValidationError as exc:
        prose = set(presentation_texts(body))
        return all(error.get("type") == "string_too_long"
                   and ".".join(str(part) for part in error.get("loc") or ()) in prose
                   for error in exc.errors())
    return True


AUTHOR_TRANSLATED_REASON = "author_translated_verifier_confirmed"
# OWNER DECISION 2 (2026-10-16): a sentence that passed every deterministic check but
# lacks the verifier's equivalence verdict is HELD by name and its language is
# delivered; the row names it (`held_paths`), completion counts it, approval refuses
# PRESENTATION_TEXT_HELD until the doctor attests or edits it. Measured on staging
# 2026-10-16 (e6c0b2ef): 8 of 8 withheld locale views were withheld by exactly one
# such sentence, and a generated master is never refreshed (GENERATED_MASTER).
HELD_SENTENCES_REASON = "author_translated_sentences_held"
HELD_PROBLEM = "semantic_fidelity_not_verified"
# Finding kind: the verifier returned no judgement for some presented texts
# (F3). Those texts stay HELD_PROBLEM (unverified, fail closed); the finding
# tells the doctor the check did not cover them (review_localization).
PRESENTATION_FIDELITY_UNJUDGED = "presentation_fidelity_unjudged"


def held_sentences(problems: Mapping[str, str], refused: Mapping[str, Mapping[str, Any]],
                   *, holdable: Any = None) -> dict[str, dict[str, Any]]:
    """Decision 2's ONE rule, for the plan body and the doctor-facing review alike.

    The refused texts are held (returned, path -> {problem, en, text}) exactly when
    EVERY refused path is a holdable (authored) text that passed every deterministic
    check and lacks only the verifier's verdict. Any other problem - a missing or
    untranslated text, a numeric drift, a wrong script, a stored registry text -
    closes the language instead: {} is returned and the caller keeps its problems.
    """
    held = {path: problem for path, problem in problems.items()
            if problem == HELD_PROBLEM and (holdable is None or path in holdable)
            and isinstance((refused.get(path) or {}).get("text"), str)}
    if not problems or held.keys() != problems.keys():
        return {}
    return {path: {"problem": HELD_PROBLEM, **refused[path]} for path in sorted(held)}


def presentation_text_pairs(entries: Any, declared: Any = ()) -> dict[str, dict[str, str]]:
    """{English: {locale: translation}} from the author's presentation_texts.

    Keyed by the exact English, never by a field path: the server names,
    prunes and re-indexes the plan after authoring, and a path the author saw
    is not the path the master holds. The first entry for an English text wins;
    the verifier judged exactly the pair the server sent it, which is this one.
    """
    from .llm_functions import PRESENTATION_TEXT_KEYS

    pairs: dict[str, dict[str, str]] = {}
    for row in entries if isinstance(entries, list) else []:
        if not isinstance(row, Mapping) or not isinstance(row.get("en"), str) or not row["en"].strip():
            continue
        if row["en"] in pairs:
            continue
        pairs[row["en"]] = {lang: presented_text(row[key], lang, declared) for lang, key in PRESENTATION_TEXT_KEYS.items()
                            if isinstance(row.get(key), str) and row[key].strip()}
    return pairs


def presentation_text_problem(english: str, text: Any, language: str, declared: Any = (),
                              numeric_evidence: Any = None, *, check_numbers: bool = True) -> str | None:
    """The deterministic contract one presented text meets, or why it does not."""
    if not isinstance(text, str) or not text.strip():
        return "translation_missing"
    from .numeric_equivalence import numbers_verified
    if check_numbers and not numbers_verified(english, text, language, numeric_evidence):
        return "numeric_prose_drift"
    if untranslated_copy(english, text, declared, language):
        return "untranslated_presentation_text"
    if wrong_script(english, text, language):
        return "presentation_script_mismatch"
    return None


def registry_presentation_pairs(bindings: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """{English: {locale: reviewed text}} for every BOUND registry text of a plan.

    AUDITOR R7: a stored registry locale was presented with no per-locale check.
    These pairs go to the one VERIFY call beside the author's translations, so
    every presented text - authored or reviewed - is judged clinically
    equivalent to its English in the same call.
    """
    pairs: dict[str, dict[str, str]] = {}
    for binding in bindings.values():
        texts = (binding.get("text_by_language") or {}) if isinstance(binding, Mapping) and binding.get("state") == "BOUND" else {}
        english = texts.get("en")
        if isinstance(english, str) and english.strip():
            pairs.setdefault(english, {}).update(
                {lang: texts[lang] for lang in LANGUAGES[1:] if isinstance(texts.get(lang), str) and texts[lang].strip()})
    return pairs


def _registry_text_problem(english: str, text: Any, language: str, numeric_evidence: Any = None,
                           *, check_numbers: bool = True) -> str | None:
    """A reviewed registry text meets numbers and script; it may equal its English (a name)."""
    if not isinstance(text, str) or not text.strip():
        return "translation_missing"
    from .numeric_equivalence import numbers_verified
    if check_numbers and not numbers_verified(english, text, language, numeric_evidence):
        return "numeric_prose_drift"
    if wrong_script(english, text, language):
        return "presentation_script_mismatch"
    return None


def registry_verified(views: Mapping[str, Any], language: str) -> dict[str, str]:
    """{path: registry content digest} of the registry texts a READY row proved."""
    row = (views.get("presentations") or {}).get(language) if isinstance(views, Mapping) else None
    proved = row.get("registry_verified") if isinstance(row, Mapping) and row.get("state") == "READY" else None
    return dict(proved) if isinstance(proved, Mapping) else {}


def registry_proofs(views: Mapping[str, Any], language: str) -> dict[str, str]:
    """{path: digest} of registry texts a previous row proved (READY or carried evidence)."""
    row = (views.get("presentations") or {}).get(language) if isinstance(views, Mapping) else None
    if not isinstance(row, Mapping):
        return {}
    proved = row.get("registry_verified") if row.get("state") == "READY" else row.get("registry_verified_evidence")
    return {str(k): str(v) for k, v in proved.items()} if isinstance(proved, Mapping) else {}


def reusable_numeric_evidence(master: Mapping[str, Any], previous: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Exact unchanged pairs only; never carry evidence across different prose."""
    from .numeric_equivalence import valid_evidence
    result: dict[str, dict[str, Any]] = {}
    source = presentation_texts(master.get("plan") or {})
    for lang in LANGUAGES[1:]:
        pairs = _verified_texts(master, previous, lang) or {}
        for path, pair in pairs.items():
            english, text = pair.get("en"), pair.get("text")
            evidence = pair.get("numeric_evidence")
            if source.get(path) == english and valid_evidence(english, text, lang, evidence):
                result.setdefault(english, {})[lang] = deepcopy(evidence)
        row = ((previous.get("presentations") or {}).get(lang) or {})
        try:
            if row.get("state") == "READY":
                materialize_presentation(master, row, expected_language=lang)
            stored = _stored_locale(master, lang)
        except (ValueError, KeyError, TypeError, IndexError):
            continue
        proved = registry_proofs(previous, lang)
        bindings = master.get("registry_text_bindings") or {}
        for path, evidence in (row.get("numeric_evidence_by_path") or {}).items():
            digest = (bindings.get(path) or {}).get("registry_content_sha256")
            if (path in stored and digest and proved.get(path) == digest
                    and valid_evidence(source[path], stored[path], lang, evidence)):
                result.setdefault(source[path], {})[lang] = deepcopy(evidence)
    return result


def _declared_term(text: str, declared: Any) -> bool:
    """A presented text that IS one term the plan declared untranslated (a code, a name).

    It carries no language of its own, so it is presented as written in every
    locale - exactly, never a sentence that merely contains such a term."""
    names = {term.strip() for term in declared if isinstance(term, str) and term.strip()} \
        if isinstance(declared, (list, tuple)) else set()
    return text.strip() in names


def presentation_coverage(master: Mapping[str, Any], pairs: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """How much of the master's authored English the AUTHOR answer translated (root L1).

    Every authored English text of the master - not a reviewed registry text
    (presented from the registry) and not one declared untranslated term - needs
    a non-empty ru, uz and uz-cyrl text. Distinct texts are counted, as the
    author lists each distinct English once. The server's check of the one
    AUTHOR answer: a schema cannot enumerate the texts that answer writes.
    """
    declared = (master.get("plan") or {}).get("untranslated_terms") or ()
    needed = sorted({text for text in _authored_texts(master).values() if not _declared_term(text, declared)})
    missing = {lang: sum(1 for text in needed
                         if not (isinstance((pairs.get(text) or {}).get(lang), str)
                                 and (pairs.get(text) or {})[lang].strip()))
               for lang in LANGUAGES[1:]}
    return {"texts": len(needed), "missing": missing, "complete": not any(missing.values())}


def derive_presentations(*, master: Mapping[str, Any], requested: str,
                         pairs: Mapping[str, Mapping[str, str]],
                         fidelity: Mapping[str, Mapping[str, bool]],
                         validate_body: Any = None,
                         numeric_evidence: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The four presentations of `master`, from the three calls alone - no request is made.

    A presented text is the registry's reviewed translation (BOUND paths) or
    the author's translation of that exact English, accepted only when it
    meets the deterministic contract (numbers, script, not an English copy) and
    the verifier confirmed it clinically equivalent. A locale is READY only when
    every one of its texts is; otherwise it is UNVERIFIED (or MISSING) with no
    text, and the sentences that did pass travel as reuse evidence for a later
    refresh. Nothing unconfirmed is ever presented, and English is never shown
    as another language.
    """
    result = empty_presentations(master, requested)
    from .numeric_equivalence import same_literal_numbers
    authored = _authored_texts(master)
    reviewed_pairs = registry_presentation_pairs(master.get("registry_text_bindings") or {})
    declared = (master.get("plan") or {}).get("untranslated_terms") or ()
    for lang in LANGUAGES[1:]:
        row = result["presentations"][lang]
        try:
            _stored_locale(master, lang)
        except ValueError:
            row.update(state="MISSING", reason="registry_locale_unavailable")
            continue
        texts: dict[str, str] = {}
        problems: dict[str, str] = {}
        proved: dict[str, str] = {}
        numeric: dict[str, Any] = {}
        # Each text not presented in this language, with why (Fable audit 5, F3): the row
        # used to keep one reason and a count, so nobody could say which sentence was refused.
        refused: dict[str, dict[str, Any]] = {}
        stored = _stored_locale(master, lang)
        bindings = master.get("registry_text_bindings") or {}
        english_texts = presentation_texts(master.get("plan") or {})
        for path, text in stored.items():
            english = english_texts.get(path, "")
            evidence = ((numeric_evidence or {}).get(english) or {}).get(lang)
            problem = _registry_text_problem(english, text, lang, evidence)
            # A REVIEWED REGISTRY TEXT IS PRESENTED BY ITS REGISTRY IDENTITY (owner specification:
            # reuse approved localized registry instructions; Fable, FABLE-C41-AUDIT F1 and Q2:
            # "a reviewed sentence has less authority than an unverified author sentence, which is
            # merely held"; candidate 44, 2026-10-18). Staging run on 762eccf9, job 403cc9c1: the
            # verifier did not confirm the reviewed ru/uz/uz-Cyrl stairs instruction of one registry
            # row (it makes "one step at a time" explicit as step-to) and every non-English language
            # closed, so the patient was served in no language. The deterministic contract above
            # (script, numbers, not an English copy) still applies; a verifier that judged the
            # reviewed text not equivalent is recorded on the row as a dissent, never silent.
            if problem is None and (fidelity.get(english) or {}).get(lang) is False:
                row.setdefault("reviewed_text_disputed", []).append(
                    {"path": path, "en": english, "text": text, "judged_by": "verifier"})
            if problem is None:
                proved[path] = str(bindings[path].get("registry_content_sha256") or "")
                if not same_literal_numbers(english, text, lang):
                    numeric[path] = deepcopy(evidence)
            else:
                problems[path] = problem
                refused[path] = {"en": english, "text": text if isinstance(text, str) else None}
        for path, english in authored.items():
            raw = (pairs.get(english) or {}).get(lang)
            # The registry's own exact reviewed locale remains authoritative,
            # including when an authored field repeats the same English text.
            text = (raw if raw is not None and (reviewed_pairs.get(english) or {}).get(lang) == raw
                    else presented_text(raw, lang, declared))
            # A declared untranslated term is its own presentation: nothing to judge.
            identity = text is None and _declared_term(english, declared)
            text = english if identity else text
            evidence = ((numeric_evidence or {}).get(english) or {}).get(lang)
            problem = presentation_text_problem(english, text, lang, declared, evidence)
            if problem is None and not identity and (fidelity.get(english) or {}).get(lang) is not True:
                problem = "semantic_fidelity_not_verified"
            if problem is None:
                texts[path] = text
                if not same_literal_numbers(english, text, lang):
                    numeric[path] = deepcopy(evidence)
            else:
                problems[path] = problem
                refused[path] = {"en": english, "text": text if isinstance(text, str) else None}
        # Hold the sentence, deliver the language (HELD_SENTENCES_REASON): only when
        # every refused path is an AUTHORED text the verifier did not confirm and
        # nothing else is wrong with it. A stored registry text, a missing or an
        # untranslated text, a numeric drift or a wrong script still closes the
        # language below (fail closed, unchanged). ONE rule for the plan body and
        # the doctor-facing review (held_sentences): the review scope had its own
        # copy of "present only when verified" and one unconfirmed disclosure
        # closed the whole Uzbek review on staging (318bb9d5, job 1dfe435d).
        held = held_sentences(problems, refused, holdable=authored)
        if held:
            for path in held:
                texts[path] = refused[path]["text"]
            row["held_paths"] = held
            problems = {}
        if problems:
            reasons = set(problems.values())
            reason = ("translation_missing" if reasons == {"translation_missing"}
                      else "semantic_fidelity_not_verified" if "semantic_fidelity_not_verified" in reasons
                      else sorted(reasons)[0])
            row.update(state="UNVERIFIED", reason=reason, text_by_path={},
                       unverified_paths=len(problems), presented_paths=len(authored) + len(stored),
                       unverified_detail=[{"path": path, "problem": problems[path], **refused[path]}
                                          for path in sorted(problems)])
            if texts:
                row["verified_text_by_path"] = {path: {"en": authored[path], "text": text,
                                                       **({"numeric_evidence": numeric[path]} if path in numeric else {})}
                                                for path, text in texts.items()}
            if numeric:
                row["numeric_evidence_by_path"] = numeric
            if proved:
                row["registry_verified_evidence"] = proved
            continue
        row.update(state="READY",
                   reason=(HELD_SENTENCES_REASON if row.get("held_paths")
                           else AUTHOR_TRANSLATED_REASON if texts else "stored_registry_locale"),
                   text_by_path=texts, revision=presentation_revision(master["revision"], lang, texts, numeric),
                   registry_verified=proved)
        if numeric:
            row["numeric_evidence_by_path"] = numeric
        try:
            body = materialize_presentation(master, row, expected_language=lang)
        except ValueError:
            body = None
        if body is None or (validate_body is not None and not validate_body(body)):
            row.update(state="UNVERIFIED", reason="presentation_body_contract_invalid", text_by_path={},
                       revision=content_revision([master["revision"], lang, {}]))
    if result["presentations"][requested]["state"] == "READY":
        result["displayed_language"] = requested
    return result


def presentation_text_findings(views: Mapping[str, Any], issues: Any, *,
                               plan: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Name each independently unconfirmed text, including visible held sentences.

    Silent root (live dcc2b56, Fable audit 5 F1): VERIFY's per-text `presentation_issues` were
    collected and never read, and a closed language told the doctor nothing about which sentence
    was refused. Decision 2 also delivers authored text with an explicit hold: its paths and
    verifier notes must survive that change of row state. Identities and recorded notes only."""
    from app.features.plan_generation.domain.finding_subjects import subjects_for

    from .llm_functions import PRESENTATION_TEXT_KEYS

    rows = (views or {}).get("presentations") if isinstance(views, Mapping) else None
    out: list[dict[str, Any]] = []
    for lang in LANGUAGES[1:]:
        row = (rows or {}).get(lang) if isinstance(rows, Mapping) else None
        detail = row.get("unverified_detail") if isinstance(row, Mapping) and row.get("state") == "UNVERIFIED" else None
        held = row.get("held_paths") if isinstance(row, Mapping) and row.get("state") == "READY" else None
        if isinstance(held, Mapping) and held:
            detail = [{"path": path, **value} for path, value in held.items()]
        if not detail:
            continue
        refused_english = {d.get("en") for d in detail}
        wire = PRESENTATION_TEXT_KEYS.get(lang)
        notes = [str(i.get("issue") or "") for i in issues or ()
                 if isinstance(i, Mapping) and i.get("language") == wire and i.get("en") in refused_english
                 and str(i.get("issue") or "").strip()]
        out.append({
            "kind": "presentation_text_not_equivalent",
            "outcome": "PROCEED",
            "language": lang,
            "detail": (f"{lang}: {len(detail)} text(s) not confirmed equivalent to the English "
                       f"({', '.join(sorted({str(d.get('problem')) for d in detail}))}); "
                       + ("these sentences are held; approval awaits resolution" if held
                          else "this language stays closed")),
            "paths": [str(d["path"]) for d in detail],
            "problems": {str(d["path"]): str(d.get("problem")) for d in detail},
            "verifier_notes": notes,
            # Each refused sentence is named by the plan item it belongs to, as other plan findings are.
            "subjects": subjects_for([str(d["path"]) for d in detail], plan=plan),
        })
    return out


REVIEW_SCOPE = "doctor_review"
SAFETY_REVIEW_SOURCE_KIND = "assessment_safety_review"


def review_requirement_texts(rows: Any) -> list[str]:
    """Every open requirement the author left for the Doctor (C5: missing_support, clarification_request),
    from statements or from the authored_constraints the server attached to a claim; distinct, in order."""
    texts: list[str] = []

    def take(row: Any) -> None:
        if not isinstance(row, Mapping):
            return
        for value in [*(row.get("missing_support") or []), row.get("clarification_request")]:
            if isinstance(value, str) and value.strip() and value not in texts:
                texts.append(value)

    for row in rows or ():
        take(row)
        for constraint in (row.get("authored_constraints") or []) if isinstance(row, Mapping) else []:
            take(constraint)
    return texts


def derive_review_presentations(rows: Any, pairs: Mapping[str, Any] | None, fidelity: Mapping[str, Any] | None,
                                numeric_evidence: Mapping[str, Any] | None = None,
                                declared: Any = (), requirements: Any = ()) -> dict[str, Any]:
    """Per non-English language, the doctor-facing review texts it can present (A-04, Fable audit 6).

    The doctor's safety review and every required disclosure travel as disclosure rows (their prose is
    required context: candidate_pipeline _required_context_disclosures). Under the English master they
    were written in one language, so ru/uz/uz-Cyrl doctors read them in English. AUTHOR now writes each in
    four languages in the same call and VERIFY judges each translation in the same call. A disclosure is
    presented in a language only when its English was verified, its translation meets the deterministic
    contract (numbers, script, not an English copy) and VERIFY judged it equivalent; otherwise that language
    names it (B1 row shape) and never shows English. Identities and texts only; no call is made."""
    from .disclosure_localization import VERIFIED

    out: dict[str, Any] = {"scope": REVIEW_SCOPE, "languages": {}}
    rows = [row for row in rows or () if isinstance(row, Mapping) and row.get("disclosure_id")]
    for lang in LANGUAGES[1:]:
        texts: dict[str, str] = {}
        detail: list[dict[str, Any]] = []
        for row in rows:
            key = str(row["disclosure_id"])
            english = str(row.get("text") or "")
            text = ((pairs or {}).get(english) or {}).get(lang)
            if row.get("verification") != VERIFIED:
                problem = "disclosure_not_verified"
            else:
                evidence = ((numeric_evidence or {}).get(english) or {}).get(lang)
                problem = presentation_text_problem(english, text, lang, declared, evidence)
                if problem is None and ((fidelity or {}).get(english) or {}).get(lang) is not True:
                    problem = "semantic_fidelity_not_verified"
            if problem is None:
                texts[key] = text
            else:
                detail.append({"path": f"disclosure.{key}", "problem": problem, "en": english,
                               "text": text if isinstance(text, str) else None,
                               "source_kind": row.get("source_kind"), "source_path": row.get("source_path")})
        # C5: each open requirement for the Doctor, by its English (the same mechanism, no call).
        by_english: dict[str, str] = {}
        for index, english in enumerate(dict.fromkeys(str(t) for t in requirements or () if str(t).strip())):
            text = ((pairs or {}).get(english) or {}).get(lang)
            evidence = ((numeric_evidence or {}).get(english) or {}).get(lang)
            problem = presentation_text_problem(english, text, lang, declared, evidence)
            if problem is None and ((fidelity or {}).get(english) or {}).get(lang) is not True:
                problem = "semantic_fidelity_not_verified"
            if problem is None:
                by_english[english] = text
            else:
                detail.append({"path": f"requirement.{index}", "problem": problem, "en": english,
                               "text": text if isinstance(text, str) else None})
        # Decision 2, the same rule as the plan body (held_sentences): a review text
        # the verifier alone did not confirm is held by name and the language's
        # review is delivered with it present and marked; anything else closes it.
        problems = {str(d["path"]): str(d["problem"]) for d in detail}
        refused = {str(d["path"]): {"en": d["en"], "text": d["text"]} for d in detail}
        held = held_sentences(problems, refused)
        row: dict[str, Any] = {"state": "READY" if held or not detail else "UNVERIFIED",
                               "text_by_disclosure": texts, "text_by_requirement": by_english,
                               "unverified_detail": [] if held else detail}
        if held:
            row["reason"] = HELD_SENTENCES_REASON
            row["held_paths"] = held
            for d in detail:
                key = str(d["path"]).split(".", 1)[1]
                if str(d["path"]).startswith("disclosure."):
                    texts[key] = d["text"]
                else:
                    by_english[d["en"]] = d["text"]
        out["languages"][lang] = row
    return out


def project_review(result: dict, review: Mapping[str, Any] | None, language: str) -> dict:
    """The doctor-facing review records as `language`'s reader receives them (A-04): at READ, never stored.

    English reads the stored master records unchanged. Another language shows each disclosure in that
    language when it is presented there, else no text (`not_presented`); the safety review's prose shows
    only when every one of its texts is presented there (a concern is never half translated), else the
    prose leaves the view and `localization` states NOT_READY with the paths. Never English in another
    language, including for a job derived before this contract (no review scope: nothing is presented)."""
    if language == "en":
        return result
    from .safety_review_localization import safety_review_disclosures

    row = ((review or {}).get("languages") or {}).get(language) if isinstance(review, Mapping) else None
    texts = dict((row or {}).get("text_by_disclosure") or {})
    # Decision 2: a held disclosure is presented AS HELD, never as verified (held_sentences).
    held_ids = {str(path).split(".", 1)[1] for path in ((row or {}).get("held_paths") or {})
                if str(path).startswith("disclosure.")} if (row or {}).get("state") == "READY" else set()
    meta = result.get("__meta") if isinstance(result.get("__meta"), dict) else None
    if meta is None:
        return result
    for holder in (meta.get("artifact"), meta.get("safety")):
        if not isinstance(holder, dict) or not isinstance(holder.get("disclosure_provenance"), list):
            continue
        holder["disclosure_provenance"] = [
            {**item, "text": texts[str(item.get("disclosure_id"))],
             "verification": "held" if str(item.get("disclosure_id")) in held_ids else "verified", "language": language}
            if isinstance(item, dict) and str(item.get("disclosure_id")) in texts
            else ({**item, "text": None, "verification": "not_presented", "language": language}
                  if isinstance(item, dict) else item)
            for item in holder["disclosure_provenance"]
        ]
    artifact = meta.get("artifact") if isinstance(meta.get("artifact"), dict) else None
    requirements = dict((row or {}).get("text_by_requirement") or {})
    held_review = (row or {}).get("held_paths")
    held_review = held_review if isinstance(held_review, Mapping) else {}
    held_requirements = {
        str(detail["en"]): str(path)
        for path, detail in held_review.items()
        if (row or {}).get("state") == "READY" and str(path).startswith("requirement.")
        and isinstance(detail, Mapping) and isinstance(detail.get("en"), str)
    }

    def localized(value: Any) -> Any:
        return requirements.get(value) if isinstance(value, str) and value.strip() else value

    for proposal in ((artifact or {}).get("doctor_review_proposals") or {}).values() if isinstance(
            (artifact or {}).get("doctor_review_proposals"), dict) else ():
        _localize_constraints(proposal, localized, held_requirements)
    review_record = artifact.get("safety_review") if artifact else None
    if isinstance(review_record, dict):
        provenance = artifact.get("disclosure_provenance") or []
        by_path = {str(item.get("source_path")): item for item in provenance
                   if isinstance(item, dict) and item.get("source_kind") == SAFETY_REVIEW_SOURCE_KIND}
        leaves = [str(item["source_path"]) for item in safety_review_disclosures(review_record)
                  if isinstance(item, dict) and item.get("source_path")]
        missing = [path for path in leaves if (by_path.get(path) or {}).get("verification") not in ("verified", "held")]
        if not missing:
            held_leaves = [path for path in leaves if by_path[path].get("verification") == "held"]
            for path in leaves:
                _set_leaf(review_record, path, by_path[path]["text"])
            # Decision 2: a review whose text is held says so; it is never stated verified.
            review_record["localization"] = {"language": language, "state": "READY",
                                             "verification": "held" if held_leaves else "verified",
                                             "unverified_paths": [], "held_paths": held_leaves}
        else:
            # Every prose leaf leaves the view; the record keeps its states, rule ids and quotes.
            review_record["reason"] = None
            for key in ("blocking_missing_facts", "contradictions"):
                if isinstance(review_record.get(key), list):
                    review_record[key] = []
            for concern in review_record.get("concerns") or []:
                if isinstance(concern, dict):
                    concern.update({key: None for key in ("concern", "urgency", "required_action") if key in concern})
                    concern.update({key: [] for key in ("reassessment_criteria", "missing_information")
                                    if isinstance(concern.get(key), list)})
            review_record["localization"] = {"language": language, "state": "NOT_READY",
                                             "verification": "not_presented", "unverified_paths": missing}
    return result


def _set_leaf(record: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    node: Any = record
    for key in parts[:-1]:
        node = node[int(key)] if isinstance(node, list) else node.get(key)
        if node is None:
            return
    key = int(parts[-1]) if isinstance(node, list) else parts[-1]
    if isinstance(node, list) and 0 <= key < len(node) or isinstance(node, dict):
        node[key] = value


def _localize_constraints(node: Any, localized: Any, held_requirements: Mapping[str, str] | None = None) -> None:
    """Every authored_constraints row under `node`, its requirement texts in the reader's language or None (C5)."""
    if isinstance(node, dict):
        for constraint in node.get("authored_constraints") or []:
            if isinstance(constraint, dict):
                # Bind each rendered occurrence while its source identity is
                # still known. Equal translated strings need not share a hold.
                held_paths: dict[str, str] = {}
                constraint.pop("presentation_held_paths", None)
                if isinstance(constraint.get("missing_support"), list):
                    texts = []
                    for source in constraint["missing_support"]:
                        translated = localized(source)
                        if translated:
                            path = (held_requirements or {}).get(source) if isinstance(source, str) else None
                            if path:
                                held_paths[f"missing_support.{len(texts)}"] = path
                            texts.append(translated)
                    constraint["missing_support"] = texts
                if "clarification_request" in constraint:
                    source = constraint["clarification_request"]
                    constraint["clarification_request"] = localized(source) or ""
                    path = (held_requirements or {}).get(source) if isinstance(source, str) else None
                    if path and constraint["clarification_request"]:
                        held_paths["clarification_request"] = path
                if held_paths:
                    constraint["presentation_held_paths"] = held_paths
        for key, value in node.items():
            if key != "authored_constraints":
                _localize_constraints(value, localized, held_requirements)
    elif isinstance(node, list):
        for value in node:
            _localize_constraints(value, localized, held_requirements)


# B2 (Fable audit 5): a doctor's sentence for a language VERIFY did not confirm, for an UNCHANGED English
# sentence. Held on the master beside it (not part of the revision: the English and the other languages stay
# current) until one independent check confirms it; never a master edit, never a translation request.
ATTESTATION_KEY = "attested_presentation"


def pending_attestation(master: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """{language, sentences: {path: {en, text}}} awaiting its independent check, or None."""
    value = (master or {}).get(ATTESTATION_KEY) if isinstance(master, Mapping) else None
    if not isinstance(value, Mapping) or not isinstance(value.get("sentences"), Mapping) or not value["sentences"]:
        return None
    return {"language": str(value.get("language") or ""), "sentences": dict(value["sentences"])}


def attest_presentation(result: Mapping[str, Any], language: str, texts: Mapping[str, str],
                        expected_master_revision: str) -> dict[str, Any]:
    """The result with the doctor's sentences for `language` held on its master for the check (B2).

    Admitted only for a non-English language whose current row is UNVERIFIED and only at the paths that row
    names as not presented (unverified_detail), each bound to the exact English the master still states. The
    master's revision, the English and every other language are unchanged. Refusals are typed (ValueError)."""
    from copy import deepcopy

    from .presentation_authority import active_contract

    if language not in LANGUAGES[1:]:
        raise ValueError("ATTESTATION_LANGUAGE_NOT_ALLOWED")
    out = deepcopy(dict(result))
    contract = active_contract(out)
    if contract is None:
        raise ValueError("ATTESTATION_NO_MASTER")
    master, views = contract
    if master.get("revision") != expected_master_revision or views.get("master_revision") != master.get("revision"):
        raise ValueError("STALE_MASTER_REVISION")
    if pending_localized_edit(master):
        raise ValueError("ATTESTATION_EDIT_PENDING")
    meta = out.setdefault("__meta", {})
    if "clinical_master" not in meta:
        # The signed artifact stays exactly as generated (artifact_signature, delivery): the result carries its
        # own current copy, the same way a published refresh does (Fable audit 7 F9).
        meta["clinical_master"] = deepcopy(master)
        meta["plan_presentations"] = deepcopy(views)
        master, views = meta["clinical_master"], meta["plan_presentations"]
    row = ((views.get("presentations") or {}).get(language) or {})
    refused = {str(d.get("path")): str(d.get("en") or "") for d in row.get("unverified_detail") or []
               if isinstance(d, Mapping)}
    if row.get("state") == "READY" and isinstance(row.get("held_paths"), Mapping) and row["held_paths"]:
        # Decision 2: the delivered language's held sentences are attested the same way.
        refused = {str(path): str((d or {}).get("en") or "") for path, d in row["held_paths"].items()}
    elif row.get("state") == "READY":
        refused = {}
    elif row.get("state") != "UNVERIFIED" or not refused:
        raise ValueError("ATTESTATION_NOT_NEEDED")
    # The doctor-facing review's held sentences of this language (disclosure.<id>, requirement.<n>) are
    # attested through the same hold; their English is the one the review row holds.
    review_row = (((views.get("review") or {}).get("languages") or {}).get(language) or {})
    review_held = (review_row.get("held_paths") or {}) if review_row.get("state") == "READY" else {}
    for path, d in review_held.items() if isinstance(review_held, Mapping) else ():
        refused[str(path)] = str((d or {}).get("en") or "")
    if not refused:
        raise ValueError("ATTESTATION_NOT_NEEDED")
    english = presentation_texts(master.get("plan") or {})
    english.update({str(path): str((d or {}).get("en") or "") for path, d in review_held.items()}
                   if isinstance(review_held, Mapping) else {})
    sentences: dict[str, dict[str, str]] = {}
    for path, text in (texts or {}).items():
        path = str(path)
        if path not in refused or english.get(path) != refused[path]:
            raise ValueError("ATTESTATION_PATH_NOT_REFUSED")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("ATTESTATION_TEXT_INVALID")
        sentences[path] = {"en": english[path], "text": text.strip()}
    if not sentences:
        raise ValueError("ATTESTATION_TEXT_INVALID")
    master[ATTESTATION_KEY] = {"language": language, "sentences": sentences}
    return out


def value_at_path(node: Any, path: str) -> Any:
    """The value at a dotted plan path (list indices as digits), or None."""
    for key in [part for part in str(path or "").split(".") if part]:
        if isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        elif isinstance(node, dict):
            node = node.get(key)
        else:
            return None
    return node
