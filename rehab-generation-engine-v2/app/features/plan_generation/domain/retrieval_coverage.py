"""Whether every exercise need was searched by meaning: one judgment, one owner.

Pure function over the retrieval audit, so the infrastructure that writes the
audit (registry_retrieval: operator alert) and the application that reads it
(registry_orchestration: the doctor's finding) cannot judge it differently.
"""
from __future__ import annotations

from typing import Any, Mapping

_MEANING_SEARCHED = frozenset({"searched", "not_needed_exact_identity"})


def semantic_coverage(audit: Mapping[str, Any] | None) -> dict[str, Any]:
    """THE one judgment of whether every need was searched by meaning.

    `vector_state` describes ROW coverage (did the eligible library rows have a
    current vector); `embedding_egress_refused` records the needs the egress
    guard kept off the embedding request. Both consumers - the doctor's finding
    (registry_orchestration.retrieval_condition_findings) and the operator alert
    (registry_retrieval.retrieve_registry_by_need) - used to read `vector_state` alone, so one refused need beside a
    searched one read "searched" and was disclosed to nobody (whole-engine audit
    A1, reproduced on 84d10aad). Counts and reason codes only, never need text.
    """
    audit = audit or {}
    refused = [row for row in audit.get("embedding_egress_refused") or [] if isinstance(row, Mapping)]
    return {
        "complete": audit.get("vector_state") in _MEANING_SEARCHED and not refused,
        "needs_by_name_only": len(refused),
        "reasons": sorted({str(row.get("reason")) for row in refused}),
    }
