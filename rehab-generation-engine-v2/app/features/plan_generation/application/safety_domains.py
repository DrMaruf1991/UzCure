"""Per-domain safety evidence needs: what Call 1 declares, what the server checks (B2B item 1).

Owner spec (2026-10-04): drug interactions, medication-related rehab
precautions, diet, supplements, contraindications, adverse-event risks, acute
red flags and escalation triggers, stop criteria, monitoring rules,
progression limits and return-to-activity guidance "must come from the
external evidence layer whenever they are relevant to the case history". It
supersedes HX L-23 ("search only REQUIRED clinical-evidence gaps") where the
two conflict (ARCHITECTURE-DECISIONS.md, safety-domain row).

THE IDS BELOW ARE FUNCTIONAL CATEGORIES, NOT CLINICAL CONTENT. They name which
plan sections a question grounds; nothing here says what is relevant, which
drug interacts or what a red flag is. Call 1 decides relevance for THIS case
from its facts (`safety_domain_relevance`: one row per domain, relevant
true/false, the deciding source ids and its reason) and writes one evidence
question per relevant domain (`evidence_queries[].safety_domain`).

THE SERVER CHECKS COVERAGE, never content:

* every domain must be answered (a row per domain); a domain Call 1 left
  unanswered is a Doctor Attention finding, never a silent "not relevant";
* every domain Call 1 marks relevant must have a question; a relevant domain
  without one is a Doctor Attention finding naming it (no question is written
  by the server);
* one question per relevant domain is searched (minimum sufficient evidence):
  a second question for the same domain is not searched and is disclosed;
* a question tagged with a domain Call 1 did not mark relevant is routed as an
  ordinary question (its own status / need state decide), and recorded;
* registry exercises never trigger retrieval: there is no exercise domain here,
  and `retrieval_needs` (the registry search) never reaches the literature.

Every decision lands in `safety_domain_audit` on the artifact.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

# The owner's list, as stable functional ids (the order is the prompt's order).
SAFETY_DOMAINS: tuple[str, ...] = (
    "interactions",
    "medication_precautions",
    "diet",
    "supplements",
    "contraindications",
    "adverse_events",
    "red_flags_escalation",
    "stop_criteria",
    "monitoring",
    "progression_limits",
    "return_to_activity",
)

# THE PUBLICATION FILTER PER DOMAIN (B2B, SPEC-SOURCES): a retrieval-method
# choice, not clinical content. Harm, interaction and medication-precaution
# evidence is published as case reports, observational and pharmacovigilance
# studies and older reports that the default systematic / 10-year filter
# excludes by construction (tests/unit/test_publication_filter_is_per_question_type.py);
# these three domains search every publication type. Every other question keeps
# the default.
ALL_TYPES_DOMAINS: frozenset[str] = frozenset({"adverse_events", "interactions", "medication_precautions"})
# The domains whose question also reads the medicines' regulatory labels when it
# names drugs (drug_label_source; openFDA, public domain).
LABEL_DOMAINS: frozenset[str] = frozenset({"interactions", "medication_precautions", "adverse_events"})
# Which SPL label sections (openFDA field names) each label domain reads.
LABEL_SECTIONS_BY_DOMAIN: dict[str, tuple[str, ...]] = {
    "interactions": ("drug_interactions",),
    "medication_precautions": ("warnings_and_cautions", "warnings", "precautions", "contraindications"),
    "adverse_events": ("adverse_reactions", "warnings_and_cautions", "warnings"),
}


def publication_scope_for(query: Mapping[str, Any], searched: Mapping[str, str]) -> str:
    """The publication filter for one planned question: lifted only for a searched question
    of an all-types domain."""
    domain = searched.get(str(query.get("query_id") or ""))
    return "all_publication_types" if domain in ALL_TYPES_DOMAINS else "systematic_recent"


# Finding kinds (each has a sentence in review_localization._TEXT, 4 languages).
SAFETY_DOMAINS_NOT_ASSESSED = "safety_domains_not_assessed"
SAFETY_DOMAIN_DENIED_WITHOUT_REASON = "safety_domain_denied_without_reason"
SAFETY_DOMAIN_RELEVANCE_NOT_STATED = "safety_domain_relevance_not_stated"
SAFETY_DOMAIN_QUESTION_MISSING = "safety_domain_question_missing"
SAFETY_DOMAIN_QUESTIONS_MERGED = "safety_domain_questions_merged"
SAFETY_DOMAIN_TOPIC_NOT_SPECIFIC = "safety_domain_topic_not_specific"

# The relevance answer Call 1 writes (one row per domain). Optional in the
# server-side schema so recorded assessments stay valid; the strict wire makes
# the model answer it.
SAFETY_DOMAIN_RELEVANCE_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": len(SAFETY_DOMAINS),
    "description": (
        "One row for EVERY safety domain: whether it is relevant to THIS Patient's case "
        "history, the source ids of the facts that decide it, and why. A relevant domain "
        "needs exactly one evidence question carrying the same safety_domain."
    ),
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["safety_domain", "relevant", "origin_ids", "reason"],
        "properties": {
            "safety_domain": {"type": "string", "enum": list(SAFETY_DOMAINS)},
            "relevant": {"type": "boolean"},
            "origin_ids": {"type": "array", "items": {"type": "string"}},
            "reason": {"type": "string", "minLength": 1},
        },
    },
}

# The slot on each evidence question. Optional (absent: not a safety-domain question).
SAFETY_DOMAIN_QUERY_FIELD: dict[str, Any] = {
    "type": "string",
    "enum": list(SAFETY_DOMAINS),
    "description": (
        "The safety domain this question grounds, when it is the one question for a domain "
        "marked relevant in safety_domain_relevance; omit for any other question. Its search "
        "terms name this domain's concern for the Patient (the one its relevance reason states), "
        "never terms another question searches."
    ),
}


def _subject(query: Mapping[str, Any]) -> str:
    return " — ".join(
        str(query.get(key) or "").strip()
        for key in ("intervention", "condition")
        if str(query.get(key) or "").strip()
    )


def relevance_rows(assessment: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """Call 1's relevance rows (first row per domain), or None when it gave none."""
    rows = assessment.get("safety_domain_relevance")
    if not isinstance(rows, list):
        return None
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        domain = row.get("safety_domain")
        if domain in SAFETY_DOMAINS and domain not in out:
            out[domain] = {
                "safety_domain": domain,
                "relevant": row.get("relevant") is True,
                "origin_ids": [str(v) for v in (row.get("origin_ids") or [])],
                "reason": str(row.get("reason") or "").strip(),
            }
    return [out[d] for d in SAFETY_DOMAINS if d in out]


def plan_safety_domains(
    assessment: Mapping[str, Any], queries: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Coverage of Call 1's safety domains over its own evidence questions.

    Returns (searched, findings, audit):
    * searched: query_id -> safety domain, the ONE question per relevant domain
      that is searched whatever its status or need state;
    * findings: Doctor Attention / disclosure findings for the gaps;
    * audit: one row per domain (relevant, deciding ids, reason, the searched
      question or why none).
    Questions without a safety_domain are not touched here.
    """
    rows = relevance_rows(assessment)
    findings: list[dict[str, Any]] = []
    tagged: dict[str, list[Mapping[str, Any]]] = {}
    for query in queries:
        if isinstance(query, Mapping) and query.get("safety_domain") in SAFETY_DOMAINS:
            tagged.setdefault(str(query["safety_domain"]), []).append(query)

    if rows is None:
        findings.append({
            "kind": SAFETY_DOMAINS_NOT_ASSESSED,
            "outcome": "DOCTOR_ATTENTION",
            "detail": (
                "the assessment stated no safety-domain relevance; whether interactions, "
                "precautions, diet, supplements, contraindications, adverse events, red flags, "
                "stop criteria, monitoring, progression limits or return to activity needed "
                "evidence for this case was not assessed"
            ),
            "paths": list(SAFETY_DOMAINS),
        })
        return {}, findings, [
            {"safety_domain": d, "relevant": None, "origin_ids": [], "reason": "", "query_id": None,
             "searched": False, "state": "not_assessed"}
            for d in SAFETY_DOMAINS
        ]

    by_domain = {row["safety_domain"]: row for row in rows}
    unanswered = [d for d in SAFETY_DOMAINS if d not in by_domain]
    if unanswered:
        findings.append({
            "kind": SAFETY_DOMAIN_RELEVANCE_NOT_STATED,
            "outcome": "DOCTOR_ATTENTION",
            "detail": f"the assessment did not state whether {len(unanswered)} safety domain(s) "
                      f"are relevant: {unanswered}",
            "paths": unanswered,
        })

    searched: dict[str, str] = {}
    audit: list[dict[str, Any]] = []
    missing: list[str] = []
    denied_unreasoned: list[str] = []
    merged: dict[str, list[str]] = {}
    for domain in SAFETY_DOMAINS:
        row = by_domain.get(domain)
        questions = tagged.get(domain, [])
        entry = {
            "safety_domain": domain,
            "relevant": None if row is None else row["relevant"],
            "origin_ids": [] if row is None else list(row["origin_ids"]),
            "reason": "" if row is None else row["reason"],
            "query_id": None,
            "searched": False,
        }
        if row is None:
            entry["state"] = "relevance_not_stated"
        elif not row["relevant"]:
            entry["state"] = "not_relevant"
            # A denial with no reason bound to a fact is the model's boilerplate, not an
            # assessment (staging 2026-10-17, en job 6df8fd2b: all eleven domains "not
            # relevant — Not pursued separately" on apixaban + a fall + diabetes; Fable G2).
            if not str(row.get("reason") or "").strip() or not list(row.get("origin_ids") or []):
                entry["state"] = "not_relevant_unreasoned"
                denied_unreasoned.append(domain)
            if questions:
                entry["state"] = "not_relevant_question_routed_as_ordinary"
                entry["ordinary_query_ids"] = [str(q.get("query_id") or "") for q in questions]
        elif not questions:
            entry["state"] = "question_missing"
            missing.append(domain)
        else:
            # One question per relevant domain: a REQUIRED one when there is one.
            chosen = next((q for q in questions if q.get("status") == "REQUIRED"), questions[0])
            query_id = str(chosen.get("query_id") or "")
            entry.update(query_id=query_id, searched=True, state="searched",
                         subject=_subject(chosen))
            searched[query_id] = domain
            rest = [str(q.get("query_id") or "") for q in questions if q is not chosen]
            if rest:
                merged[domain] = rest
                entry["not_searched_query_ids"] = rest
        audit.append(entry)

    if denied_unreasoned:
        findings.append({
            "kind": SAFETY_DOMAIN_DENIED_WITHOUT_REASON,
            "outcome": "DOCTOR_ATTENTION",
            "detail": (
                f"the assessment marked {len(denied_unreasoned)} safety domain(s) not relevant "
                f"without a reason bound to a case fact: {denied_unreasoned}"
            ),
            "paths": list(denied_unreasoned),
        })
    if missing:
        findings.append({
            "kind": SAFETY_DOMAIN_QUESTION_MISSING,
            "outcome": "DOCTOR_ATTENTION",
            "detail": (
                f"{len(missing)} safety domain(s) the assessment marked relevant to this case have "
                f"no evidence question, so no evidence was retrieved for them: {missing}"
            ),
            "paths": missing,
            "subjects": {
                d: {"text": by_domain[d]["reason"][:200], "source": "assessment"}
                for d in missing if by_domain[d]["reason"]
            },
        })
    findings.extend(_topic_not_specific(audit, queries, searched, by_domain))
    if merged:
        findings.append({
            "kind": SAFETY_DOMAIN_QUESTIONS_MERGED,
            "outcome": "PROCEED",
            "detail": (
                "one question per relevant safety domain is searched; "
                f"{sum(len(v) for v in merged.values())} further question(s) for the same domain "
                "were not searched"
            ),
            "paths": [q for v in merged.values() for q in v],
        })
    return searched, findings, audit


def search_topic(query: Mapping[str, Any]) -> tuple[str, str]:
    """The literature topic one question searches first, drugs aside: the assessor's index terms
    when it gave them, else its own condition and intervention (evidence_retriever's first form).
    Case and spacing are folded; nothing else is read."""
    def fold(value: Any) -> str:
        return " ".join(str(value or "").split()).casefold()

    if fold(query.get("search_condition")):
        return fold(query.get("search_condition")), fold(query.get("search_intervention"))
    return fold(query.get("condition")), fold(query.get("intervention"))


def _topic_not_specific(
    audit: list[dict[str, Any]],
    queries: Sequence[Mapping[str, Any]],
    searched: Mapping[str, str],
    by_domain: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """SAF-A: a safety domain whose question searches the same topic as another question.

    Staging 2026-10-10 (4/4 jobs): every relevant domain was searched as "<index condition> AND
    rehabilitation exercise" (hip: red flags, monitoring, contraindications, interactions and
    precautions, one topic); the domain's concern ("exertional SpO2 falls to 87%") lived only in
    `reason`, which no search reads. Such a search retrieves the condition's rehabilitation
    literature, not evidence about the domain, so it is recorded on the domain's audit row
    (`topic_shared_with`) and disclosed by name; whether the plan's content for the domain is
    grounded in evidence is decided by coverage (recommendation_coverage, SAF-B). Identity of the
    searched terms only: no term is judged.
    """
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    topics: dict[tuple[str, str], list[str]] = {}
    for query in queries:
        if not isinstance(query, Mapping):
            continue
        query_id = str(query.get("query_id") or "")
        domain = searched.get(query_id)
        if domain is None and query.get("safety_domain") in SAFETY_DOMAINS:
            continue  # a merged or not-relevant domain question is not searched as that domain
        topics.setdefault(search_topic(query), []).append(domain or f"query:{query_id}")
    shared: dict[str, list[str]] = {}
    for entry in audit:
        if not entry.get("searched"):
            continue
        query = next((q for q in queries if isinstance(q, Mapping)
                      and str(q.get("query_id") or "") == entry["query_id"]), None)
        if query is None:
            continue
        others = [name for name in topics.get(search_topic(query), []) if name != entry["safety_domain"]]
        if others:
            entry["topic_shared_with"] = others
            shared[entry["safety_domain"]] = others
    if not shared:
        return []
    return [{
        "kind": SAFETY_DOMAIN_TOPIC_NOT_SPECIFIC,
        "outcome": "PROCEED",
        "detail": (
            f"{len(shared)} relevant safety domain(s) were searched with the same terms as another "
            f"question, not with their own concern: {sorted(shared)}"
        ),
        "paths": sorted(shared),
        "subjects": {
            domain: {"text": str(by_domain[domain]["reason"])[:SUBJECT_MAX_CHARS], "source": "assessment"}
            for domain in sorted(shared) if domain in by_domain and by_domain[domain]["reason"]
        },
    }]


def safety_domain_query_ids(assessment: Mapping[str, Any]) -> set[str]:
    """The query ids the server searches as safety-domain questions (from the run's audit)."""
    return {
        str(row.get("query_id"))
        for row in assessment.get("_safety_domain_audit") or []
        if isinstance(row, Mapping) and row.get("searched") and row.get("query_id")
    }


# ── Regulatory labels that were not read (SILENT-3) ─────────────────────────

DRUG_LABEL_NOT_READ = "drug_label_not_read"
DRUG_LABEL_NOT_IN_EVIDENCE_PACK = "drug_label_not_in_evidence_pack"
DRUG_LABEL_SECTION_UNAVAILABLE = "drug_label_section_unavailable"
# Audit outcomes of a label lookup that did not read the label. `empty` (no
# label for the name) is an answer, not a gap in reading. A refused
# (`permission_required`) or unreachable (`failed`) source is an external
# evidence GAP the doctor must acknowledge before approval
# (application/evidence_gaps), not this disclosure; the per-question bound
# stays a disclosure.
_LABEL_NOT_READ_OUTCOMES = frozenset({"not_requested_over_bound"})


def label_lookup_findings(audit_rows: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """One finding naming every drug whose regulatory label was not read.

    A failed lookup (transport error, non-200, adapter error) or a drug beyond
    the per-question bound left only an audit row: the doctor could not tell a
    medication safety question was answered from the literature alone. The
    subjects are the question's own drug names; nothing is judged here.
    A successful lookup at the same source reconciles an earlier failed or
    capped lookup. Inclusion in the evidence pack is a separate coverage test.
    """
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    names: list[str] = []
    rows = [row for row in audit_rows or [] if isinstance(row, Mapping)
            and row.get("kind") == "drug_label_lookup"]
    def identity(row: Mapping[str, Any], name: Any) -> tuple[str, str]:
        # Old checkpoints predate explicit source IDs; these rows were emitted
        # only by the openFDA adapter. A different source cannot clear them.
        return (str(row.get("source") or "openfda_drug_label"),
                " ".join(str(name or "").split()).casefold())

    succeeded = {identity(row, row.get("generic_name")) for row in rows
                 if row.get("outcome") == "returned" and row.get("generic_name")}
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if row.get("outcome") not in _LABEL_NOT_READ_OUTCOMES:
            continue
        named = [row.get("generic_name")] if row.get("generic_name") else list(
            ((row.get("query") or {}) if isinstance(row.get("query"), Mapping) else {}).get("drugs") or []
        )
        for name in named:
            key = identity(row, name)
            if key[1] and key not in succeeded and key not in seen:
                seen.add(key)
                names.append(" ".join(str(name).split()))
    if not names:
        return []
    return [{
        "kind": DRUG_LABEL_NOT_READ,
        "outcome": "PROCEED",
        "detail": (
            f"the regulatory label lookup did not return readable evidence for {len(names)} "
            "medicine(s); review the available sources before approval"
        ),
        "paths": [f"drug_label:{index}" for index in range(len(names))],
        "subjects": {
            f"drug_label:{index}": {"text": name[:SUBJECT_MAX_CHARS], "source": "evidence"}
            for index, name in enumerate(names)
        },
    }]


def label_evidence_coverage(
    audit_rows: Sequence[Mapping[str, Any]] | None, evidence_pack: Sequence[Any]
) -> list[dict[str, Any]]:
    """Per-question label coverage after selection, without certifying applicability.

    A fetch receipt is not a passage in the model's bounded evidence pack.
    Old checkpoints without question receipts remain unknown, never fabricated.
    """
    included = {str(item.get("pmid") or item.get("evidence_id") or "")
                if isinstance(item, Mapping) else str(getattr(item, "pmid", ""))
                for item in evidence_pack}
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in audit_rows or []:
        if not isinstance(row, Mapping) or row.get("kind") != "drug_label_question_coverage":
            continue
        key = (str(row.get("query_id") or ""), str(row.get("source") or ""),
               " ".join(str(row.get("generic_name") or "").split()).casefold())
        if not key[2]:
            continue
        stored = grouped.setdefault(key, {
            "query_id": key[0], "source": key[1], "generic_name": str(row["generic_name"]),
            "requested_sections": [], "lookup_outcomes": [], "retrieved_evidence_ids": [],
            "evidence_ids": [],
        })
        for field, values in (
            ("requested_sections", row.get("requested_sections") or []),
            ("lookup_outcomes", [row.get("lookup_outcome")]),
            ("retrieved_evidence_ids", row.get("retrieved_evidence_ids") or []),
            ("evidence_ids", row.get("evidence_ids") or []),
        ):
            stored[field] = list(dict.fromkeys([*stored[field], *(str(v) for v in values if v)]))
    out = []
    ordinals: dict[str, int] = {}
    for key in sorted(grouped):
        row = grouped[key]
        candidates = row["evidence_ids"]
        selected = [i for i in candidates if i in included]
        excluded = [i for i in candidates if i not in included]
        if selected:
            state = "included"
        elif candidates:
            state = "not_in_evidence_pack"
        elif "returned" in row["lookup_outcomes"]:
            state = "no_relevant_sections"
        elif "not_requested_over_bound" in row["lookup_outcomes"]:
            state = "not_requested_over_bound"
        elif "permission_required" in row["lookup_outcomes"]:
            state = "permission_required"
        elif "failed" in row["lookup_outcomes"]:
            state = "failed"
        elif "empty" in row["lookup_outcomes"]:
            state = "not_found"
        else:
            state = "unknown"
        ordinal = ordinals.get(key[0], 0)
        ordinals[key[0]] = ordinal + 1
        out.append({**row, "outcome": state, "included_evidence_ids": selected,
                    "excluded_evidence_ids": excluded,
                    "path": f"drug_label_coverage:{key[0]}:{ordinal}"})
    return out


def label_coverage_findings(coverage: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Name missing source coverage accurately; do not claim the label was unread."""
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    out = []
    for state, kind, detail in (
        ("not_in_evidence_pack", DRUG_LABEL_NOT_IN_EVIDENCE_PACK,
         "Regulatory label sections were retrieved for these medicines, but no section "
         "matching this question was included in the plan's evidence pack. Review the "
         "relevant label evidence before approval."),
        ("no_relevant_sections", DRUG_LABEL_SECTION_UNAVAILABLE,
         "Regulatory labels were retrieved for these medicines, but the returned records "
         "contain none of the sections requested for this question. Review the relevant "
         "label sections or another appropriate source before approval."),
    ):
        rows = [r for r in coverage if r.get("outcome") == state]
        if rows:
            out.append({"kind": kind, "outcome": "DOCTOR_ATTENTION", "detail": detail,
                        "paths": [r["path"] for r in rows],
                        "subjects": {r["path"]: {"text": str(r["generic_name"])[:SUBJECT_MAX_CHARS],
                                                  "source": "evidence"} for r in rows}})
    return out
