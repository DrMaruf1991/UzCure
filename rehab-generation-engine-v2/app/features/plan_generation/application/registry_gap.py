"""An authored (non-registry) exercise must justify itself against the offered pool.

RG-3 (P0). The author was told the registry is "a fast path and a SUBSET" and
to author anything the catalogue does not contain, with no stated reason, and
nothing on the server compared the result with the rows it had been offered.
Staging 84b2265e (ru) bound 0 of 40 offered rows and authored 5 exercises,
among them stair practice with a handrail while GER_FALL_STAIR_TRAIN_001 sat in
its pool (the uz job bound that very row for the same need); 26 of 64 delivered
exercises in the audited jobs were AI-written, several without sets or reps,
and the verifier marked them SUPPORTED.

This module states, for each authored exercise in the plan body, what the
doctor must decide, from the plan and the offered registry rows only:

* REGISTRY_GAP_REASON_MISSING: the author gave no reason why no offered row fits;
* OFFERED_REGISTRY_ROW_SIMILAR: an offered row's own maintained names carry
  most of the authored name (deterministic word comparison over registry
  names, aliases and four-language labels; no synonym or keyword list, and a
  name match is a review prompt, not a claim of clinical equivalence);
* DOSE_MISSING: no sets, reps, duration or hold is prescribed.

Nothing is removed: generate broadly, warn precisely. The doctor decides each
one before approval (a C4 finding with its own disposition).
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, Mapping, Sequence

from .registry_targeting import TASK_PHRASE_COVERAGE

GAP_REASON_FIELD = "registry_gap_reason"
FINDING_KIND = "ai_exercise_registry_review"
_DOSE_FIELDS = ("sets", "reps", "duration_minutes", "hold_seconds")
_SIMILAR_ROWS_SHOWN = 3


def _words(value: Any) -> list[str]:
    return re.findall(r"[^\W_]+", value.casefold()) if isinstance(value, str) else []


def _same_word(a: str, b: str) -> bool:
    """Equal, or the same stem under a short inflectional ending.

    Language-agnostic morphology: two words of four or more letters that agree
    on everything except at most the last two letters of the longer one
    ("лестницы" / "лестнице", "ходьба" / "ходьбы"). No word list.
    """
    if a == b:
        return True
    shortest = min(len(a), len(b))
    if shortest < 4:
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    return common >= max(4, max(len(a), len(b)) - 2)


def _row_names(row: Any) -> list[str]:
    names = [
        getattr(row, "canonical_name", None),
        getattr(row, "display_name_en", None),
        getattr(row, "display_name_ru", None),
        getattr(row, "display_name_uz", None),
        getattr(row, "display_name_uz_latn", None),
        getattr(row, "display_name_uz_cyrl", None),
        *(getattr(row, "aliases", None) or []),
    ]
    return [name for name in names if isinstance(name, str) and name.strip()]


def similar_offered_rows(name: str, candidates: Sequence[Any]) -> list[tuple[str, float]]:
    """Offered rows whose own names carry most of what `name` shares with the pool.

    Only the authored name's words that some offered row's names use can say
    which row it resembles; words no offered row uses (the patient-specific
    framing: "with a physiotherapist", "usual walking aid") are left out of
    the comparison rather than counted against every row. Word weights are
    inverse document frequencies over the offered rows' own names, so a word
    most rows share ("training", "тренировка") carries little. A row is
    similar when it carries at least TASK_PHRASE_COVERAGE of that weight
    through at least two of the words (or every word of a one-word name).
    """
    query = list(dict.fromkeys(_words(name)))
    if not query or not candidates:
        return []
    documents = [
        (str(getattr(row, "exercise_id", "") or ""), {w for n in _row_names(row) for w in _words(n)})
        for row in candidates
    ]
    total = len(documents)
    frequency = {
        word: sum(1 for _, words in documents if any(_same_word(word, other) for other in words))
        for word in query
    }
    known = [word for word in query if frequency[word]]
    if not known:
        return []
    weights = {word: math.log((total + 1) / (frequency[word] + 0.5)) for word in known}
    mass = sum(weights.values())
    if mass <= 0:
        return []
    needed = min(2, len(query))
    found: list[tuple[str, float]] = []
    for identifier, words in documents:
        matched = [word for word in known if any(_same_word(word, other) for other in words)]
        share = sum(weights[word] for word in matched) / mass
        if identifier and len(matched) >= needed and share >= TASK_PHRASE_COVERAGE:
            found.append((identifier, round(share, 3)))
    return sorted(found, key=lambda item: (-item[1], item[0]))


def _has_dose(exercise: Mapping[str, Any]) -> bool:
    for key in _DOSE_FIELDS:
        value = exercise.get(key)
        if isinstance(value, bool) or value in (None, "", 0):
            continue
        return True
    return False


def authored_exercises(plan: Mapping[str, Any]) -> Iterable[tuple[str, Mapping[str, Any]]]:
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, Mapping):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, Mapping):
                continue
            if exercise.get("exercise_id") or exercise.get("registry_id"):
                continue
            yield f"phases.{phase_index}.exercises.{exercise_index}", exercise


def registry_gap_review(
    plan: Mapping[str, Any], candidates: Sequence[Any]
) -> list[dict[str, Any]]:
    """One review row per authored exercise that needs the doctor's decision."""
    rows: list[dict[str, Any]] = []
    offered = {str(getattr(row, "exercise_id", "") or ""): row for row in candidates}
    for path, exercise in authored_exercises(plan):
        name = str(exercise.get("name") or "").strip()
        reason = str(exercise.get(GAP_REASON_FIELD) or "").strip()
        similar = similar_offered_rows(name, candidates)[:_SIMILAR_ROWS_SHOWN]
        problems = []
        if not reason:
            problems.append("REGISTRY_GAP_REASON_MISSING")
        if similar:
            problems.append("OFFERED_REGISTRY_ROW_SIMILAR")
        if not _has_dose(exercise):
            problems.append("DOSE_MISSING")
        if not problems:
            continue
        rows.append({
            "path": path,
            "name": name,
            "problems": problems,
            "author_gap_reason": reason,
            "similar_registry_ids": [identifier for identifier, _ in similar],
            "similar_registry_shares": [share for _, share in similar],
            "_similar_rows": [offered[identifier] for identifier, _ in similar if identifier in offered],
        })
    return rows
