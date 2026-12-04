"""Translate a clinical case into Uzbek and Russian.

WHY THIS EXISTS
---------------
`doctor_clinical_cases` stored one English `title` and one English `content`
JSON, so the My Hub "Clinical cases" tab rendered identical English to every
doctor — verified live, byte for byte, in all three languages. v1054 adds
title_uz/title_ru/content_uz/content_ru; this fills them.

THE HARD PART IS NOT THE TRANSLATION, IT IS THE SHAPE
----------------------------------------------------
`content` is a free-form clinical JSON blob whose keys the UI and the answer
checker both read (`options`, `correct_answer`, `explanation`, ...). A
translation that renames a key, drops one, or turns a list into a string
produces a case that renders wrong or marks a doctor's answer incorrectly.

So the LLM output is never trusted on faith. `same_shape()` compares the
translated structure against the source key-for-key and type-for-type, and a
mismatch is REJECTED — the case keeps its English content and the caller can
see why. Falling back to readable English beats writing a corrupted case.

Answer keys are deliberately NOT translated: `correct_answer: "B"` must stay
"B" in every language or the completion endpoint starts disagreeing with the
card the doctor read.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Values that must survive translation untouched: they are identifiers or
# graded answers, not prose.
_NON_TRANSLATABLE_KEYS = frozenset(
    {
        "correct_answer",
        "correct_option",
        "answer",
        "answer_key",
        "id",
        "case_type",
        "difficulty",
        "specialty",
        "week_label",
        "pmid",
        "doi",
        "icd10",
        "icd_10",
        "url",
        "reference_url",
    }
)

_LANGS = ("uz", "ru")


def same_shape(source: Any, candidate: Any, _path: str = "") -> tuple[bool, str]:
    """Structural equality check: same keys, same container types, same lengths.

    Returns (ok, reason). `reason` names the first divergence with its path so
    a rejection is diagnosable rather than a bare False.

    Scalars are NOT compared by value — that is the point of translating — but
    a string must stay a string and a list must keep its length, because the UI
    indexes into `options` and the grader compares against a fixed letter.
    """
    if isinstance(source, dict):
        if not isinstance(candidate, dict):
            return False, f"{_path or 'root'}: expected object, got {type(candidate).__name__}"
        missing = set(source) - set(candidate)
        if missing:
            return False, f"{_path or 'root'}: missing key(s) {sorted(missing)}"
        extra = set(candidate) - set(source)
        if extra:
            return False, f"{_path or 'root'}: unexpected key(s) {sorted(extra)}"
        for k in source:
            ok, why = same_shape(source[k], candidate[k], f"{_path}.{k}" if _path else str(k))
            if not ok:
                return False, why
        return True, ""

    if isinstance(source, list):
        if not isinstance(candidate, list):
            return False, f"{_path}: expected list, got {type(candidate).__name__}"
        if len(source) != len(candidate):
            return False, f"{_path}: list length {len(candidate)} != {len(source)}"
        for i, (a, b) in enumerate(zip(source, candidate)):
            ok, why = same_shape(a, b, f"{_path}[{i}]")
            if not ok:
                return False, why
        return True, ""

    if isinstance(source, str):
        if not isinstance(candidate, str):
            return False, f"{_path}: expected string, got {type(candidate).__name__}"
        return True, ""

    if isinstance(source, bool):
        # bool before int: bool IS an int in Python and would pass the int check
        return (
            (True, "")
            if isinstance(candidate, bool)
            else (False, f"{_path}: expected bool, got {type(candidate).__name__}")
        )

    if isinstance(source, (int, float)):
        if isinstance(candidate, bool) or not isinstance(candidate, (int, float)):
            return False, f"{_path}: expected number, got {type(candidate).__name__}"
        return True, ""

    if source is None:
        return (True, "") if candidate is None else (False, f"{_path}: expected null")

    return True, ""


def preserved_values_intact(source: Any, candidate: Any) -> tuple[bool, str]:
    """Answer keys and identifiers must come back byte-identical.

    A translated `correct_answer` silently re-grades every doctor who answers
    that case, which is worse than an untranslated card.
    """
    if isinstance(source, dict) and isinstance(candidate, dict):
        for k, v in source.items():
            if k in _NON_TRANSLATABLE_KEYS:
                if candidate.get(k) != v:
                    return False, f"{k} changed: {v!r} -> {candidate.get(k)!r}"
            else:
                ok, why = preserved_values_intact(v, candidate.get(k))
                if not ok:
                    return False, why
    elif isinstance(source, list) and isinstance(candidate, list):
        for a, b in zip(source, candidate):
            ok, why = preserved_values_intact(a, b)
            if not ok:
                return False, why
    return True, ""


def validate_translation(source_content: dict, translated: Any) -> tuple[bool, str]:
    """Both gates a translated `content` must pass before it is stored."""
    ok, why = same_shape(source_content, translated)
    if not ok:
        return False, f"shape: {why}"
    ok, why = preserved_values_intact(source_content, translated)
    if not ok:
        return False, f"preserved: {why}"
    return True, ""


_LANG_NAMES = {
    "uz": "Uzbek (Latin script)",
    "ru": "Russian",
}


def _content_is_already_localised(content: dict) -> bool:
    """True when `content` carries its own `_uz`/`_ru` keys for a base field.

    The generator has always written them; nothing read them. One suffixed pair
    beside a base key is proof enough — a partially translated blob is still
    better served by its own keys than by a wholesale re-translation.
    """
    if not isinstance(content, dict):
        return False
    for key in content:
        for lang in _LANGS:
            suffix = f"_{lang}"
            if key.endswith(suffix) and key[: -len(suffix)] in content:
                return True
    return False


def _build_prompt(title: str, content, specialty: str, case_type: str, lang: str) -> str:
    """`content=None` asks for the TITLE ONLY — the usual case, because the
    stored content already carries its own per-language keys."""
    target = _LANG_NAMES.get(lang, lang)
    if content is None:
        return (
            f"Case type: {case_type}\nSpecialty: {specialty}\n"
            f"English title: {title}\n\n"
            f"Translate ONLY this clinical case title into {target}, for "
            "practising physicians.\n"
            "Formal clinical register, written natively — never a "
            "transliteration. Preserve clinical meaning, abbreviations "
            "(ECG, STEMI, ST) and any numbers exactly.\n\n"
            "Return ONLY valid JSON, nothing else:\n"
            f'{{ "title_{lang}": "the translated title" }}\n'
            "No markdown fences. No commentary."
        )
    return (
        f"Case type: {case_type}\nSpecialty: {specialty}\n"
        f"English title: {title}\n"
        f"English content JSON:\n{json.dumps(content, ensure_ascii=False)}\n\n"
        f"Translate this clinical teaching case for practising physicians into "
        f"{target}.\n\n"
        "RULES — a violation makes the output unusable:\n"
        "1. Return the content object with EXACTLY the same keys, nesting, list "
        "lengths and value types. Translate only the human-readable STRING "
        "values.\n"
        "2. NEVER translate or reorder answer keys and identifiers: "
        f"{sorted(_NON_TRANSLATABLE_KEYS)}. Copy them verbatim. If "
        'correct_answer is "B" it stays "B" in every language.\n'
        "3. Keep option labels aligned: option A must be the translation of "
        "option A in English, in the same position.\n"
        "4. Russian: formal medical register. Uzbek: plain professional Uzbek "
        "in Latin script, no loan-word jargon. Written natively, never a "
        "transliteration of the English.\n"
        "5. Preserve clinical meaning exactly. Do not add, omit or soften "
        "findings, doses or figures.\n\n"
        "Return ONLY valid JSON, and NOTHING else:\n"
        "{\n"
        f'  "title_{lang}": "the translated title",\n'
        f'  "content_{lang}": {{ ...same shape as the English content... }}\n'
        "}\n"
        "No markdown fences. No commentary. Do not repeat the English."
    )


def _strip_fences(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) > 1:
            raw = parts[1]
            if raw.startswith("json"):
                raw = raw[4:]
    return raw.strip()


async def translate_clinical_case(
    title: str,
    content: dict,
    specialty: str = "general",
    case_type: str = "case_of_week",
) -> dict:
    """Return {title_uz, title_ru, content_uz, content_ru, rejected_reason}.

    Never raises and never returns a partially-valid translation: a language
    that fails validation is dropped, so the card falls back to English for
    that language only. `rejected_reason` records why, so a silent
    English-everywhere regression cannot masquerade as success.
    """
    out: dict = {
        "title_uz": None,
        "title_ru": None,
        "content_uz": None,
        "content_ru": None,
        "rejected_reason": None,
    }
    if not isinstance(content, dict) or not title:
        out["rejected_reason"] = "empty_source"
        return out

    # THE CONTENT IS USUALLY ALREADY TRANSLATED — check before spending tokens.
    #
    # Discovered from the live data, not from the code: `content` carries its
    # own per-language keys (`clinical_context_uz`, `question_ru`,
    # `options_uz`, `explanation_ru`), written at generation time. All nine
    # production cases had them, fully populated, while the card displayed
    # only an untranslated title and none of the body.
    #
    # So re-translating the whole blob is wasted money and a needless risk: it
    # was also the source of the `uz:shape: missing key(s)` rejections, because
    # a faithful translation of a source that already contains `_ru`/`_uz`
    # keys cannot match the source's shape.
    #
    # Only the TITLE genuinely lacks a translation. That is all this asks for.
    if _content_is_already_localised(content):
        out["content_note"] = "content_already_localised"
        content_for_prompt = None
    else:
        content_for_prompt = content

    # ONE LANGUAGE PER CALL, deliberately.
    #
    # The first version asked for both at once and came back
    # `llm_error:JSONDecodeError` against production. Asking for uz AND ru
    # meant emitting the whole clinical content object TWICE in one response,
    # which ran past the token ceiling and truncated mid-JSON — unparseable,
    # and indistinguishable from a model that simply misbehaved.
    #
    # Splitting halves the output per call, and a failure in one language no
    # longer costs the other. It also keeps each call well inside the gateway
    # timeout: a single case took 58s for both languages, which is why a
    # 10-case backfill returned 499 Client Closed Request.
    rejects = []
    for lang in _LANGS:
        try:
            from app.services.llm_router import get_llm_router

            response = await get_llm_router().generate_subtask(
                _build_prompt(title, content_for_prompt, specialty, case_type, lang),
                max_tokens=8000,
                system_instruction=(
                    "You are a multilingual medical educator. Output strictly valid "
                    "JSON with the exact structure requested, written natively in "
                    "the target language's clinical register."
                ),
            )
            raw = _strip_fences(response.text or "")
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            # Say WHAT came back, not just that parsing failed. Without this the
            # production failure above was a dead end. Teaching content only —
            # no PHI passes through this path.
            head = (raw or "")[:120].replace("\n", " ") if "raw" in dir() else ""
            tail = (raw or "")[-60:].replace("\n", " ") if "raw" in dir() else ""
            logger.warning(
                "[ClinicalCaseTranslation] %s unparseable at pos %s; head=%r tail=%r",
                lang,
                getattr(exc, "pos", "?"),
                head,
                tail,
            )
            rejects.append(f"{lang}:json_error@{getattr(exc, 'pos', '?')} head={head!r}")
            continue
        except Exception as exc:  # noqa: BLE001 - never break generation on a translation
            logger.warning("[ClinicalCaseTranslation] %s failed: %s", lang, type(exc).__name__)
            rejects.append(f"{lang}:llm_error:{type(exc).__name__}")
            continue

        t = data.get(f"title_{lang}") or data.get("title")
        if not isinstance(t, str) or not t.strip():
            rejects.append(f"{lang}:missing_title")
            continue

        if content_for_prompt is not None:
            c = data.get(f"content_{lang}") or data.get("content")
            ok, why = validate_translation(content, c)
            if not ok:
                logger.warning("[ClinicalCaseTranslation] %s rejected — %s", lang, why)
                rejects.append(f"{lang}:{why}")
                continue
            out[f"content_{lang}"] = c

        out[f"title_{lang}"] = t.strip()

    if rejects:
        out["rejected_reason"] = "; ".join(rejects)
    return out
