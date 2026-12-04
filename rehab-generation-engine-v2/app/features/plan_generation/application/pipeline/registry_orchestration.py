"""The orchestrator's registry-first rules (owner design, 2026-10-05).

"External LLM is orchestrator. It shouldn't retrieve all exercises to the
condition; it should select first from the full internal repo (exercises,
4-language instructions, videos); if not found it will retrieve externally."

The model decides; the server owns every identity and enforces:

  * Call 1 names what to search (`retrieval_needs`: one English query per
    need). The server searches the WHOLE registry per need and offers each
    need's few candidates to Call 2 (`registry_candidates_by_need`). The
    registry itself is never sent.
  * Call 2 decides per need (`need_decisions`): REGISTRY with one of THAT
    need's offered ids for a full fit, PARTIAL_INTERNAL_FIT with an offered id
    and residual-task query, or NO_INTERNAL_FIT with an external query. A registry
    exercise names the need it serves (`need_id`); an id not offered for that
    need is withheld (V2-N1). A registry exercise needs no evidence retrieval.
  * Assess plans conditional exercise evidence questions before Author;
    internal retrieval runs first. Unknown clinical adequacy does not become
    a fit merely because an identity matched. Author uses the retrieved
    evidence in the same call, with no paid continuation. An exercise outside the
    registry is kept only when it cites a PMID the server retrieved; otherwise
    it is withheld with a Doctor Attention finding. Never from memory.
  * Force-match: the verifier judges whether each registry exercise fits the
    need it names (reason code NEED_MISMATCH); a refusal withholds it.

Nothing here is clinical knowledge: identities, membership and citations only.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable, Iterator, Mapping, Sequence

# Needs one Call 1 may name; the retrieval service's own bound (registry_retrieval.MAX_NEEDS).
MAX_RETRIEVAL_NEEDS = 24
MAX_NEED_QUERY_CHARS = 300

DECISION_REGISTRY = "REGISTRY"
DECISION_PARTIAL_INTERNAL_FIT = "PARTIAL_INTERNAL_FIT"
DECISION_NO_INTERNAL_FIT = "NO_INTERNAL_FIT"

# Withhold reasons the server records for an exercise path. Each one removes the
# exercise whatever the verifier said of it, and each has a 4-language finding.
REASON_UNOFFERED = "registry:UNOFFERED_EXERCISE_ID"
REASON_AUTHORED_UNCITED = "registry:AUTHORED_EXERCISE_UNCITED"
REASON_REFINEMENT_BLOCKED = "registry:INTERNAL_REFINEMENT_BLOCKED"
REASON_NOT_OFFERED_FOR_NEED = "registry:EXERCISE_NOT_OFFERED_FOR_NEED"
REASON_NEED_MISMATCH = "registry:NEED_MISMATCH"
SERVER_WITHHELD_EXERCISE_REASONS = frozenset(
    {REASON_UNOFFERED, REASON_AUTHORED_UNCITED, REASON_NOT_OFFERED_FOR_NEED, REASON_NEED_MISMATCH,
     REASON_REFINEMENT_BLOCKED}
)

# The verifier's reason code for "this registry exercise does not serve the need it names".
NEED_MISMATCH_CODE = "NEED_MISMATCH"

# Finding kinds (each has a four-language sentence in review_localization).
AUTHORED_EXERCISE_UNCITED_WITHHELD = "authored_exercise_uncited_withheld"
REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD = "registry_exercise_need_unbound_withheld"
REGISTRY_EXERCISE_NEED_MISMATCH_WITHHELD = "registry_exercise_need_mismatch_withheld"
REGISTRY_GAP_EXERCISE_WITHHELD = "registry_gap_exercise_withheld"
REGISTRY_RETRIEVAL_LEXICAL_ONLY = "registry_retrieval_lexical_only"
REGISTRY_RETRIEVAL_PARTIAL = "registry_retrieval_partial"
# A1: needs the egress guard kept off the meaning search (identifier-like text),
# ranked by exercise names only. Count and reason codes only, never the need text.
REGISTRY_RETRIEVAL_NEEDS_BY_NAME = "registry_retrieval_needs_by_name"
REGISTRY_NEEDS_NOT_SEARCHED = "registry_needs_not_searched"
# IA-09: a current assessment that named no exercise need (the field is present, empty).
REGISTRY_NEEDS_ABSENT = "registry_needs_absent"
REGISTRY_NEED_DECISION_INVALID = "registry_need_decision_invalid"
REGISTRY_IDENTITY_CONFLICT_WITHHELD = "registry_identity_conflict_withheld"
REGISTRY_NAME_VARIANT_SAFETY_DIFFERS = "registry_name_variant_safety_differs"
# REG-1: a delivered library exercise the registry records only for other conditions.
REGISTRY_EXERCISE_OTHER_CONDITIONS = "registry_exercise_other_conditions"
# FIT-2: library rows the internal re-search found for a need the author left unmet.
REGISTRY_GAP_LIBRARY_ROWS_FOUND = "registry_gap_library_rows_found"
REASON_GAP_ROWS_FOUND = "internal_rows_found_after_authoring"
# FIT-3: a need decided REGISTRY/PARTIAL_INTERNAL_FIT whose chosen row left the plan.
REGISTRY_DECISION_NOT_DELIVERED = "registry_decision_not_delivered"

_EXERCISE_PATH = re.compile(r"phases\.(\d+)\.exercises\.(\d+)")


def retrieval_condition_findings(audit: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The doctor's finding for a registry search that was not a complete meaning search.

    SILENT-1. `searched` and deliberate exact-identity lookup: none.
    `searched_partial`: some eligible rows had no
    current vector (never embedded, or embedded from a document since edited)
    and were reachable by name only; the count is stated. Any other state: the
    search ran by names only. Generate broadly, warn precisely.
    """
    audit = audit or {}
    from app.features.plan_generation.domain.retrieval_coverage import semantic_coverage

    coverage = semantic_coverage(audit)
    if coverage["complete"]:
        return []
    state = str(audit.get("vector_state") or "")
    findings = _row_coverage_findings(audit, state)
    if coverage["needs_by_name_only"] and state in {"searched", "searched_partial"}:
        # Some needs were searched by meaning and these were not: say so
        # precisely. (When no need was searched by meaning, the lexical-only
        # finding above already states it for all of them.)
        findings.append({
            "kind": REGISTRY_RETRIEVAL_NEEDS_BY_NAME,
            "outcome": "PROCEED",
            "detail": (
                f"{coverage['needs_by_name_only']} of {int(audit.get('needs') or 0)} exercise needs were "
                "searched by exercise names only, because their wording looked like a personal identifier "
                f"and was not sent for meaning search ({', '.join(coverage['reasons'])})"
            ),
        })
    return findings


def _row_coverage_findings(audit: Mapping[str, Any], state: str) -> list[dict[str, Any]]:
    """What the library's meaning index covered (rows), as before A1."""
    if state in {"searched", "not_needed_exact_identity"}:
        return []
    if state == "searched_partial":
        eligible = int(audit.get("eligible_rows") or 0)
        current = int(audit.get("rows_with_vectors") or 0)
        return [{
            "kind": REGISTRY_RETRIEVAL_PARTIAL,
            "outcome": "PROCEED",
            "detail": (
                f"{eligible - current} of {eligible} exercise library rows had no current meaning "
                "index and were searched by their four-language names only"
            ),
        }]
    provider = audit.get("embedding_provider_state")
    return [{
        "kind": REGISTRY_RETRIEVAL_LEXICAL_ONLY,
        "outcome": "PROCEED",
        "detail": (
            "the exercise library was searched by its four-language names only; "
            f"semantic search was not available ({state or 'unknown'}"
            + (f", {provider}" if provider else "")
            + ")"
        ),
    }]


def retrieval_identity_findings(audit: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The doctor's findings for RC-031 (app.core.registry_identity).

    * A need named an exercise whose library rows for one specialty disagree
      about safety level: those rows were withheld from this plan.
    * An offered exercise shares its name with another population's library
      row at a different safety level: the plan's exercise names its own row.

    Registry identifiers only; nothing is said when nothing applies.
    """
    identity = (audit or {}).get("registry_identity") or {}
    findings: list[dict[str, Any]] = []
    names = identity.get("canonical_names") or {}

    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    def subjects(ids: Iterable[str]) -> dict[str, dict[str, str]]:
        return {i: {"text": str(names.get(i) or i)[:SUBJECT_MAX_CHARS], "source": "registry"} for i in ids}

    named = sorted({i for row in identity.get("needs_naming_withheld_group") or [] for i in row.get("exercise_ids") or []})
    if named:
        levels = {
            m["exercise_id"]: m.get("safety_level")
            for g in identity.get("withheld_conflict_groups") or [] for m in g.get("members") or []
        }
        findings.append({
            "kind": REGISTRY_IDENTITY_CONFLICT_WITHHELD,
            "outcome": "PROCEED",
            "detail": "library rows withheld (one specialty, one name, different safety levels): "
            + ", ".join(f"{i}={levels.get(i)}" for i in named),
            "paths": named,
            "subjects": subjects(named),
        })
    variants = identity.get("offered_with_other_population_variants") or []
    if variants:
        findings.append({
            "kind": REGISTRY_NAME_VARIANT_SAFETY_DIFFERS,
            "outcome": "PROCEED",
            "detail": "; ".join(
                f"{v['exercise_id']} ({v.get('specialty')}, {v.get('safety_level')}) also named for "
                + ", ".join(f"{o['exercise_id']} ({o.get('specialty')}, {o.get('safety_level')})" for o in v.get("variants") or [])
                for v in variants
            ),
            "paths": [v["exercise_id"] for v in variants],
            "subjects": subjects(v["exercise_id"] for v in variants),
        })
    return findings


# ── Call 1: what to search ─────────────────────────────────────────────────


def _all_retrieval_needs(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Every need Call 1 named with an id and a query, each under its own id.

    SILENT-6: a reused id used to drop the second need ("the first wins"), so a
    need was never searched and nothing said so. A reused id now gets a
    server suffix (`~2`, `~3`), and the need is searched like any other.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    expanded: list[dict[str, Any]] = []
    for parent in (assessment or {}).get("retrieval_needs") or []:
        if not isinstance(parent, Mapping) or not is_exercise_need(parent):
            continue
        components = [c for c in parent.get("task_components") or []
                      if isinstance(c, Mapping) and str(c.get("component_id") or "").strip()
                      and str(c.get("query") or "").strip()]
        if components:
            for component in components:
                expanded.append({
                    **parent, **component,
                    "need_id": f"{parent.get('need_id', '')}:{component['component_id']}",
                    "parent_need_id": str(parent.get("need_id") or ""),
                    "component_id": str(component["component_id"]),
                    "origin_ids": list(dict.fromkeys([*(parent.get("origin_ids") or []),
                                                     *(component.get("origin_ids") or [])])),
                })
        else:
            # Legacy free-text needs remain one need: splitting clinical prose
            # by keywords would invent tasks. Call 2 can declare a partial fit.
            expanded.append(dict(parent))
    for row in expanded:
        if not isinstance(row, Mapping):
            continue
        need_id = str(row.get("need_id") or "").strip()
        query = " ".join(str(row.get("query") or "").split())[:MAX_NEED_QUERY_CHARS]
        if not need_id or not query:
            continue
        unique, copy_no = need_id, 1
        while unique in seen:
            copy_no += 1
            unique = f"{need_id[:36]}~{copy_no}"
        seen.add(unique)
        normalized = {
            "need_id": unique,
            "query": query,
            "origin_ids": [str(v) for v in row.get("origin_ids") or [] if str(v or "").strip()],
        }
        for key in ("parent_need_id", "component_id", "need_level"):
            if key in row:
                normalized[key] = str(row[key])
        if "fact_ids" in row:
            normalized["fact_ids"] = list(dict.fromkeys(
                str(v) for v in row.get("fact_ids") or [] if str(v or "").strip()))
        if "restrictions" in row:
            normalized["restrictions"] = [
                {"kind": str(r.get("kind") or ""), "text": str(r.get("text") or ""),
                 "origin_ids": [str(v) for v in r.get("origin_ids") or []]}
                for r in row.get("restrictions") or [] if isinstance(r, Mapping)
            ]
        out.append(normalized)
    return out


def is_exercise_need(need: Mapping[str, Any]) -> bool:
    """A need the exercise registry (and, without a fit, external exercise evidence) answers.

    NEED-1: Call 1 names needs at two levels and says which part of the plan
    answers each (`served_by`). Only an exercise need is a registry search; a
    need answered by education, diet, monitoring or referral reaches the author
    as a care need (`care_needs`) and is closed against the delivered plan by
    the facts it cites. A recorded need without the field is an exercise need,
    as every need was before the field existed.
    """
    return str(need.get("served_by") or "exercise") == "exercise"


def care_needs(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Call 1's needs answered by the plan's other content, for the author (NEED-1)."""
    out: list[dict[str, Any]] = []
    for need in (assessment or {}).get("retrieval_needs") or []:
        if not isinstance(need, Mapping) or is_exercise_need(need):
            continue
        need_id = str(need.get("need_id") or "").strip()
        if not need_id:
            continue
        out.append({
            "need_id": need_id,
            "query": " ".join(str(need.get("query") or "").split())[:MAX_NEED_QUERY_CHARS],
            "need_level": str(need.get("need_level") or ""),
            "served_by": str(need.get("served_by") or ""),
            "fact_ids": [str(v) for v in need.get("fact_ids") or [] if str(v or "").strip()],
        })
    return out


def retrieval_needs(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Call 1's retrieval needs, normalised; [] for a legacy assessment without them.

    One row per need (a reused id is suffixed, never dropped), a non-empty
    query of at most MAX_NEED_QUERY_CHARS, at most MAX_RETRIEVAL_NEEDS rows;
    the needs beyond the bound are named by `retrieval_needs_not_searched_findings`.
    """
    return _all_retrieval_needs(assessment)[:MAX_RETRIEVAL_NEEDS]


def registry_condition_keys(assessment: Mapping[str, Any] | None) -> list[str]:
    """Call 1's registry condition keys for this patient (REG-1), in its order, de-duplicated.

    Call 1 selects them from the registry's own condition vocabulary
    (`registry_targeting.condition_keywords`); retrieval orders each need's
    offer by the rows' recorded applicability to them. [] when none was given.
    """
    targeting = (assessment or {}).get("registry_targeting") if isinstance(assessment, Mapping) else None
    keys = targeting.get("condition_keywords") if isinstance(targeting, Mapping) else None
    return list(dict.fromkeys(str(k).strip() for k in keys or () if isinstance(k, str) and k.strip()))


def assessment_names_no_retrieval_need(assessment: Mapping[str, Any] | None) -> bool:
    """A CURRENT assessment that named no exercise need (IA-09).

    The strict ASSESS wire always carries `retrieval_needs` (llm_functions: not in the
    server-side `required` list only so recorded assessments stay valid), so a present
    but empty field is the model's answer "no need", while an ABSENT field is a legacy
    checkpoint recorded before the field existed. Only the latter replays the legacy pool.
    """
    return isinstance(assessment, Mapping) and "retrieval_needs" in assessment and not _all_retrieval_needs(assessment)


ASSESSMENT_FIELDS_ABSENT = "assessment_fields_absent"
_STRICT_WIRE_FIELDS = ("retrieval_needs", "registry_targeting", "safety_domain_relevance")


def assessment_fields_absent_findings(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The doctor's finding when a current-contract assessment omitted a field the
    strict wire always carries. Those fields are not in the schema's `required` list
    only so recorded assessments stay valid; an answer under the current contract
    (`contract_version` present) that lacks them is the model's silence, and the
    pipeline then runs with no need, no targeting or no relevance (staging
    2026-10-17, uz-Cyrl job 2b277bdf: 0 needs, 0 candidates, 0 evidence, no finding;
    Fable G2). Said as a finding; the registry/safety findings keep their own rules."""
    if not isinstance(assessment, Mapping) or not assessment.get("contract_version"):
        return []
    absent = [field for field in _STRICT_WIRE_FIELDS if field not in assessment]
    if not absent:
        return []
    # A recorded note the doctor reads (not a hold): the registry and safety-domain
    # findings keep their own holds; the hold for an omitted field comes with the
    # contract version that makes the field required.
    return [{
        "kind": ASSESSMENT_FIELDS_ABSENT,
        "outcome": "PROCEED",
        "decision_class": "record",
        "detail": f"the assessment omitted {absent}; the exercise needs, registry targeting or safety-domain relevance it should have stated were not assessed",
        # The absent contract keys are recorded for the audit, not shown as subjects: a
        # field name is not the doctor's words (Astra C28 F6). The detail sentence names
        # the three parts in the plan language.
        "absent_fields": list(absent),
    }]


def retrieval_needs_absent_findings(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The doctor's finding when the assessment named no exercise need (IA-09)."""
    if not assessment_names_no_retrieval_need(assessment):
        return []
    return [{
        "kind": REGISTRY_NEEDS_ABSENT,
        "outcome": "PROCEED",
        "detail": "The assessment named no exercise need; the exercise library was not searched",
        "paths": ["retrieval_needs"],
        "subjects": {"retrieval_needs": {"text": "retrieval_needs", "source": "registry"}},
    }]


def retrieval_needs_not_searched_findings(assessment: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The doctor's finding naming the needs beyond MAX_RETRIEVAL_NEEDS (SILENT-6)."""
    beyond = _all_retrieval_needs(assessment)[MAX_RETRIEVAL_NEEDS:]
    if not beyond:
        return []
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    return [{
        "kind": REGISTRY_NEEDS_NOT_SEARCHED,
        "outcome": "PROCEED",
        "detail": (
            f"{len(beyond)} exercise need(s) beyond the bound of {MAX_RETRIEVAL_NEEDS} searches "
            "were not searched in the exercise library"
        ),
        "paths": [f"retrieval_needs.{row['need_id']}" for row in beyond],
        "subjects": {
            f"retrieval_needs.{row['need_id']}": {"text": row["query"][:SUBJECT_MAX_CHARS], "source": "registry"}
            for row in beyond
        },
    }]


# ── registry insufficient -> external exercise evidence (EXT) ─────────────

# Why an exercise need ended without an exercise, read from its search receipt.
GAP_REASON_NOT_PLANNED = "external_search_not_planned"
GAP_REASON_CAPPED = "external_search_capped"
GAP_REASON_TIMED_OUT = "external_search_timed_out"
GAP_REASON_SOURCE_UNAVAILABLE = "external_source_unavailable"
GAP_REASON_NO_RESULTS = "external_search_no_results"
GAP_REASON_NOT_SUPPORTED = "external_evidence_did_not_support"
GAP_REASONS = (GAP_REASON_NOT_PLANNED, GAP_REASON_CAPPED, GAP_REASON_TIMED_OUT,
               GAP_REASON_SOURCE_UNAVAILABLE, GAP_REASON_NO_RESULTS, GAP_REASON_NOT_SUPPORTED)


def _linked_questions(planned: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """need_id -> the id of Call 1's conditional question for it.

    The typed link is the question's `need_id`; a recorded answer is linked by
    its id (`gap:<need_id>`, or `need:<need_id>` as staging 8b29f360 wrote it).
    """
    linked: dict[str, str] = {}
    for query in planned or []:
        if not isinstance(query, Mapping):
            continue
        query_id = str(query.get("query_id") or "")
        need_id = str(query.get("need_id") or "").strip()
        if need_id:
            linked.setdefault(need_id, query_id)
        for prefix in ("gap:", "need:"):
            if query_id.startswith(prefix) and query_id[len(prefix):]:
                linked.setdefault(query_id[len(prefix):], query_id)
    return linked


def _condition_source(planned: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The Call 1 question whose condition a derived exercise question searches.

    A required non-safety question first, then any non-safety question, then a
    safety-domain question, each in the order Call 1 wrote them. Staging hip
    092c21f0 wrote only safety-domain questions ("hip fracture hemiarthroplasty");
    reading the non-safety ones alone left chair_transfer unsearched again.
    """
    usable = [q for q in planned or [] if isinstance(q, Mapping) and str(q.get("search_condition") or "").strip()]

    def safety(q: Mapping[str, Any]) -> bool:
        return bool(q.get("safety_question")) or bool(str(q.get("safety_domain") or "").strip())

    def names_its_own_domain(q: Mapping[str, Any]) -> bool:
        # A safety question whose search condition is its own domain label ("Drug
        # Interactions" for domain "interactions") carries no patient condition:
        # staging 2026-10-17, ru job 169c5ebd, searched four exercise needs under
        # it and the author's only exercise evidence was a cystic-fibrosis
        # interaction paper (Fable G3). Decided from the question's own fields.
        domain = str(q.get("safety_domain") or "").strip().casefold().replace("_", " ")
        condition = " ".join(str(q.get("search_condition") or "").split()).casefold()
        return bool(domain) and domain in condition

    ranked = sorted((q for q in usable if not names_its_own_domain(q)), key=lambda q: (safety(q), q.get("status") != "REQUIRED"))
    if not ranked:
        return None
    chosen = dict(ranked[0])
    chosen["condition_origin"] = "safety_question" if safety(ranked[0]) else "question"
    return chosen


def conditional_exercise_questions(
    planned: Sequence[Mapping[str, Any]], by_need: Sequence[Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(questions the server adds, one record per exercise need), before AUTHOR.

    REGISTRY INSUFFICIENT -> EXTERNAL RETRIEVAL (principle step 3; staging hip
    092c21f0: chair_transfer closed NO_INTERNAL_FIT after 0 external
    searches). Whether an offered row fits is the author's judgement, made in
    the one Author call, so the external exercise evidence for every exercise
    need must already be in its hands: Call 1's own conditional question when
    it wrote one, otherwise the question written here from Call 1's OWN words
    - the need's query as the intervention and the condition of Call 1's first
    required non-safety question. No clinical term is composed, no registry
    score is read, and no LLM call is made; the added questions are REQUIRED,
    come after Call 1's in the order written, and share the existing cap and
    evidence window (`cap_evidence_queries`), which discloses whatever does
    not fit.

    REPOSITORY FIRST IN THE DECISION, EVIDENCE FOR EVERY NEED (owner platform
    specification and retrieval contract, 2026-10-13, superseding the R-B1
    reading of rule P8). R-B1 derived a question only for a need the registry
    offered NO candidate for. Retrieval offers its nearest rows for almost every
    need and candidate identity is not clinical suitability, so whenever Author
    judged every offered row unfit the need closed NO_INTERNAL_FIT with no
    external evidence in hand (live dcc2b56 jobs 2363662f, b984cbc4: 1-4
    distinct exercises for complex cases while REGISTRY_GAP_LIBRARY_ROWS_FOUND
    fired). Whether a need is "genuinely missing" from the repository is known
    only inside the one Author call, and there is no fourth call, so the one
    targeted question per need is searched before Author for every exercise
    need; the repository still comes first because that evidence permits an
    authored exercise only for a task no offered registry row serves (the Author
    need_decisions contract: REGISTRY whenever a candidate serves the whole task;
    an exercise without a registry id only for the unmet task and only from
    supplied evidence; `need_binding_violations`). Call 1's own questions stay
    as written.
    Each record states how many registry candidates the need was offered.

    Minimum-evidence Assess may write no literature questions. Each source-bound
    exercise need still needs conditional evidence: candidate suitability is
    judged only by Author, whether rows were offered or not. Search the assessed
    need itself as a whole question. The adapter supports a condition-only topic;
    leave disease index terms, intervention and patient qualifiers empty rather
    than inventing them. Evidence must precede the single Author call.
    """
    linked = _linked_questions(planned)
    source = _condition_source(planned)
    derived: list[dict[str, Any]] = []
    records: dict[str, dict[str, Any]] = {}
    for need in by_need or []:
        need_id = str(need.get("need_id") or "")
        if not need_id:
            continue
        if need_id in linked:
            records[need_id] = {"need_id": need_id, "adequacy": "unknown", "query_id": linked[need_id],
                                "planned": True, "source": "assessment"}
            continue
        query = " ".join(str(need.get("query") or "").split())[:MAX_NEED_QUERY_CHARS]
        origin_ids = [str(v) for v in need.get("origin_ids") or [] if str(v or "").strip()]
        need_only = source is None and bool(origin_ids)
        if not query or (source is None and not need_only):
            records[need_id] = {"need_id": need_id, "adequacy": "unknown", "query_id": None,
                                "planned": False, "source": "not_derived",
                                "reason": "the assessment wrote no searchable condition"}
            continue
        search_condition = " ".join(str((source or {}).get("search_condition") or "").split())
        condition = query if need_only else search_condition
        derived.append({
            "query_id": f"gap:{need_id}",
            "need_id": need_id,
            "condition": condition,
            "search_condition": search_condition,
            "condition_origin": "need" if need_only else str((source or {}).get("condition_origin") or "question"),
            "intervention": "" if need_only else query,
            "search_intervention": "",
            "population": str((source or {}).get("population") or ""),
            "rehabilitation_phase": str((source or {}).get("rehabilitation_phase") or ""),
            "drugs": [],
            "domain": "exercise",
            "status": "REQUIRED",
            "need_state": "CLINICAL_EVIDENCE_GAP",
            "safety_question": False,
            "reason": (
                f"Conditional external exercise evidence for the need '{query}', searched before the "
                "plan is written in case no library exercise fits it."
            ),
            "origin_ids": origin_ids,
            "derived_by": "server",
        })
        records[need_id] = {"need_id": need_id, "adequacy": "unknown", "query_id": f"gap:{need_id}",
                            "planned": False, "source": "server_derived",
                            "registry_candidates": len(need.get("candidates") or ())}
    order = [str(n.get("need_id") or "") for n in by_need or []]
    return derived, [records[n] for n in order if n in records]


def conditional_gap_reasons(
    records: Sequence[Mapping[str, Any]],
    *,
    planned_ids: Iterable[str],
    capped_ids: Iterable[str],
    gaps: Iterable[Mapping[str, Any]],
    pack_query_ids: Iterable[str],
) -> dict[str, str]:
    """need_id -> why its external exercise search gave the author nothing usable, from the receipt."""
    planned, capped, in_pack = set(planned_ids), set(capped_ids), set(pack_query_ids)
    timed_out = {str(g.get("query_id")) for g in gaps or [] if g.get("reason") == "timeout"}
    unavailable = {str(g.get("query_id")) for g in gaps or []
                   if g.get("reason") in ("permission_required", "source_unavailable")}
    out: dict[str, str] = {}
    for record in records or []:
        query_id = str(record.get("query_id") or "")
        if not query_id:
            reason = GAP_REASON_NOT_PLANNED
        elif query_id in capped:
            reason = GAP_REASON_CAPPED
        elif query_id in timed_out:
            reason = GAP_REASON_TIMED_OUT
        elif query_id in unavailable:
            reason = GAP_REASON_SOURCE_UNAVAILABLE
        elif query_id in in_pack:
            reason = GAP_REASON_NOT_SUPPORTED
        elif query_id in planned:
            reason = GAP_REASON_NO_RESULTS
        else:
            reason = GAP_REASON_NOT_PLANNED
        out[str(record.get("need_id"))] = reason
    return out


# ── the plan's exercises ───────────────────────────────────────────────────


def exercises_of(plan: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """(path, exercise) for every exercise object in the plan, in order."""
    if not isinstance(plan, Mapping):
        return
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, Mapping):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if isinstance(exercise, dict):
                yield f"phases.{phase_index}.exercises.{exercise_index}", exercise


def _registry_id(exercise: Mapping[str, Any]) -> str:
    return str(exercise.get("exercise_id") or exercise.get("registry_id") or "").strip()


def _withheld(path: str, withheld: Iterable[str]) -> list[str]:
    return sorted(w for w in withheld if path == w or path.startswith(w + "."))


def undelivered_registry_decisions(
    plan: Any,
    withheld: Iterable[str],
    decisions: Mapping[str, Mapping[str, Any]],
    disclosed: Iterable[str],
) -> list[dict[str, Any]]:
    """Needs decided REGISTRY(X) or PARTIAL_INTERNAL_FIT(X) with no kept exercise X for that need (FIT-3).

    `plan` is the authored body, `withheld` the content paths removed from it (an
    exercise is removed when its path or an ancestor is withheld; a withheld field
    keeps it), `disclosed` the needs already named unmet. Identities only.
    """
    withheld = set(withheld)
    disclosed = set(disclosed)
    kept: set[tuple[str, str]] = set()
    removed: dict[tuple[str, str], list[str]] = {}
    for path, exercise in exercises_of(plan):
        key = (str(exercise.get("need_id") or ""), _registry_id(exercise))
        if _withheld(path, withheld):
            removed.setdefault(key, []).append(path)
        else:
            kept.add(key)
    out = []
    for need_id, decision in decisions.items():
        registry_id = str(decision.get("registry_id") or "")
        if (
            decision.get("decision") not in {DECISION_REGISTRY, DECISION_PARTIAL_INTERNAL_FIT}
            or not registry_id or need_id in disclosed or (need_id, registry_id) in kept
        ):
            continue
        out.append({"need_id": need_id, "registry_id": registry_id, "decision": decision["decision"],
                    "withheld_paths": removed.get((need_id, registry_id), [])})
    return out


def undelivered_registry_decision_findings(
    rows: Sequence[Mapping[str, Any]], by_need: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """One doctor finding naming every need whose chosen library row left the plan (FIT-3)."""
    if not rows:
        return []
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    queries = {str(n.get("need_id") or ""): str(n.get("query") or "") for n in by_need or ()}
    ids = [str(r["need_id"]) for r in rows]
    return [{
        "kind": REGISTRY_DECISION_NOT_DELIVERED,
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"{len(rows)} need(s) decided for a library exercise have no exercise in the plan after "
            "that exercise was withheld: " + ", ".join(f"{r['need_id']}:{r['registry_id']}" for r in rows[:6])
        ),
        "paths": [f"need_decisions.{need_id}" for need_id in ids],
        "registry_ids": [str(r["registry_id"]) for r in rows],
        "subjects": {
            f"need_decisions.{need_id}": {"text": queries[need_id][:SUBJECT_MAX_CHARS], "source": "registry"}
            for need_id in ids if queries.get(need_id)
        },
    }]


def library_rows_found_for_gaps(
    refined: Sequence[Mapping[str, Any]], receipts: Sequence[Mapping[str, Any]] | None
) -> dict[str, list[str]]:
    """need_id -> library rows the re-search found that the author never declined (FIT-2).

    `refined` are refine_registry_gaps offers; a row its receipt names as
    previously rejected was offered to the author and declined, so it is not
    presented again. Identities only, in the re-search's rank order.
    """
    declined = {
        str(r.get("need_id") or ""): {str(i) for i in r.get("previously_rejected_registry_ids") or ()}
        for r in receipts or () if isinstance(r, Mapping)
    }
    out: dict[str, list[str]] = {}
    for offer in refined or ():
        need_id = str(offer.get("need_id") or "")
        for candidate in offer.get("candidates") or ():
            identifier = str(candidate.get("exercise_id") or "")
            if identifier and identifier not in declined.get(need_id, set()):
                rows = out.setdefault(need_id, [])
                if identifier not in rows:
                    rows.append(identifier)
    return {need_id: rows for need_id, rows in out.items() if rows}


def library_rows_found_findings(
    found: Mapping[str, Sequence[str]], subjects: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """The doctor's finding per unmet need whose re-search found library rows (FIT-2).

    Under the three-call contract the author is not asked again, so the rows
    reach the doctor instead: named with the need, and in the plan's offered
    pool (refinement added them) so the doctor can add one. The need is never
    reported as having no library fit.
    """
    return [{
        "kind": REGISTRY_GAP_LIBRARY_ROWS_FOUND,
        "outcome": "DOCTOR_ATTENTION",
        "detail": (
            f"need {need_id}: the library re-search found {', '.join(rows)} after the plan was "
            "authored; none was chosen by the author, the doctor may add one"
        ),
        "paths": [f"need_decisions.{need_id}"],
        "registry_ids": list(rows),
        "subjects": {k: v for k, v in subjects.items() if k == f"need_decisions.{need_id}"},
    } for need_id, rows in found.items()]


def other_condition_exercise_findings(
    plan: Any, by_need: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The doctor's finding for each delivered library exercise offered as an other-condition fallback (REG-1).

    Retrieval offers a row the registry records only for OTHER conditions than
    this patient's (`condition_fit` other_conditions) only when fitting and
    unrecorded rows cannot fill the need. Such a row is never silently a
    patient's exercise: each delivered one is named, per exercise, with the
    need it serves. Identities and recorded applicability only.
    """
    from app.features.plan_generation.domain.finding_subjects import subjects_for

    fallback = {
        (str(need.get("need_id") or ""), str(c.get("exercise_id") or ""))
        for need in by_need or []
        for c in need.get("candidates") or []
        if isinstance(c, Mapping) and c.get("condition_fit") == "other_conditions"
    }
    out = []
    for path, exercise in exercises_of(plan):
        registry_id = _registry_id(exercise)
        if registry_id and (str(exercise.get("need_id") or ""), registry_id) in fallback:
            out.append({
                "kind": REGISTRY_EXERCISE_OTHER_CONDITIONS,
                "outcome": "DOCTOR_ATTENTION",
                "detail": (
                    f"library exercise {registry_id} is recorded for other conditions than this patient's; "
                    f"it was offered for need {exercise.get('need_id')} because fewer fitting rows were found"
                ),
                "paths": [path],
                "registry_id": registry_id,
                "subjects": subjects_for([path], plan=plan),
            })
    return out


def uncited_authored_exercises(
    plan: Any, statements: Iterable[Mapping[str, Any]], pack_pmids: Iterable[str]
) -> list[str]:
    """Exercises outside the registry that cite no retrieved PMID (SPEC-NO-INVENTED-EXERCISES).

    An exercise without a registry id is kept only when it is grounded in the
    evidence the SERVER retrieved: its own `evidence_pmids` (every one already
    membership-checked by body_source_violations) or a GENERAL_EVIDENCE
    statement at its path citing a retrieved PMID. Anything else is an
    exercise from model memory and is withheld; the verifier is not relied on
    to catch it.
    """
    pmids = {str(p) for p in pack_pmids if str(p or "").strip()}
    cited_paths: set[str] = set()
    for statement in statements or []:
        if not isinstance(statement, Mapping):
            continue
        provenance = statement.get("provenance") or {}
        if str(provenance.get("channel") or "") != "GENERAL_EVIDENCE":
            continue
        cited = [str(provenance.get(key) or "") for key in ("pmid", "evidence_id") if provenance.get(key)]
        if not cited or any(value not in pmids for value in cited):
            continue
        if str(statement.get("support_state") or "SUPPORTED") == "UNSUPPORTED":
            continue
        match = _EXERCISE_PATH.match(str(statement.get("claim_path") or ""))
        if match:
            cited_paths.add(match.group(0))
    out: list[str] = []
    for path, exercise in exercises_of(plan):
        if _registry_id(exercise):
            continue
        own = [str(p) for p in exercise.get("evidence_pmids") or [] if str(p or "").strip()]
        if own and all(p in pmids for p in own):
            continue
        if path in cited_paths:
            continue
        out.append(path)
    return out


# ── Call 2: decisions per need ─────────────────────────────────────────────


def need_candidates(by_need: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    return {
        str(need["need_id"]): [str(c["exercise_id"]) for c in need.get("candidates") or []]
        for need in by_need
    }


def _external_query_schema() -> dict[str, Any]:
    """Call 1's evidence-question search fields, reused: the same Latin/English contract."""
    from app.features.plan_generation.application.llm_functions import _EVIDENCE_QUERY_ITEM

    keys = ("condition", "intervention", "search_condition", "search_intervention")
    properties = {key: copy.deepcopy(_EVIDENCE_QUERY_ITEM["properties"][key]) for key in keys}
    properties["intervention"]["minLength"] = 1
    return {"type": "object", "additionalProperties": False, "required": list(keys), "properties": properties}


_EXTERNAL_QUERY_KEYS = ("condition", "intervention", "search_condition", "search_intervention")


def _need_decision_branch(need_id: str, candidate_ids: Sequence[str]) -> dict[str, Any]:
    decisions = [DECISION_REGISTRY, DECISION_PARTIAL_INTERNAL_FIT, DECISION_NO_INTERNAL_FIT] if candidate_ids else [DECISION_NO_INTERNAL_FIT]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["need_id", "decision", "registry_id", "reason", "external_query"],
        "properties": {
            "need_id": {"type": "string", "enum": [need_id]},
            "decision": {"type": "string", "enum": decisions},
            # ONLY THIS NEED'S OFFERED IDS (V2-N1 at the provider boundary).
            "registry_id": {"type": ["string", "null"], "enum": [*candidate_ids, None]},
            "reason": {"type": "string", "minLength": 1},
            "external_query": {"anyOf": [_external_query_schema(), {"type": "null"}]},
        },
    }


def author_schema_for_needs(
    base: Mapping[str, Any], by_need: Sequence[Mapping[str, Any]], *, bound: bool = False
) -> dict[str, Any]:
    """The author's schema with a decision per offered need: ONE shape for every job.

    S8: the strict output schema is the head of the provider's cached prefix (it
    precedes the instructions). A wire that enumerated this job's need ids and each
    need's candidate ids (and sized the array to the need count) made the schema,
    and the routing key hashed from it, unique per job: 0 cached tokens on every
    author call (staging 2026-10-10, staging-probes/S8). The need ids and their
    candidates travel in the input (`registry_candidates_by_need`); the SERVER binds
    them: an unknown need, a duplicate, an id not offered for its need (withheld
    with a finding, V2-N1), a gap without a query and an undecided need are each
    named by `validate_need_decisions`, never silently accepted. `by_need` and
    `bound` no longer shape the schema (kept so stored callers and checkpoints read).
    """
    del by_need, bound
    schema = copy.deepcopy(dict(base))
    branch = _need_decision_branch("", ["any"])
    branch["properties"]["need_id"] = {"type": "string", "minLength": 1}
    branch["properties"]["decision"] = {"type": "string", "enum": [DECISION_REGISTRY, DECISION_PARTIAL_INTERNAL_FIT, DECISION_NO_INTERNAL_FIT]}
    branch["properties"]["registry_id"] = {"type": ["string", "null"]}
    schema["properties"]["need_decisions"] = {
        "type": "array",
        "description": (
            "One decision for every need in registry_candidates_by_need, naming its need_id: "
            "REGISTRY with a registry_id offered for THAT need only when the whole atomic task is "
            "served; PARTIAL_INTERNAL_FIT retains a useful candidate offered for that need and "
            "searches an explicit remaining task; NO_INTERNAL_FIT (registry_id null) searches the "
            "whole unmet need. Both gap decisions require external_query."
        ),
        "items": branch,
    }
    schema["required"] = [*schema.get("required", []), "need_decisions"]
    return schema


def validate_need_decisions(
    raw: Any, by_need: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """(decisions by need_id, gaps to search, problems) from Call 2's answer.

    A decision for an unknown need, a second decision for one need, a REGISTRY
    id not offered for that need, and a NO_INTERNAL_FIT without a searchable
    query are problems: never silently accepted, each named to the caller.
    """
    candidates = need_candidates(by_need)
    decisions: dict[str, dict[str, Any]] = {}
    gaps: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    for row in raw or []:
        if not isinstance(row, Mapping):
            continue
        need_id = str(row.get("need_id") or "")
        decision = str(row.get("decision") or "")
        if need_id not in candidates:
            problems.append({"need_id": need_id, "problem": "unknown_need"})
            continue
        if need_id in decisions:
            problems.append({"need_id": need_id, "problem": "duplicate_decision"})
            continue
        if decision in {DECISION_REGISTRY, DECISION_PARTIAL_INTERNAL_FIT}:
            registry_id = str(row.get("registry_id") or "")
            if registry_id not in candidates[need_id]:
                problems.append({"need_id": need_id, "problem": "registry_id_not_offered_for_need",
                                 "registry_id": registry_id})
                continue
            decisions[need_id] = {"need_id": need_id, "decision": decision, "registry_id": registry_id,
                                  "reason": str(row.get("reason") or "")}
        if decision in {DECISION_PARTIAL_INTERNAL_FIT, DECISION_NO_INTERNAL_FIT}:
            query = row.get("external_query") if isinstance(row.get("external_query"), Mapping) else {}
            if decision == DECISION_NO_INTERNAL_FIT:
                decisions[need_id] = {"need_id": need_id, "decision": decision, "registry_id": None,
                                      "reason": str(row.get("reason") or "")}
            query_keys = _EXTERNAL_QUERY_KEYS if decision == DECISION_PARTIAL_INTERNAL_FIT else ("condition", "search_condition")
            if all(str(query.get(key) or "").strip() for key in query_keys):
                gaps.append({
                    "need_id": need_id,
                    "reason": str(row.get("reason") or ""),
                    "external_query": {key: str(query.get(key) or "") for key in _EXTERNAL_QUERY_KEYS},
                })
            else:
                problems.append({"need_id": need_id, "problem": (
                    "partial_fit_without_query" if decision == DECISION_PARTIAL_INTERNAL_FIT
                    else "no_internal_fit_without_query"
                )})
        elif decision != DECISION_REGISTRY:
            problems.append({"need_id": need_id, "problem": "unknown_decision"})
    for need_id in candidates:
        if need_id not in decisions and not any(p["need_id"] == need_id for p in problems):
            problems.append({"need_id": need_id, "problem": "undecided"})
    return decisions, gaps, problems


def need_binding_violations(
    plan: Any,
    by_need: Sequence[Mapping[str, Any]],
    decisions: Mapping[str, Mapping[str, Any]],
) -> dict[str, str]:
    """Registry exercises that do not name a need they were offered for.

    Each bound registry exercise must name the need_id it serves, that need
    must have offered this exact id, and the need must not have been declared
    NO_INTERNAL_FIT. The server requires it; the verifier then judges whether
    the exercise actually fits that need.
    """
    candidates = need_candidates(by_need)
    out: dict[str, str] = {}
    for path, exercise in exercises_of(plan):
        registry_id = _registry_id(exercise)
        if not registry_id:
            continue
        need_id = str(exercise.get("need_id") or "")
        if (
            need_id not in candidates
            or registry_id not in candidates[need_id]
            or (decisions.get(need_id) or {}).get("decision") == DECISION_NO_INTERNAL_FIT
        ):
            out[path] = REASON_NOT_OFFERED_FOR_NEED
    return out


def need_mismatch_paths(verdicts: Iterable[Mapping[str, Any]]) -> set[str]:
    """Exercise paths whose LAST verdict refuses them for not fitting their need.

    The verifier's reason code NEED_MISMATCH on a refusal of an exercise path.
    The last verdict per path decides, so a repair the recheck supported is not
    withheld for the refusal it answered.
    """
    last: dict[str, Mapping[str, Any]] = {}
    for row in verdicts or []:
        path = str(row.get("claim_path") or "")
        if _EXERCISE_PATH.fullmatch(path):
            last[path] = row
    return {
        path
        for path, row in last.items()
        if str(row.get("verdict") or "") not in ("", "SUPPORTED")
        and NEED_MISMATCH_CODE in {str(code).strip().upper() for code in row.get("reason_codes") or []}
    }
