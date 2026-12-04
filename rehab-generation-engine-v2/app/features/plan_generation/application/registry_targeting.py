"""Technical identity/availability observations; never clinical suitability."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# One letter, many keyboards (OM-69). Uzbek Latin writes oʻ/gʻ with U+02BB
# (1,321 registry uz names), and people and models type the same letter as an
# ASCII apostrophe, a typographic quote or a backtick. U+02BB is a letter, the
# others are punctuation, so the same word split into two tokens on one side
# only and an owned name never matched. Orthography, not vocabulary: every
# apostrophe form is read as the letter U+02BB on BOTH sides of a comparison.
_APOSTROPHES = str.maketrans({
    mark: "\u02bb" for mark in ("'", "`", "\u00b4", "\u2018", "\u2019", "\u02bc", "\u02b9")
})


def registry_text_form(value: Any) -> str:
    """The one comparison form of registry and case text.

    Unicode NFKC (a decomposed Cyrillic й or a compatibility character
    compares equal to its composed form), apostrophe forms unified, casefold.
    Applied identically to the registry's own text and to the text it is
    compared with; no word is added, removed or translated.
    """
    if not isinstance(value, str):
        return ''
    return unicodedata.normalize('NFKC', value).translate(_APOSTROPHES).casefold()


def registry_name_key(value: str) -> str:
    # Formatting separators may differ, but numeric qualifiers and meaningful
    # symbols cannot disappear. This key is used only in an owned-name lookup.
    if not isinstance(value, str):
        return ''
    return ' '.join(re.findall(r'[^\W_]+|[%*;]', registry_text_form(value)))


def functional_target_observations(
    matches: list[list[tuple[str, str]]], offered_ids: set[str], *, include_names: bool = True
) -> dict[str, Any]:
    """Only retained registry identities enter metadata, never unknown input text.

    An ordinal joins the protected model transcript when investigation needs the
    original request. 'unmatched' refers to this active-index snapshot and exact
    identity lookup; it is not a catalogue-wide absence or clinical-fit claim.
    """
    targets = []
    for index, bucket in enumerate(matches):
        offered = [identifier for identifier, _ in bucket if identifier in offered_ids]
        # A task phrase can match many registry rows; the record names the
        # rows actually offered (or, when none was, the best-ranked three),
        # never the whole ranked bucket.
        named = [(i, n) for i, n in bucket if i in offered_ids] or bucket[:3]
        targets.append({
            'input_index': index,
            'status': 'offered' if offered else ('limited' if bucket else 'unmatched'),
            'canonical_names': list(dict.fromkeys(name for _, name in named)) if include_names else [],
            'matching_candidate_count': len(bucket),
            'offered_ids': offered,
        })
    return {
        'state': 'observed',
        'scope': 'active_registry_exact_name_snapshot',
        'clinical_fit_assessed': False,
        'targets': targets,
    }


# ── Registry-derived lexical relevance (RG-1, RG-2) ─────────────────────────
#
# Every weight below is computed from the active registry rows themselves:
# the words of their maintained names, aliases and four-language labels, and
# how many rows use each word. Nothing here names a condition, an exercise, a
# specialty or a clinical word; a registry that gains rows changes the weights
# without a code change.

# Share of a task phrase's information (IDF mass) that a row's own identity
# words must carry for the row to be a retrieval candidate for that phrase.
# A lexical cut on registry words, not a clinical threshold: it keeps a
# phrase from matching a row that shares only its commonest words.
TASK_PHRASE_COVERAGE = 0.5


def identity_words(value: Any) -> list[str]:
    """The identity key's words (formatting removed, qualifiers and symbols kept)."""
    return registry_name_key(value).split() if isinstance(value, str) else []


class TaskPhraseIndex:
    """Which registry rows a free task phrase names, weighted by registry usage.

    `documents[i]` is the word set of row i's maintained identity (canonical
    name, aliases, labels in every language). A word's weight is its inverse
    document frequency over these rows, so a word most rows share (a function
    word, a generic noun) carries little, and a word the registry never uses
    carries the most: an unknown word in a phrase lowers every row's coverage
    instead of being ignored.
    """

    def __init__(self, documents: list[frozenset[str]]):
        import math

        self.documents = documents
        frequency: dict[str, int] = {}
        self._rows_with: dict[str, list[int]] = {}
        for index, words in enumerate(documents):
            for word in words:
                frequency[word] = frequency.get(word, 0) + 1
                self._rows_with.setdefault(word, []).append(index)
        total = len(documents)
        self._weight = lambda word: math.log((total + 1) / (frequency.get(word, 0) + 0.5))

    def shares(self, phrase: str) -> dict[int, float]:
        """Row index -> share of the phrase's weight that the row's identity carries."""
        words = set(identity_words(phrase))
        if not words:
            return {}
        weights = {word: self._weight(word) for word in words}
        mass = sum(weights.values())
        if mass <= 0:
            return {}
        # Only rows that use one of the phrase's words can carry any of it.
        found: dict[int, float] = {}
        for index in set().union(*(self._rows_with.get(word, ()) for word in words)):
            shared = words & self.documents[index]
            found[index] = sum(weights[word] for word in shared) / mass
        return found

    def coverage(self, phrase: str) -> dict[int, float]:
        """The rows carrying at least TASK_PHRASE_COVERAGE of the phrase: its candidates."""
        return {
            index: share for index, share in self.shares(phrase).items()
            if share >= TASK_PHRASE_COVERAGE
        }
