"""A doctor edits the plan in the language they read; the English master follows.

REQUIREMENT 1 (owner, 2026-10-09): doctors are never required to write in
English. The canonical plan stays ONE English master and the four languages
stay presentations derived from it, so an edit made in a presentation is not a
second master. It is turned into an edit of the English master here:

* every value that is not presented prose (sets, repetitions, durations,
  identifiers, laterality and other controlled fields, medication names and
  doses) is language-neutral and is taken exactly as the doctor saved it;
* a presented sentence the doctor left as it was maps back to the exact
  English it was verified against - no call, nothing re-worded;
* a sentence the doctor wrote or changed is kept verbatim, with its language,
  as the master's PENDING localized edit. It becomes English only through a
  presentation refresh: translated into English, checked deterministically
  (numbers, script, not a copy) and confirmed by an independent reviewer
  against the doctor's own words. Until then no presentation of the master is
  current - not even English - so nothing pending is approved or delivered.

Only shape, script and the plan's own verified pairs are used here. Which
language a sentence is written in is never guessed from a word list.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from .plan_presentations import (
    LOCALIZED_EDIT_KEY, _replace_text, content_revision, master_revision_of, materialize_presentation,
    pending_localized_edit, presentation_texts,
)

ENGLISH = "en"
PENDING_REASON = "localized_edit_pending"
NORMALIZED_REASON = "doctor_text_verified"


class LocalizedEditRefused(ValueError):
    """The edited presentation cannot be turned into a master edit."""

    def __init__(self, code: str, language: str, state: str = "INVALID"):
        super().__init__(code)
        self.code, self.language, self.state = code, language, state


def _contract(result: Mapping[str, Any]):
    from .presentation_authority import active_contract

    return active_contract(dict(result))


def current_view(master: Mapping[str, Any], views: Mapping[str, Any], language: str) -> tuple[dict[str, str], dict[str, str]]:
    """The presented texts the doctor is looking at in `language`, and the English
    each one is verified against (none for a pending sentence).

    A pending master is viewed in its edit's language exactly as the doctor saved
    it. Any other master is viewed through its READY presentation, which must
    materialize against it - a doctor cannot edit a view that is not current.
    """
    pending = pending_localized_edit(master)
    plan = master.get("plan") or {}
    english = presentation_texts(plan)
    if pending:
        if pending.get("language") != language:
            raise LocalizedEditRefused("PRESENTATION_NOT_READY", language, "STALE")
        waiting = pending.get("text_by_path") or {}
        view = dict(pending.get("view_text_by_path") or {})
        return view, {path: text for path, text in english.items() if path not in waiting}
    row = ((views.get("presentations") or {}).get(language) or {})
    if views.get("master_revision") != master.get("revision"):
        raise LocalizedEditRefused("PRESENTATION_NOT_READY", language, "STALE")
    try:
        presented = materialize_presentation(master, row, expected_language=language)
    except (ValueError, KeyError, TypeError, IndexError):
        state = str(row.get("state") or "MISSING")
        raise LocalizedEditRefused("PRESENTATION_NOT_READY", language,
                                   state if state in {"MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE"} else "INVALID") from None
    return presentation_texts(presented), english


def edited_view_to_master(result: Mapping[str, Any], edited: Mapping[str, Any], language: str) -> tuple[dict[str, Any], dict[str, str], dict[str, str], dict[str, str]]:
    """(English master body, pending {path: doctor's text}, the doctor's view {path: text},
    and the English each unchanged presented sentence was mapped back to).

    A sentence is unchanged when it is exactly what the doctor was shown at that
    path, or - after a reorder or deletion moved it - exactly one verified pair
    elsewhere in the plan. Anything else the doctor wrote is pending.
    """
    contract = _contract(result)
    if contract is None:
        raise LocalizedEditRefused("PRESENTATION_NOT_READY", language, "MISSING")
    master, views = contract
    view, english = current_view(master, views, language)
    lookup: dict[str, set[str]] = {}
    for path, text in view.items():
        if path in english:
            lookup.setdefault(text, set()).add(english[path])
    body = deepcopy(dict(edited))
    pending: dict[str, str] = {}
    mapped: dict[str, str] = {}
    saved = presentation_texts(body)
    for path, text in saved.items():
        if view.get(path) == text and path in english:
            target = english[path]
        elif len(lookup.get(text, ())) == 1:
            target = next(iter(lookup[text]))
        else:
            pending[path] = text
            continue
        mapped[path] = target
        _replace_text(body, path, target)
    if "output_language" in body:
        body["output_language"] = ENGLISH
    return body, pending, saved, mapped


def pending_master(revised: dict[str, Any], *, language: str, body: Mapping[str, Any],
                   pending: Mapping[str, str], saved: Mapping[str, str], mapped: Mapping[str, str]) -> dict[str, Any]:
    """`revised` (the English master of `body`) carrying the doctor's pending sentences.

    Server steps after the conversion (a registry selection binds an exercise's
    reviewed English name) may have replaced a pending sentence: such a path is
    no longer pending, and the doctor's view shows the registry's reviewed text
    in their language. The doctor's view is recomputed from the stored body so
    it always covers exactly the master's presented paths.
    """
    texts = presentation_texts(body)
    waiting = {path: text for path, text in pending.items() if texts.get(path) == text}
    if not waiting:
        return revised
    bindings = revised.get("registry_text_bindings") or {}
    view: dict[str, str] = {}
    for path, text in texts.items():
        bound = bindings.get(path) if isinstance(bindings.get(path), dict) else {}
        if path in waiting:
            view[path] = waiting[path]
        elif path in mapped and mapped[path] == text and path in saved:
            view[path] = saved[path]
        elif bound.get("state") == "BOUND" and (bound.get("text_by_language") or {}).get(language):
            view[path] = bound["text_by_language"][language]
        else:
            view[path] = text
    result = deepcopy(revised)
    result[LOCALIZED_EDIT_KEY] = {"language": language, "text_by_path": waiting, "view_text_by_path": view}
    result["revision"] = master_revision_of(result)
    return result


def mark_presentations_pending(views: dict[str, Any], master: Mapping[str, Any]) -> dict[str, Any]:
    """No locale of a pending master is current; verified pairs travel as reuse evidence."""
    for language, row in (views.get("presentations") or {}).items():
        reused = row.get("text_by_path") if row.get("state") == "READY" and language != ENGLISH else None
        row.update(state="STALE", reason=PENDING_REASON, text_by_path={},
                   revision=content_revision([master["revision"], language, {}]))
        if reused:
            source = presentation_texts(master.get("plan") or {})
            row["verified_text_by_path"] = {path: {"en": source[path], "text": text}
                                            for path, text in reused.items() if path in source}
    views["displayed_language"] = ENGLISH
    return views


def pending_view(master: Mapping[str, Any]) -> dict[str, Any]:
    """The plan body as the doctor saved it in their language."""
    pending = pending_localized_edit(master) or {}
    body = deepcopy(master.get("plan") or {})
    for path, text in (pending.get("view_text_by_path") or {}).items():
        try:
            _replace_text(body, path, text)
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    if "output_language" in body:
        body["output_language"] = pending.get("language")
    return body


def is_normalization_of(pending: Mapping[str, Any], normalized: Mapping[str, Any]) -> bool:
    """`normalized` is `pending` with exactly its pending sentences put into English."""
    edit = pending_localized_edit(pending)
    if not edit or pending_localized_edit(normalized) or master_revision_of(normalized) != normalized.get("revision"):
        return False
    waiting = edit.get("text_by_path") or {}
    after = presentation_texts(normalized.get("plan") or {})
    expected = deepcopy(pending.get("plan") or {})
    for path in waiting:
        if path not in after or not after[path].strip():
            return False
        _replace_text(expected, path, after[path])
    return expected == normalized.get("plan")


def english_problem(source: str, english: Any, declared: Any = (), *, check_numbers: bool = True,
                    source_language: str | None = None) -> str | None:
    """Why `english` is not an acceptable English rendering of `source`, or None.

    Shape and script only: empty, a number added, dropped or changed, Cyrillic
    letters in the English master, or the doctor's prose copied unchanged.
    """
    from app.features.plan_generation.infrastructure.language_check import observed_script, undeclared_prose_words

    if not isinstance(english, str) or not english.strip():
        return "The translation is missing."
    if check_numbers:
        from .numeric_equivalence import same_literal_numbers
        if source_language is None:
            return "The source language is required to verify numbers."
        if not same_literal_numbers(source, english, "en", source_language=source_language):
            return "A number differs from the clinician's text."
    if observed_script(english) not in {"latin", "unknown"}:
        return "The English text is not written in Latin script."
    names = [term for term in declared if isinstance(term, str)] if isinstance(declared, (list, tuple)) else []
    if english.strip() == source.strip() and (observed_script(source) == "cyrillic" or undeclared_prose_words(source, names)):
        return "The translation is the clinician's untranslated text."
    return None


def edit_provenance(master: Mapping[str, Any], normalized: Mapping[str, Any],
                    pairs: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """The audit record of one normalized edit: the doctor's words, their language, the English."""
    edit = pending_localized_edit(master) or {}
    return {"language": edit.get("language"), "pending_master_revision": master.get("revision"),
            "master_revision": normalized.get("revision"),
            "sentences": {path: dict(pair) for path, pair in pairs.items()}}


__all__ = [
    "LocalizedEditRefused", "PENDING_REASON", "NORMALIZED_REASON",
    "current_view", "edited_view_to_master", "pending_master", "mark_presentations_pending",
    "pending_view", "is_normalization_of", "edit_provenance", "english_problem",
]
