"""Propagate a doctor's edit to the English master and the four presentations.

A DOCTOR'S EDIT IS NOT A GENERATION. The generation made its three paid calls
and derived the presentations from them (plan_presentations.derive_presentations).
An edit changes the master afterwards, and is propagated here with the fewest
requests that keep every presented sentence independently confirmed:

* NO REQUEST when no presented sentence changed. Sets, repetitions, durations,
  laterality and other controlled fields, medication names and doses, and a
  registry exercise the doctor selected (its reviewed four-language text is the
  registry's) are language-neutral or already reviewed; every locale keeps its
  verified sentences (plan_presentations.invalidate_presentations).
* OTHERWISE EXACTLY TWO: one translation request covering every changed
  sentence in every language that needs it - for a sentence the doctor wrote in
  Russian or Uzbek, its English for the master and its other two languages; for
  an English sentence, its three languages - and one independent request that
  judges each translation's clinical equivalence against its source. No chunk,
  no per-language request, no repair, no retry. A sentence that fails a
  deterministic check (numbers, script, an untranslated copy) or is not
  confirmed is not presented: its language stays UNVERIFIED and the doctor
  corrects it. A doctor's sentence whose English is not confirmed refuses the
  whole propagation, so a doctor's words never enter the master unverified.
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from copy import deepcopy
from typing import Any, Mapping

from .plan_presentations import (
    LANGUAGES, PRESENTATION_TOKEN_EXPANSION, TRANSLATE_STAGE, VERIFY_STAGE, VERIFICATION_ISSUE_TOKENS,
    VERIFICATION_TOKENS_PER_ITEM, VERIFICATION_ENVELOPE_TOKENS, MAX_SOURCE_CHARS, MIN_ADAPTER_SECONDS,
    HELD_SENTENCES_REASON, _authored_texts, _object, _registry_text_problem, _replace_text, derive_presentations,
    pending_localized_edit, presentation_text_problem, presentation_texts, revise_master,
    presented_text, ATTESTATION_KEY, pending_attestation,
)
from .ports import LLMRequest
from ..domain.entities import PlanLanguage

ENGLISH = "en"
WIRE_KEY = {language.value: language.wire_key for language in PlanLanguage}  # one map (root NEW-3)
LANGUAGE_NAMES = {"en": "English (Latin script)", "ru": "Russian (Cyrillic script)",
                  "uz": "Uzbek in Latin script", "uz-cyrl": "Uzbek in Cyrillic script"}
PROPAGATION_REASON = "doctor_edit_propagated"

PROPAGATION_PROMPT = (
    "Each source.entries entry is one sentence of a rehabilitation plan, written in the language named by its "
    "source_language, and the languages it must be translated into under targets. Entries written by the "
    "treating clinician are the clinician's own edit: keep exactly what they say. Translate each sentence "
    "into every listed target: en is English (Latin script), ru is Russian (Cyrillic script), uz is Uzbek "
    "in Latin script, uz_cyrl is Uzbek in Cyrillic script. Preserve every fact, negation, uncertainty, "
    "laterality, timing, number, unit, dose, medication name, restriction, condition and stop rule. Add or "
    "omit nothing; do not prescribe, correct or complete. Keep numbers as digits. Each entry carries its "
    "complete field path; use it as context. When source.reviewed_terminology is supplied, it is this plan's own "
    "reviewed registry wording in each language: use the same wording for the same exercises and terms. "
    "Return every entry ID with exactly its targets."
)
PROPAGATION_VERIFY_PROMPT = (
    "Independently verify each translation against its source.entries sentence, written in the language named by "
    "source_language. Return true only for clinically equivalent meaning written in the target language "
    "and script: every fact, negation, uncertainty, laterality, timing, number, unit, dose, medication "
    "name, restriction, condition and stop rule, nothing added or omitted. Judge every entry ID and target. "
    "For every false, add one issues entry naming the ID, the target and, in English, exactly what differs."
)


class PropagationRefused(Exception):
    """The doctor's edit could not be put into verified English; nothing is published."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _pairs_from_reuse(master: Mapping[str, Any], reuse: Mapping[str, Mapping[str, str]]):
    """{English: {locale: text}} for sentences a locale already proved, by path."""
    authored = _authored_texts(master)
    pairs: dict[str, dict[str, str]] = {}
    for language, texts in reuse.items():
        for path, text in texts.items():
            if path in authored:
                pairs.setdefault(authored[path], {}).setdefault(language, text)
    return pairs


async def propagate(*, master: Mapping[str, Any], requested: str, reuse: Mapping[str, Mapping[str, str]],
                    call: Any, record: Any, outcome: Any, deadline: float,
                    validate_body: Any = None,
                    registry_proofs: Mapping[str, Mapping[str, str]] | None = None,
                    numeric_evidence: Mapping[str, Mapping[str, Any]] | None = None,
                    review: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """(presentations, the English master they present, provenance of a normalized localized edit or None).

    `review` is the job's doctor-facing review scope (derive_review_presentations). A
    view set is COMPLETE: the four body rows AND the review scope, bound to one
    master; this writer returns both (the refresh used to re-attach the review
    after the fact, application/presentation_refresh F2, one more writer of the
    same set). A plan-body refresh changes no review text; an attested review
    sentence (held_sentences, decision 2) is checked here like a body sentence and
    its row updated by the check's answer."""
    from .dispatch_budget import GENERATION_FINALIZATION_RESERVE_SECONDS

    edit = pending_localized_edit(master)
    edited_in = str(edit["language"]) if edit else None
    doctor = {str(p): str(t) for p, t in ((edit or {}).get("text_by_path") or {}).items()}
    plan = master.get("plan") or {}
    authored = {path: text for path, text in _authored_texts(master).items() if path not in doctor}
    review_held = _review_held_english(review)
    pairs = _pairs_from_reuse(master, reuse)
    declared = plan.get("untranslated_terms") or ()
    numeric = {english: dict(proofs) for english, proofs in (numeric_evidence or {}).items()}
    # B2: a doctor's sentences for a language VERIFY did not confirm, for unchanged English. They are only
    # CHECKED (one independent request), never translated; a generated master buys no translation, so in this
    # mode nothing else is translated either: what is not attested stays as it is.
    attestation = None if edit else pending_attestation(master)
    attested = {}
    if attestation is not None:
        attested_language = attestation["language"]
        for path, sentence in attestation["sentences"].items():
            english = str((sentence or {}).get("en") or "")
            # A body sentence names the English the master states; a held review sentence
            # (disclosure.<id> / requirement.<n>) names the English its review row holds.
            if english and (_authored_texts(master).get(path) == english
                            or review_held.get((attested_language, path)) == english):
                attested[path] = {"language": attested_language, "en": english,
                                  "text": str((sentence or {}).get("text") or "")}

    # What each sentence still needs.
    entries: list[dict[str, Any]] = []
    for path, row in attested.items():
        entries.append({"path": path, "source_language": ENGLISH, "text": row["en"], "targets": [row["language"]],
                        "given": {row["language"]: row["text"]}, "attested": True})
    for path, text in doctor.items():
        entries.append({"path": path, "source_language": edited_in, "text": text,
                        "targets": [ENGLISH, *[lang for lang in LANGUAGES[1:] if lang != edited_in]]})
    for path, english in authored.items():
        if attestation is not None:
            break  # B2: no translation request; only the attested sentences are checked
        needed = [lang for lang in LANGUAGES[1:] if lang not in (pairs.get(english) or {})]
        if needed and not any(row["text"] == english and row["source_language"] == ENGLISH for row in entries):
            entries.append({"path": path, "source_language": ENGLISH, "text": english, "targets": needed})
    # R7: a reviewed registry text no earlier check proved for this exact
    # content is judged in the same check request - never translated.
    bindings = master.get("registry_text_bindings") or {}
    english_texts = presentation_texts(plan)
    proven_registry: dict[str, dict[str, str]] = {}
    for path, binding in bindings.items():
        if not isinstance(binding, dict) or binding.get("state") != "BOUND":
            continue
        english = english_texts.get(path, "")
        digest = str(binding.get("registry_content_sha256") or "")
        given = {}
        for lang in LANGUAGES[1:]:
            stored = (binding.get("text_by_language") or {}).get(lang)
            if digest and ((registry_proofs or {}).get(lang) or {}).get(path) == digest:
                proven_registry.setdefault(english, {})[lang] = stored
            elif isinstance(stored, str):
                given[lang] = stored
        if given:
            entries.append({"path": path, "source_language": ENGLISH, "text": english,
                            "targets": list(given), "given": given})
    for index, row in enumerate(entries):
        row["id"] = f"e{index}"

    translated: dict[str, dict[str, str]] = {}
    confirmed: dict[str, set[str]] = {}
    if entries:
        if sum(len(row["text"]) for row in entries) > MAX_SOURCE_CHARS:
            raise PropagationRefused("PRESENTATION_REFRESH_SOURCE_EXCEEDS_BOUND")
        if deadline - time.monotonic() < 2 * MIN_ADAPTER_SECONDS + GENERATION_FINALIZATION_RESERVE_SECONDS:
            raise PropagationRefused("PRESENTATION_REFRESH_NORMALIZATION_BUDGET")
        to_translate = [row for row in entries if "given" not in row]
        translated = await _translate(to_translate, master, call, record, outcome, deadline) if to_translate else {}
        translated.update({row["id"]: dict(row["given"]) for row in entries if "given" in row})
        # Deterministic contract before anything is judged.
        passing: dict[str, dict[str, str]] = {}
        for row in entries:
            for target in row["targets"]:
                text = translated.get(row["id"], {}).get(target)
                if "given" not in row or row.get("attested"):
                    text = presented_text(text, target, declared)
                # Shape/script first; quantity meaning is judged independently
                # below, in this same check request, before anything is admitted.
                problem = (_registry_text_problem(row["text"], text, target, check_numbers=False)
                           if "given" in row and not row.get("attested")
                           else presentation_text_problem(row["text"], text, target, declared, check_numbers=False) if target != ENGLISH
                           else _english_problem(row["text"], text, declared))
                from .numeric_equivalence import can_resolve_words
                if problem is None and not can_resolve_words(row["text"], text, target, source_language=row["source_language"]):
                    problem = "numeric_prose_drift"
                if problem is None:
                    passing.setdefault(row["id"], {})[target] = text
        if passing:
            confirmed, checked_numeric = await _check(entries, passing, master, call, record, outcome, deadline)
            for row in entries:
                english = row["text"] if row["source_language"] == ENGLISH else passing.get(row["id"], {}).get(ENGLISH)
                if english and (row["source_language"] == ENGLISH or ENGLISH in confirmed.get(row["id"], set())):
                    numeric.setdefault(english, {}).update(checked_numeric.get(row["id"], {}))
        # Decision 2 (2026-10-16): a translation the check did not confirm is not
        # dropped; it reaches derive_presentations with fidelity False, which holds
        # it by name when it passes every deterministic check (or closes the
        # language when it does not). Nothing unconfirmed is presented as verified.
        # The ENGLISH of a doctor's sentence is the master itself, not a presentation
        # of it: unconfirmed, it is dropped here and nothing is published (writer is
        # never judge). Holding applies to translations of a confirmed English only.
        # (Gate on 318bb9d5: an unconfirmed or number-dropping English rendering was
        # admitted into the master because this line kept every passing target.)
        translated = {identifier: {target: text for target, text in texts.items()
                                   if target != ENGLISH or ENGLISH in confirmed.get(identifier, set())}
                      for identifier, texts in passing.items()}
        unconfirmed = {identifier: {target for target in texts if target != ENGLISH
                                    and target not in confirmed.get(identifier, set())}
                       for identifier, texts in passing.items()}

    # The doctor's sentences: their English is required, every one, or nothing is published.
    english_of = {}
    for row in entries:
        if row["source_language"] != ENGLISH:
            english = translated.get(row["id"], {}).get(ENGLISH)
            if not english:
                raise PropagationRefused("PRESENTATION_REFRESH_NORMALIZATION_UNVERIFIED")
            english_of[row["path"]] = english
    if edit:
        body = deepcopy(plan)
        for path, english in english_of.items():
            _replace_text(body, path, english)
        prior = {key: value for key, value in master.items() if key != "localized_edit"}
        final = revise_master(body, prior)
    else:
        final = {key: value for key, value in master.items() if key != ATTESTATION_KEY}
    # Every proved translation, keyed by the English the final master states.
    for row in entries:
        english = english_of.get(row["path"]) if row["source_language"] != ENGLISH else row["text"]
        texts = translated.get(row["id"], {})
        bucket = pairs.setdefault(english, {})
        if row["source_language"] != ENGLISH:
            bucket.setdefault(row["source_language"], row["text"])  # the doctor's own words
        for target, text in texts.items():
            if target != ENGLISH:
                if "given" in row:
                    bucket[target] = text  # the reviewed text, confirmed by the check
                else:
                    bucket.setdefault(target, text)
    for english, texts in proven_registry.items():
        pairs.setdefault(english, {}).update(texts)
    not_confirmed: dict[str, set[str]] = {}
    for row in entries:
        english = english_of.get(row["path"]) if row["source_language"] != ENGLISH else row["text"]
        for target in unconfirmed.get(row["id"], set()):
            if target != ENGLISH:
                not_confirmed.setdefault(english, set()).add(target)
    fidelity = {english: {lang: lang not in not_confirmed.get(english, set()) for lang in texts}
                for english, texts in pairs.items()}
    views = derive_presentations(master=final, requested=requested, pairs=pairs, fidelity=fidelity,
                                 validate_body=validate_body, numeric_evidence=numeric)
    for language in LANGUAGES[1:]:
        row = views["presentations"][language]
        if row["state"] == "READY" and row["reason"] not in ("stored_registry_locale", HELD_SENTENCES_REASON):
            row["reason"] = PROPAGATION_REASON
    ids = {e["path"]: e["id"] for e in entries if e.get("attested")}
    # The complete view set: the review scope travels with the body rows (carried
    # unchanged by a body refresh; a confirmed attested review sentence replaces
    # its held text, an unconfirmed one leaves the row as it was).
    if isinstance(review, Mapping):
        views["review"] = _review_after_check(review, attested, confirmed, ids)
    if attestation is not None:
        # The doctor's sentences and whether the independent check confirmed each (B2 provenance).
        views["attestation"] = {
            "language": attestation["language"], "master_revision": final.get("revision"),
            "reason": "doctor_text_verified",
            "sentences": {path: {"en": row["en"], "text": row["text"],
                                 "verified": row["language"] in confirmed.get(ids.get(path, ""), set())}
                          for path, row in attested.items()},
        }
    provenance = None
    if edit:
        provenance = {"language": edited_in, "pending_master_revision": master.get("revision"),
                      "master_revision": final.get("revision"),
                      "sentences": {path: {"en": english_of[path], "text": doctor[path]} for path in doctor}}
    return views, final, provenance


def _review_held_english(review: Mapping[str, Any] | None) -> dict[tuple[str, str], str]:
    """{(language, path): English} of every held review sentence (decision 2, held_sentences)."""
    out: dict[tuple[str, str], str] = {}
    for language, row in ((review or {}).get("languages") or {}).items() if isinstance(review, Mapping) else ():
        if not isinstance(row, Mapping) or row.get("state") != "READY":
            continue
        for path, detail in (row.get("held_paths") or {}).items() if isinstance(row.get("held_paths"), Mapping) else ():
            english = str((detail or {}).get("en") or "")
            if english:
                out[(str(language), str(path))] = english
    return out


def _review_after_check(review: Mapping[str, Any], attested: Mapping[str, Mapping[str, str]],
                        confirmed: Mapping[str, set[str]], ids: Mapping[str, str]) -> dict[str, Any]:
    """The review scope after the check: a CONFIRMED attested sentence replaces its held text and leaves
    `held_paths`; anything unconfirmed stays exactly as held (nothing the doctor wrote is presented before
    the independent check confirms it). A scope with no attested review sentence is returned unchanged."""
    out = deepcopy(dict(review))
    for path, row in attested.items():
        language = row["language"]
        rows = (out.get("languages") or {}).get(language)
        if not isinstance(rows, dict) or not isinstance(rows.get("held_paths"), dict) or path not in rows["held_paths"]:
            continue
        if language not in confirmed.get(ids.get(path, ""), set()):
            continue
        scope, key = str(path).split(".", 1)
        if scope == "disclosure":
            rows.setdefault("text_by_disclosure", {})[key] = row["text"]
        else:
            rows.setdefault("text_by_requirement", {})[row["en"]] = row["text"]
        del rows["held_paths"][path]
        if not rows["held_paths"]:
            del rows["held_paths"]
            rows["reason"] = "doctor_text_verified"
    return out


def _english_problem(source: str, english: Any, declared: Any = ()) -> str | None:
    from .localized_edit import english_problem

    return english_problem(source, english, declared, check_numbers=False)


def _schema_for(entries: list[dict[str, Any]], kind: str, *, include_numeric: bool = False) -> dict[str, Any]:
    leaf_type = {"type": "string", "minLength": 1} if kind == "text" else {"type": "boolean"}
    per_entry = {row["id"]: _object({WIRE_KEY[target]: dict(leaf_type) for target in row["targets"]})
                 for row in entries}
    body = {"translations" if kind == "text" else "faithful": _object(per_entry)}
    if kind == "check":
        if include_numeric:
            from .numeric_equivalence import response_schema
            body["numeric_equivalence"] = response_schema()
        body["issues"] = {"type": "array", "items": _object({
            "id": {"type": "string", "enum": [row["id"] for row in entries]},
            "target": {"type": "string", "enum": sorted({WIRE_KEY[t] for row in entries for t in row["targets"]})},
            "issue": {"type": "string", "maxLength": 300}})}
    result = _object(body)
    if include_numeric:
        result["required"].remove("numeric_equivalence")
    return result


def _reviewed_terminology(master: Mapping[str, Any]) -> list[dict[str, str]]:
    """The plan's BOUND registry texts in every language the registry stores them in.

    Only reviewed texts the master already binds (registry_text_bindings, state
    BOUND): nothing is translated or invented for the reference."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for binding in (master.get("registry_text_bindings") or {}).values():
        if not isinstance(binding, Mapping) or binding.get("state") != "BOUND":
            continue
        texts = {WIRE_KEY[lang]: str(text) for lang, text in (binding.get("text_by_language") or {}).items()
                 if lang in WIRE_KEY and text}
        key = json.dumps(texts, sort_keys=True, ensure_ascii=False)
        if len(texts) > 1 and key not in seen:
            seen.add(key)
            out.append(texts)
    return out


def _wire(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {row["id"]: {"path": row["path"], "source_language": row["source_language"], "text": row["text"],
                        "targets": [WIRE_KEY[t] for t in row["targets"]]} for row in entries}


async def _dispatch(stage: str, prompt: str, payload: dict, schema: dict, items: int, max_output: int,
                    master: Mapping[str, Any], call: Any, record: Any, outcome: Any, deadline: float) -> dict:
    from .dispatch_budget import GENERATION_FINALIZATION_RESERVE_SECONDS

    seconds = deadline - time.monotonic() - GENERATION_FINALIZATION_RESERVE_SECONDS
    if seconds < MIN_ADAPTER_SECONDS / 2:
        raise PropagationRefused("PRESENTATION_REFRESH_NORMALIZATION_BUDGET")
    request = LLMRequest(
        system=[{"type": "text", "text": prompt}],
        user_message=json.dumps({"master_revision": master["revision"], **payload}, ensure_ascii=False),
        tool_schema=schema, tool_name=stage, generation_stage=stage, call_reason="doctor_edit_propagation",
        technical_attempt_limit=1, max_output_tokens=max_output, thinking_effort="low",
        routing_tier="balanced", deadline_s=seconds, generation_deadline_monotonic=deadline, answer_items=items,
    )
    try:
        async with asyncio.timeout(seconds):
            response = await call(request)
    except asyncio.CancelledError:
        raise
    except TimeoutError as exc:
        raise PropagationRefused("PRESENTATION_REFRESH_EXPIRED") from exc
    except PropagationRefused:
        raise
    except Exception as exc:
        failed = getattr(exc, "failed_call", None)
        if failed is not None:
            outcome.calls.append(failed)
        raise PropagationRefused(str(getattr(exc, "code", "") or "PRESENTATION_REFRESH_FAILED")) from exc
    outcome.calls.append(record(stage, items, response))
    return response.tool_input or {}


async def _translate(entries, master, call, record, outcome, deadline) -> dict[str, dict[str, str]]:
    from .context_estimator import count_tokens

    expansion = {**PRESENTATION_TOKEN_EXPANSION, ENGLISH: 1.5}
    visible = sum(math.ceil(count_tokens(row["text"]) * expansion[target]) + 16
                  for row in entries for target in row["targets"]) + 128
    # The check that follows needs its own minimum (MIN_ADAPTER_SECONDS, which the
    # start-up gate already reserves twice). A translation allowed every remaining
    # second was paid for and then left the check no time: the doctor's edit
    # showed in no language (fork C, D2).
    # THE PLAN'S REVIEWED WORDING IS ITS TERMINOLOGY (fork C, D3). The retired
    # translator received it and measured 23 -> 7 flagged sentences (preview A/B
    # 2026-10-07); the one-request refresh sent the source sentences only.
    reference = _reviewed_terminology(master)
    payload = {"source": {"entries": _wire(entries),
                          **({"reviewed_terminology": reference} if reference else {})}}
    answer = await _dispatch(TRANSLATE_STAGE, PROPAGATION_PROMPT, payload,
                             _schema_for(entries, "text"), sum(len(r["targets"]) for r in entries), visible,
                             master, call, record, outcome, deadline - MIN_ADAPTER_SECONDS)
    got = answer.get("translations") if isinstance(answer.get("translations"), dict) else {}
    back = {wire: lang for lang, wire in WIRE_KEY.items()}
    return {row["id"]: {back[key]: text for key, text in (got.get(row["id"]) or {}).items()
                        if key in back and isinstance(text, str)} for row in entries}


async def _check(entries, passing, master, call, record, outcome, deadline):
    from .numeric_equivalence import (VERIFY_PROMPT, EDIT_CONTEXT_PROMPT, bind_evidence,
                                      same_literal_numbers, can_resolve_words, evidence_visible_tokens)
    judged = [{**row, "targets": [t for t in row["targets"] if t in passing.get(row["id"], {})]}
              for row in entries if passing.get(row["id"])]
    items = sum(len(row["targets"]) for row in judged)
    visible = (items * VERIFICATION_TOKENS_PER_ITEM + VERIFICATION_ENVELOPE_TOKENS
               + math.ceil(items * 0.15) * VERIFICATION_ISSUE_TOKENS)
    translations = {row["id"]: {WIRE_KEY[t]: passing[row["id"]][t] for t in row["targets"]} for row in judged}
    # Numeric evidence always binds the final English master to its locale.
    # A localized doctor edit first needs independently confirmed English;
    # its original words then form that English's presentation in their locale.
    canonical = {}
    required = []
    for row in judged:
        texts = passing[row["id"]]
        english = row["text"] if row["source_language"] == ENGLISH else texts.get(ENGLISH)
        if not english:
            continue
        targets = {lang: text for lang, text in texts.items() if lang != ENGLISH}
        if row["source_language"] != ENGLISH:
            targets[row["source_language"]] = presented_text(row["text"], row["source_language"],
                                                            (master.get("plan") or {}).get("untranslated_terms") or ())
        canonical[row["id"]] = (english, targets)
        required.extend({"id": row["id"], "language": WIRE_KEY[lang]}
                        for lang, text in targets.items() if not same_literal_numbers(english, text, lang)
                        and can_resolve_words(english, text, lang))
    visible += evidence_visible_tokens((canonical[item["id"]][0], canonical[item["id"]][1][next(
        lang for lang, key in WIRE_KEY.items() if key == item["language"])]) for item in required)
    source_wire = _wire(judged)
    for identifier, (english, targets) in canonical.items():
        needed = [item["language"] for item in required if item["id"] == identifier]
        if not needed:
            continue
        source_wire[identifier]["numeric_equivalence"] = {
            "source": english, "targets": {WIRE_KEY[lang]: text for lang, text in targets.items() if WIRE_KEY[lang] in needed},
            "required_languages": needed}
    prompt = PROPAGATION_VERIFY_PROMPT + ("\n" + VERIFY_PROMPT + "\n" + EDIT_CONTEXT_PROMPT if required else "")
    answer = await _dispatch(VERIFY_STAGE, prompt,
                             {"source": {"entries": source_wire}, "translations": translations},
                             _schema_for(judged, "check", include_numeric=bool(required)), items, visible, master, call, record, outcome, deadline)
    faithful = answer.get("faithful") if isinstance(answer.get("faithful"), dict) else {}
    back = {wire: lang for lang, wire in WIRE_KEY.items()}
    confirmed = {row["id"]: {back[key] for key, value in (faithful.get(row["id"]) or {}).items()
                        if value is True and key in back and back[key] in row["targets"]}
            for row in judged}
    proofs = {}
    seen = {}
    required_keys = {(item["id"], item["language"]) for item in required}
    for row in answer.get("numeric_equivalence") or []:
        if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("language"), str):
            key = (row["id"], row["language"])
            if key in required_keys:
                seen.setdefault(key, []).append(row.get("alignments"))
    for row in judged:
        identifier, source_language = row["id"], row["source_language"]
        if identifier not in canonical:
            continue
        english, targets = canonical[identifier]
        for language, text in targets.items():
            if same_literal_numbers(english, text, language):
                continue
            rows = seen.get((identifier, WIRE_KEY[language]), [])
            evidence = bind_evidence(english, text, language, rows[0]) if len(rows) == 1 else None
            judged_target = ENGLISH if language == source_language else language
            if evidence is None:
                confirmed[identifier].discard(judged_target)
            elif judged_target in confirmed[identifier]:
                proofs.setdefault(identifier, {})[language] = evidence
        if source_language != ENGLISH and ENGLISH not in confirmed[identifier]:
            confirmed[identifier].clear()
            proofs.pop(identifier, None)
    return confirmed, proofs
