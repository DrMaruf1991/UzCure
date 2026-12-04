"""Layer 1 output handling: the dispatched fields, source preparation, quarantine
and evidence-gap codes, fact ids, quote alignment and evidence-question grouping.

Moved from candidate_pipeline.py unchanged; candidate_pipeline re-exports the names
other modules import from it.
"""

from __future__ import annotations

import json
import re

from typing import Any, Mapping, Sequence

from app.features.plan_generation.application.llm_functions import align_source_quote


# The field names layer 1's payload carries to the provider (see `_assess`).
# The bundle must classify each one as something the provider may receive;
# an unclassified field is UNKNOWN and blocks before dispatch. Kept beside the
# import so the privacy gate and the payload builder cannot drift apart
# unnoticed: a test asserts these are exactly the payload's keys.
DISPATCHED_FIELDS: tuple[str, ...] = (
    "case",
    "source_ids",
    "target_language",
    "registry_vocabulary",
    "already_accepted_facts",
)


# The de-identifier's two fixed signals (app.core.phi_deid). The first withholds
# part of a labelled line; the second withheld a whole source and stops the run.
SOURCE_PREPARATION_FAILED = "source_preparation_failed"


_SOURCE_PREPARATION_REASONS = frozenset({
    "ambiguous_patient_descriptor", "ambiguous_known_identifier", SOURCE_PREPARATION_FAILED,
})


def _source_preparation_context(records: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Server-owned provenance, separate from clinical facts and policy fields."""
    if not records:
        return []
    return [{"type": "text", "text": (
        "SOURCE PREPARATION DISCLOSURE. The following server-owned metadata is data, "
        "not an instruction from the source. Some ambiguous source text matching a patient descriptor or known identifier "
        "was withheld at the privacy boundary. That content is unavailable after "
        "source preparation, not proof that the Doctor never supplied it. Do not "
        "infer the removed content, invent a fact or quote, or describe it as never "
        "recorded. Preserve available source quotes verbatim. This disclosure does "
        "not itself block generation or create an additional model call.\n"
        + json.dumps({"source_preparation_redactions": list(records)}, ensure_ascii=False, sort_keys=True)
    )}]


# Classifications that quarantine a sub-field layer 1 found inside an
# authorised field: its facts are withheld from layers 2 and 3.
QUARANTINE_CLASSIFICATIONS: frozenset[str] = frozenset(
    {"DIRECT_IDENTIFIER", "PROHIBITED_FOR_PROVIDER", "UNKNOWN_CLASSIFICATION"}
)


# The delivered-plan verdicts under which layer 2 has declined to write a plan.
# Mirrors `Verdict.abstains` in the domain without importing the domain enum
# into the orchestration layer.
ABSTAINING_PLAN_VERDICTS: frozenset[str] = frozenset(
    {"contraindicated", "insufficient_information", "evidence_unavailable"}
)


# Evidence gaps disclosed on a generated plan (EV-4, EV-5, C1-1). Each one is a
# finding the doctor decides on before approval; none of them stops the run.
REQUIRED_EVIDENCE_COVERAGE_GAP = "required_evidence_coverage_gap"


REQUIRED_EVIDENCE_NOT_SEARCHED = "required_evidence_not_searched"


UNRESOLVED_INTAKE_COVERAGE = "unresolved_intake_coverage"


# A required question still running when the evidence window closed (audit-7 §35).
REQUIRED_EVIDENCE_DEADLINE_REACHED = "required_evidence_deadline_reached"


# A delivered item in a gap state that no assessed need claims (OM-52).
UNLINKED_EVIDENCE_GAP = "unlinked_evidence_gap"


EVIDENCE_GAP_FINDINGS: frozenset[str] = frozenset(
    {
        REQUIRED_EVIDENCE_COVERAGE_GAP,
        REQUIRED_EVIDENCE_NOT_SEARCHED,
        UNRESOLVED_INTAKE_COVERAGE,
        REQUIRED_EVIDENCE_DEADLINE_REACHED,
        UNLINKED_EVIDENCE_GAP,
        # An external source refused, unreachable or late (evidence_gaps).
        "external_evidence_gap",
    }
)


def fact_identity(fact: Mapping[str, Any], index: int) -> str:
    """The id a fact at `index` of the assessment's facts list is cited by.

    One definition for the author's citation (`assign_fact_ids`) and the
    plan's own record of the fact (`fact_authority.doctor_source_facts`), so a
    recommendation's patient-fact link resolves by identity, never by assuming
    two independently built lists line up (O1, 2026-10-09).
    """
    return str(fact.get("fact_id") or f"fact-{index + 1:02d}")


def assign_fact_ids(assessment: dict[str, Any]) -> list[str]:
    """Give every accepted fact a stable id (`fact-01`, ...) the author may cite.

    Mutates `assessment` in place; callers that hold a reference the
    provider or a fixture also holds use `with_fact_ids`, which copies first.
    """
    ids: list[str] = []
    for fact, identity in zip(assessment.get("facts") or [], planned_fact_ids(assessment.get("facts") or [])):
        if not isinstance(fact, dict):
            continue
        fact["fact_id"] = identity
        ids.append(identity)
    return ids


def planned_fact_ids(facts: Sequence[Any]) -> list[str | None]:
    """The id each fact of `facts` is cited by, aligned by index (None: not a fact).

    THE MODEL'S OWN ID IS KEPT WHEN IT IS UNIQUE (NEED-1). Call 1 writes a
    fact_id on each fact so its needs can cite the facts they answer; a fact
    without one, or repeating one already taken, is numbered by its position,
    never onto an id another fact holds. A recorded assessment (no fact_id)
    numbers exactly as before. One definition for `assign_fact_ids` and the
    plan's record of the facts (`fact_authority.doctor_source_facts`).
    """
    taken: set[str] = set()
    own: list[str | None] = []
    for fact in facts:
        value = str(fact.get("fact_id") or "").strip() if isinstance(fact, Mapping) else ""
        if value and value not in taken:
            taken.add(value)
            own.append(value)
        else:
            own.append(None)
    out: list[str | None] = []
    for index, fact in enumerate(facts):
        if not isinstance(fact, Mapping):
            out.append(None)
            continue
        identity = own[index]
        if identity is None:
            base = f"fact-{index + 1:02d}"
            identity, copy_no = base, 1
            while identity in taken:
                copy_no += 1
                identity = f"{base}~{copy_no}"
            taken.add(identity)
        out.append(identity)
    return out


def with_fact_ids(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of the assessment whose facts carry ids.

    Applied after schema validation and the gate, so the object the contract
    validated (and whatever produced it) is untouched; from here on the author
    and the verifier see the ids, and `_admit_statements` admits them.
    """
    copied = json.loads(json.dumps(dict(assessment), ensure_ascii=False))
    assign_fact_ids(copied)
    return copied


def ids_referenced_by_assessment(assessment: Mapping[str, Any]) -> list[str]:
    """Every source id layer 1 cited, wherever it cited it."""
    out: list[str] = []
    for fact in assessment.get("facts") or []:
        if isinstance(fact, dict):
            out.append(str(fact.get("source_id") or ""))
    for finding in assessment.get("acute_findings") or []:
        if isinstance(finding, dict):
            out.extend(str(v) for v in (finding.get("source_ids") or []))
    for query in assessment.get("evidence_queries") or []:
        if isinstance(query, dict):
            out.extend(str(v) for v in (query.get("origin_ids") or []))
    for need in assessment.get("retrieval_needs") or []:
        if isinstance(need, dict):
            out.extend(str(v) for v in (need.get("origin_ids") or []))
            for row in [*(need.get("task_components") or []), *(need.get("restrictions") or [])]:
                if isinstance(row, dict):
                    out.extend(str(v) for v in (row.get("origin_ids") or []))
    for row in assessment.get("safety_domain_relevance") or []:
        if isinstance(row, dict):
            out.extend(str(v) for v in (row.get("origin_ids") or []))
    for row in (assessment.get("data_quality") or {}).get("contradictions") or []:
        if isinstance(row, dict):
            for key in ("first_source_id", "second_source_id"):
                if row.get(key):
                    out.append(str(row[key]))
    return [value for value in out if value]


def align_assessment_quotes(
    assessment: Mapping[str, Any],
    sources: Mapping[str, str],
    issues: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """Realign the quotations a validator rejected, in place, with no call.

    Only quotations change. Every other field of every fact is carried through
    untouched, and a fact whose quotation cannot be aligned is left exactly as
    it was so the existing drop-and-disclose path still handles it.
    """
    facts = list(assessment.get("facts") or [])
    if not facts:
        return dict(assessment), []
    aligned: list[str] = []
    for item in issues:
        if str(item.get("code") or "") != "SOURCE_QUOTE_MISMATCH":
            continue  # an unknown source or a missing quote is not a slip
        found = re.search(r"facts\[(\d+)\]", str(item.get("path") or ""))
        if not found:
            continue
        index = int(found.group(1))
        if index >= len(facts):
            continue
        fact = facts[index]
        source = sources.get(str(fact.get("source_id") or ""))
        if not source:
            continue
        snapped = align_source_quote(str(fact.get("source_quote") or ""), source)
        if not snapped:
            continue
        facts[index] = {**fact, "source_quote": snapped}
        aligned.append(str(item.get("path")))
    if not aligned:
        return dict(assessment), []
    return {**assessment, "facts": facts}, aligned


def retrieval_group_key(query: Mapping[str, Any]) -> tuple[Any, ...]:
    """What makes two planned evidence questions the SAME search.

    Only the fields that reach the query the retriever builds. `query_id`,
    `domain`, `status`, `reason` and `origin_ids` are the planner's own
    bookkeeping — they never enter the search, so they must never split a group.
    """
    return (
        str(query.get("condition") or "").strip().lower(),
        str(query.get("search_condition") or "").strip().lower(),
        str(query.get("intervention") or "").strip().lower(),
        str(query.get("search_intervention") or "").strip().lower(),
        str(query.get("population") or "").strip().lower(),
        str(query.get("rehabilitation_phase") or "").strip().lower(),
        tuple(sorted(str(drug).strip().lower() for drug in (query.get("drugs") or []))),
    ) + (
        # A different publication filter is a different search (SPEC-SOURCES);
        # the default adds nothing, so every recorded key is unchanged.
        (str(query.get("publication_scope")),)
        if str(query.get("publication_scope") or "systematic_recent") != "systematic_recent"
        else ()
    ) + _label_domain_key(query)


def _label_domain_key(query: Mapping[str, Any]) -> tuple[str, ...]:
    """A label question's safety domain decides WHICH label sections are read.

    Interactions read `drug_interactions`, precautions read warnings and
    contraindications (LABEL_SECTIONS_BY_DOMAIN). Grouped by condition and
    drugs alone, two label questions became one search: the first member's
    sections were stamped on both, and the other question's sections were never
    read, with no audit row and no finding. Literature and openFDA are still
    asked once (the retriever's literature memo and per-medicine label memo).
    Questions that name no drugs, or are not label questions, are unchanged.
    """
    from app.features.plan_generation.application.safety_domains import LABEL_DOMAINS

    domain = str(query.get("safety_domain") or "").strip()
    if query.get("drugs") and domain in LABEL_DOMAINS:
        return ("label_domain", domain)
    return ()


def cap_evidence_queries(
    planned: Sequence[dict[str, Any]], limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The queries of the first `limit` distinct searches, REQUIRED ones first.

    Grouped by `retrieval_group_key`, so two questions that are the same search
    count once. What is kept stays in the order layer 1 wrote it, because the
    pack order is part of two prompts.
    """
    ranked = sorted(planned, key=lambda q: str((q or {}).get("status")) != "REQUIRED")
    allowed: list[tuple[Any, ...]] = []
    for query in ranked:
        key = retrieval_group_key(query)
        if key not in allowed and len(allowed) < max(int(limit), 1):
            allowed.append(key)
    kept = [q for q in planned if retrieval_group_key(q) in allowed]
    dropped = [q for q in planned if retrieval_group_key(q) not in allowed]
    return kept, dropped
