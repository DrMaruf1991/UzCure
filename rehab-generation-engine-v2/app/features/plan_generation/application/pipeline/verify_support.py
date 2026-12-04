"""Layer 3 bounds and repair scope: verification batch limits, the verifier's
evidence budget, safety-question ids, plan-leaf lookup and the replacement check.

Moved from candidate_pipeline.py unchanged; candidate_pipeline re-exports the names
other modules import from it.
"""

from __future__ import annotations

import json
import re

from typing import Any, Mapping

from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.application.ports import RegistryExercise


# How many claims one verification request judges. Verification stays ONE
# logical stage however many batches that takes: a claim is never dropped to
# make the count smaller.
MAX_VERIFY_BATCH = 120


MAX_VERIFY_VISIBLE_TOKENS = 32768  # same bounded visible ceiling as technical recovery


_EXERCISE_PATH = re.compile(r"^phases\.\d+\.exercises\.\d+(?:$|\.)")


_REPAIR_ALTERNATES = 5


def _states_nothing(value: Any) -> bool:
    """Null or empty. Structural only: 0 and False are stated values."""
    return value is None or (isinstance(value, (str, list, tuple, Mapping)) and len(value) == 0)


def _stated_values(row: Mapping[str, Any]) -> dict[str, Any]:
    """The row without the keys whose value states nothing, one level of nesting deep."""
    stated: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, Mapping):
            value = {inner: item for inner, item in value.items() if not _states_nothing(item)}
        if not _states_nothing(value):
            stated[key] = value
    return stated


# The verifier's evidence slice: the cited rows, then every row the safety
# questions retrieved, bounded here (measured slice mean 8.8k chars).
VERIFIER_EVIDENCE_CHAR_BUDGET = 24_000


# Which planned evidence questions are SAFETY questions: the ones Call 1 marks
# with its structured boolean `safety_question: true` (SPEC-X5). This reads
# the planner's own typed answer and nothing else. A keyword regex over the
# free-text `domain` ("safety"/"stop") decided it before, a language lexicon
# over model text; it is gone, and so is the dead `need_kind` branch no schema
# ever let the model write. A recorded assessment without the field names no
# safety question, so the verifier receives only the cited passages for it.


def safety_query_ids(assessment: Mapping[str, Any] | None) -> set[str]:
    """The query ids of the evidence questions layer 1 marked `safety_question`."""
    ids: set[str] = set()
    for query in (assessment or {}).get("evidence_queries") or []:
        if not isinstance(query, Mapping):
            continue
        query_id = str(query.get("query_id") or "").strip()
        if query_id and query.get("safety_question") is True:
            ids.add(query_id)
    # B2B: the one question per relevant safety domain the server searched is
    # a safety question by its typed slot, whatever its boolean says.
    from ..safety_domains import safety_domain_query_ids

    return ids | safety_domain_query_ids(assessment or {})


# The plan's safety leaves: its safety alerts. Their paths, not their content,
# decide what the guards below apply to.
_SAFETY_LEAF_PATH = re.compile(r"^safety_alerts(?:\.|$)")


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def is_safety_leaf(path: str) -> bool:
    return bool(_SAFETY_LEAF_PATH.match(str(path or "")))


def plan_leaf(plan: Any, path: str) -> Any:
    """The value at a dotted plan path, or None."""
    node = plan
    for segment in str(path or "").split("."):
        if isinstance(node, list):
            if not segment.isdigit() or int(segment) >= len(node):
                return None
            node = node[int(segment)]
        elif isinstance(node, Mapping):
            node = node.get(segment)
        else:
            return None
    return node


def repaired_exercise_unbound(
    original: Any,
    replacement: Any,
    registry: Mapping[str, RegistryExercise],
    target_language: str,
) -> str | None:
    """Why a repaired exercise could not be bound to the registry, or None.

    A repair may keep a registry exercise or replace it with another OFFERED
    registry row; it may not return one without a registry id (which unbinds
    the reviewed name, instructions and video), and it may not name a row the
    registry cannot name in the plan language (which the binding step cannot
    bind). A model-authored exercise stays model-authored unless the repair
    names an offered, nameable row. Structure only: no clinical judgement.
    """
    if not isinstance(replacement, Mapping):
        return None

    def bound_id(exercise: Any) -> str:
        if not isinstance(exercise, Mapping):
            return ""
        return str(exercise.get("exercise_id") or exercise.get("registry_id") or "")

    was = bound_id(original)
    now = bound_id(replacement)
    if was in registry and not now:
        return "REGISTRY_BINDING_DROPPED"
    if now:
        row = registry.get(now)
        if row is None:
            return "REGISTRY_ID_NOT_OFFERED"
        if registry_display_name(row, target_language or "en") is None:
            return "REGISTRY_TRANSLATION_UNAVAILABLE"
    return None


def _binding(provenance: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The (channel, id) a claim is bound to, or None when it is unbound."""
    provenance = provenance or {}
    channel = str(provenance.get("channel") or "")
    for key in ("pmid", "evidence_id", "registry_id", "patient_fact_id", "clinician_fact_id"):
        if provenance.get(key):
            return channel, str(provenance[key])
    return None


def safety_replacement_narrows(
    original_provenance: Mapping[str, Any] | None,
    new_provenance: Mapping[str, Any] | None,
    original_value: Any,
    new_value: Any,
) -> str | None:
    """Why a bounded repair of a SAFETY leaf is a substitution, not a repair.

    Measured on staging (72 h to 2026-09-29): 133 safety REPLACEs, median
    length 0.54 of the original, 15 dropped every number; a numeric stop
    criterion came back as a number-free symptom bound to a registry
    precaution, and the recheck verified the substitute, not the loss. A
    repair may reword a safety leaf on the SAME binding; one that moves it to
    a different source, or drops every number the author wrote, is replacing
    the safety content, which is the doctor's decision. Structural only - no
    clinical rule decides it.
    """
    before = _binding(original_provenance)
    after = _binding(new_provenance)
    if before is not None and after != before:
        return "SAFETY_REPAIR_CHANGED_BINDING"
    numbers_before = set(_NUMBER.findall(json.dumps(original_value, ensure_ascii=False)))
    numbers_after = set(_NUMBER.findall(json.dumps(new_value, ensure_ascii=False)))
    if numbers_before and not (numbers_before & numbers_after):
        return "SAFETY_REPAIR_DROPPED_THRESHOLDS"
    return None


def _paths_reason(noun: str, paths) -> str:
    """PHI-free call reason naming the plan paths that caused the request."""
    ordered = sorted({str(p) for p in paths if p})
    return f"{len(ordered)} {noun}{'' if len(ordered) == 1 else 's'}: " + ", ".join(ordered)
