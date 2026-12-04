"""A medicine the case documents as current belongs to the patient, not to the author.

MED-1 (staging job 8b29f360, 2026-10-10). The case states "Тапентадол 50 мг внутрь при боли до 2 раз
в день, курс не более 5 дней" (fact-28). The author scheduled it; the verifier SUPPORTED the name,
dose, frequency, duration and every other field from fact-28 and answered INSUFFICIENT_INFORMATION
only on the row's inclusion (whether the five-day course is still running). Verification then
DELETED the row: `refused_content_paths` takes every non-SUPPORTED leaf, the inclusion leaf is the
whole row, and the only rescue (the clinician-draft "doctor proposal") is a policy switch the unsigned
staging bundle leaves off. The doctor received a schedule without the patient's opioid.

THE INVARIANT. A medication_schedule row that the record documents as a CURRENT medicine (a current,
present medication fact that the verifier or the author cites for the row) is never removed by a
verification doubt. Only a hard refusal removes it:
  * CONTRADICTED (or any other integrity verdict) on the row or on its identity,
  * a technical integrity code (a cited source the run never retrieved),
  * an admission refusal, or the identity in the wrong script.
A soft verdict on the row or its identity (INSUFFICIENT_INFORMATION, NOT_APPLICABLE, UNSUPPORTED,
no verdict) delivers the row as recorded, flagged for the doctor. A field of the row is delivered
flagged on INSUFFICIENT_INFORMATION / NOT_APPLICABLE / no verdict; an UNSUPPORTED or CONTRADICTED
field (a value the record does not hold) is still withheld, the row stays.

This holds under every policy: no policy key decides it.

The same module accounts for the patient's medicines end to end (artifact.medication_review): where
the plan addresses each one (MED-2), whether its regulatory label was asked for and read (R1h), and
how every pair of them was assessed for interactions (SAF-C, R1i).

NOTHING CLINICAL IS HERE. Medicines are identified by fact ids, evidence ids and verdict codes. The
only medicine names used are the ones layer 1 read from the patient's record for each fact
(`facts[].medicine_names`); none is invented, and no interaction is known to the server.
"""

from __future__ import annotations

from app.features.plan_generation.domain.finding_subjects import case_fact_subject

import re
from typing import Any, Iterable, Mapping, Sequence

from .llm_functions import ARTIFACT_VERDICTS

ROW = re.compile(r"(medication_schedule\.\d+)(?:\.|$)")
# A verification doubt: the verifier could not establish the claim from what it was given.
SOFT_VERDICTS = frozenset({"INSUFFICIENT_INFORMATION", "NOT_APPLICABLE", "UNSUPPORTED"})
# A doubt that keeps a FIELD of a documented row: the record may hold it, the verifier could not tell.
SOFT_FIELD_VERDICTS = frozenset({"INSUFFICIENT_INFORMATION", "NOT_APPLICABLE"})
# Technical identity failures a model may pair with a soft verdict (`_verify` emits the first).
HARD_REASON_CODES = (frozenset(ARTIFACT_VERDICTS) - SOFT_VERDICTS - {"SUPPORTED"}) | {"SOURCE_ID_NOT_RETRIEVED"}
MEDICATION_AWAITING_DOCTOR = "medication_awaiting_doctor"


def current_medication_fact_ids(assessment: Mapping[str, Any] | None) -> set[str]:
    """Fact ids of the medicines layer 1 read as current and present in the record."""
    out: set[str] = set()
    for fact in (assessment or {}).get("facts") or []:
        if (
            isinstance(fact, Mapping)
            and fact.get("category") == "medication"
            and str(fact.get("presence") or "").lower() == "present"
            and str(fact.get("temporality") or "").lower() == "current"
            and fact.get("fact_id")
        ):
            out.add(str(fact["fact_id"]))
    return out


def current_medication_facts(assessment: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """The current, present medication facts in layer 1's order."""
    ids = current_medication_fact_ids(assessment)
    return [f for f in (assessment or {}).get("facts") or [] if isinstance(f, Mapping) and str(f.get("fact_id") or "") in ids]


def medication_addressing(
    *,
    assessment: Mapping[str, Any] | None,
    verdicts: Sequence[Mapping[str, Any]],
    statements: Sequence[Mapping[str, Any]],
    delivered_paths: Mapping[str, str],
    omitted_sections: Sequence[Any],
) -> list[dict[str, Any]]:
    """Where the delivered plan addresses each current medicine of the record (MED-2).

    One row per current medication fact: the DELIVERED schedule rows bound to it (the verifier's
    verdict or the author's statement cites the fact for that row, read at the delivered address),
    the omissions that name it (`omitted_sections[].fact_ids`), and its state:
    `scheduled`, `declared_omitted` or `not_addressed`.

    MEASURED (staging 100cedf4, 2026-10-10): the check read only the author's statement provenance
    and the author wrote no statement for the nine schedule rows, so nine scheduled medicines the
    verifier had matched were reported "neither scheduled nor declared omitted"; and any one
    omission naming the schedule silenced the check for every medicine (hip 092c21f0).
    """
    facts = current_medication_facts(assessment)
    ids = [str(f.get("fact_id")) for f in facts]
    cited = facts_cited_for_rows(verdicts, statements, ids)
    rows_for: dict[str, list[str]] = {}
    for row, row_facts in cited.items():
        if row in delivered_paths:
            for fact in row_facts:
                rows_for.setdefault(fact, []).append(delivered_paths[row])
    omitted_for: dict[str, list[int]] = {}
    for index, omission in enumerate(omitted_sections or []):
        named = omission.get("fact_ids") if isinstance(omission, Mapping) else getattr(omission, "fact_ids", None)
        for fact in named or []:
            omitted_for.setdefault(str(fact), []).append(index)
    out = []
    for fact in facts:
        fid = str(fact.get("fact_id"))
        schedule = sorted(set(rows_for.get(fid, [])), key=lambda p: [int(x) if x.isdigit() else x for x in p.split(".")])
        omissions = omitted_for.get(fid, [])
        out.append({
            "fact_id": fid,
            "schedule_paths": schedule,
            "omitted_section_indexes": omissions,
            "state": "scheduled" if schedule else "declared_omitted" if omissions else "not_addressed",
        })
    return out


def row_of(path: str) -> str | None:
    match = ROW.match(str(path or ""))
    return match.group(1) if match else None


def facts_cited_for_rows(
    verdicts: Sequence[Mapping[str, Any]],
    statements: Sequence[Mapping[str, Any]],
    fact_ids: Iterable[str],
    *,
    supported_only: bool = False,
) -> dict[str, list[str]]:
    """Row path -> the given fact ids cited for that row or one of its fields.

    A fact is cited by the independent verifier (`source_ids` of a verdict on the row or a field)
    or by the author (a statement's provenance, or the provenance of a server leaf's support).
    """
    wanted = set(fact_ids)
    rows: dict[str, list[str]] = {}

    def add(path: Any, fact: Any) -> None:
        row = row_of(str(path or ""))
        fact = str(fact or "")
        if row and fact in wanted and fact not in rows.setdefault(row, []):
            rows[row].append(fact)

    for verdict in verdicts:
        if supported_only and verdict.get("verdict") != "SUPPORTED":
            continue
        for source in verdict.get("source_ids") or []:
            add(verdict.get("claim_path"), source)
    for statement in statements:
        if not isinstance(statement, Mapping):
            continue
        provenances = [statement.get("provenance") or {}] + [
            (item.get("provenance") or {}) for item in statement.get("support") or [] if isinstance(item, Mapping)
        ]
        for provenance in provenances:
            for key in ("patient_fact_id", "clinician_fact_id"):
                if isinstance(provenance, Mapping) and provenance.get(key):
                    add(statement.get("claim_path"), provenance[key])
    return {row: facts for row, facts in rows.items() if facts}


def hard_refusal_paths(
    verdicts: Sequence[Mapping[str, Any]],
    *,
    admission_withheld: Iterable[tuple[str, str]] = (),
) -> set[str]:
    """Paths a verdict, an integrity code or admission refused outright (never a script check: root 4.3)."""
    hard = {path for path, reason in admission_withheld if reason != "AUTHOR_WITHHELD"}
    for row in verdicts:
        codes = {str(code).strip().upper() for code in row.get("reason_codes") or []}
        if row.get("verdict") not in SOFT_VERDICTS | {"SUPPORTED"} or HARD_REASON_CODES & codes:
            hard.add(str(row.get("claim_path") or ""))
    return hard - {""}


def retained_case_medicines(
    *,
    plan: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
    statements: Sequence[Mapping[str, Any]],
    assessment: Mapping[str, Any] | None,
    content_withheld: Iterable[str],
    hard_paths: Iterable[str],
    plan_leaf: Any,
) -> dict[str, dict[str, Any]]:
    """The withheld paths of documented current medicines that verification may not remove.

    Returns path -> review record (`verified` False, the verdicts, the documenting fact ids).
    """
    documented = facts_cited_for_rows(verdicts, statements, current_medication_fact_ids(assessment))
    if not documented:
        return {}
    hard = set(hard_paths)
    withheld = set(content_withheld)
    by_path: dict[str, list[Mapping[str, Any]]] = {}
    for row in verdicts:
        by_path.setdefault(str(row.get("claim_path") or ""), []).append(row)
    retained: dict[str, dict[str, Any]] = {}
    for row, facts in documented.items():
        identity = row + ".medication"
        if row in hard or identity in hard:
            continue  # contradicted, integrity or identity fault: the removal stands
        for path in sorted(withheld):
            if path != row and not path.startswith(row + "."):
                continue
            if path in hard or plan_leaf(plan, path) in (None, "", [], {}):
                continue
            seen = {str(v.get("verdict") or "") for v in by_path.get(path, [])}
            if path not in (row, identity) and not seen <= SOFT_FIELD_VERDICTS:
                continue  # an UNSUPPORTED field value is not the record's; it stays withheld
            retained[path] = {
                "verified": False,
                "kind": "case_medication",
                "verdict": sorted(seen)[0] if seen else "NO_VERDICT",
                "verdicts": sorted(seen) or ["NO_VERDICT"],
                "reason_codes": sorted({str(c) for v in by_path.get(path, []) for c in v.get("reason_codes") or []}),
                "fact_ids": list(facts),
                "admission_reason": None,
            }
    return retained


# ── R1h: every current medicine reaches the label questions ─────────────────

# The label questions a patient's medicine must reach: what interacts with it, and the precautions
# its label states. Functional categories (safety_domains.SAFETY_DOMAINS), not clinical content.
LABEL_REQUEST_DOMAINS: tuple[str, ...] = ("interactions", "medication_precautions")
MEDICATION_LABEL_NOT_REQUESTED = "medication_label_not_requested"
MEDICATION_PAIRS_NOT_ASSESSED = "medication_pairs_not_assessed"


def medicine_names(fact: Mapping[str, Any]) -> list[str]:
    """The names layer 1 read for one medication fact (`medicine_names`), deduplicated."""
    out: list[str] = []
    for name in fact.get("medicine_names") or []:
        name = " ".join(str(name or "").split())
        if name and name.casefold() not in {n.casefold() for n in out}:
            out.append(name)
    return out


def complete_label_questions(
    planned: Sequence[Mapping[str, Any]],
    safety_searched: Mapping[str, str],
    assessment: Mapping[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Every current medicine of the record is named in the interaction and precaution questions.

    R1h (staging hip 092c21f0, 2026-10-10): Call 1 named 6 of the patient's 13 current medicines in
    its label questions, so 7 labels were never asked for and nothing said so. The server adds each
    current medication fact's own names (`facts[].medicine_names`, read from the patient's record,
    not from memory) to the searched question of each label domain. A fact without a name, or a
    domain with no searched question, cannot reach a label: the doctor is told which facts.

    Returns (planned, requests, findings): the planned questions (new dicts where names were added),
    one request row per current medication fact, and the findings.
    """
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    facts = current_medication_facts(assessment)
    asked = {domain: qid for qid, domain in safety_searched.items() if domain in LABEL_REQUEST_DOMAINS}
    names = [name for fact in facts for name in medicine_names(fact)]
    out: list[dict[str, Any]] = []
    for query in planned:
        query = dict(query)
        if safety_searched.get(str(query.get("query_id") or "")) in LABEL_REQUEST_DOMAINS and names:
            drugs = [str(d) for d in query.get("drugs") or []]
            have = {d.casefold() for d in drugs}
            for name in names:
                if name.casefold() not in have:
                    drugs.append(name)
                    have.add(name.casefold())
            query["drugs"] = drugs
        out.append(query)
    requests = {
        str(fact["fact_id"]): {
            "medicine_names": medicine_names(fact),
            "label_questions": {domain: asked.get(domain) for domain in LABEL_REQUEST_DOMAINS},
        }
        for fact in facts
    }
    unnamed = [str(f["fact_id"]) for f in facts if not medicine_names(f)]
    not_asked = [domain for domain in LABEL_REQUEST_DOMAINS if domain not in asked]
    affected = [str(f["fact_id"]) for f in facts] if not_asked and facts else unnamed
    findings: list[dict[str, Any]] = []
    if affected:
        findings.append({
            "kind": MEDICATION_LABEL_NOT_REQUESTED,
            "outcome": "DOCTOR_ATTENTION",
            "decision_class": "record",
            "detail": (
                f"{len(affected)} current medicine(s) of the record could not be looked up in their "
                "regulatory label" + (f" (no searched question for {not_asked})" if not_asked else "")
                + (f"; no medicine name was read for {unnamed}" if unnamed else "")
            ),
            "paths": affected,
            "domains_not_asked": not_asked,
            "subjects": {
                str(f["fact_id"]): case_fact_subject(f)
                for f in facts if str(f["fact_id"]) in set(affected) and case_fact_subject(f)
            },
        })
    return out, requests, findings


# ── SAF-C / R1i: every pair of current medicines is assessed or disclosed ──

def _interaction_rows(plan: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    rows = (plan or {}).get("drug_interactions") or []
    return [(f"drug_interactions.{index}", row) for index, row in enumerate(rows) if isinstance(row, Mapping)]


def _row_verdicts(path: str, total: int, verdicts: Sequence[Mapping[str, Any]]) -> set[str]:
    # One interaction is its own leaf; a single-item list is verified as the section leaf as well.
    scopes = {path} | ({"drug_interactions"} if total == 1 else set())
    return {str(v.get("verdict") or "") for v in verdicts if str(v.get("claim_path") or "") in scopes}


def medication_pairs(
    *,
    assessment: Mapping[str, Any] | None,
    plan: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
    delivered_paths: Mapping[str, str],
    label_reads: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """One row per unordered pair of the patient's current medicines: how it was assessed.

    * `interaction_reported`: a delivered drug_interactions row binds both facts (patient_fact_ids) and
      cites retrieved evidence (evidence_ids);
    * `reported_without_evidence`: such a row cites no retrieved passage (disclosed, P4/P5);
    * `label_read_none_reported`: the interaction section of either medicine's label reached the
      author and the verifier, and no interaction between the two was reported from it;
    * `not_assessed`: no interaction evidence of either medicine reached the plan.
    Built from identities only (fact ids, evidence ids, verdict codes); nothing is judged here and
    no interaction is known to the server (SAF-C: the product carries no interaction table).
    `label_reads`: fact id -> {"interactions": [evidence ids of its label's interaction section
    that reached the plan]} (label_reads_by_fact).
    """
    ids = [str(f.get("fact_id")) for f in current_medication_facts(assessment)]
    known = set(ids)
    rows = _interaction_rows(plan)
    reported: dict[frozenset[str], list[dict[str, Any]]] = {}
    for path, row in rows:
        facts = list(dict.fromkeys(str(f) for f in row.get("patient_fact_ids") or [] if str(f) in known))
        seen = _row_verdicts(path, len(rows), verdicts)
        entry = {
            "claim_path": delivered_paths.get(path, path),
            "delivered": path in delivered_paths,
            "verified": bool(seen) and seen == {"SUPPORTED"},
            "evidence_ids": [str(e) for e in row.get("evidence_ids") or []],
        }
        for index, first in enumerate(facts):
            for second in facts[index + 1:]:
                reported.setdefault(frozenset({first, second}), []).append(entry)
    out = []
    for index, first in enumerate(ids):
        for second in ids[index + 1:]:
            entries = [e for e in reported.get(frozenset({first, second}), []) if e["delivered"]]
            label_evidence = [
                *((label_reads.get(first) or {}).get("interactions") or []),
                *((label_reads.get(second) or {}).get("interactions") or []),
            ]
            if entries and any(e["evidence_ids"] for e in entries):
                state = "interaction_reported"
            elif entries:
                # P4/P5: an interaction that cites no retrieved passage rests on nothing
                # retrieved for this patient; it is disclosed with the unassessed pairs.
                state = "reported_without_evidence"
            elif label_evidence:
                state = "label_read_none_reported"
            else:
                state = "not_assessed"
            out.append({
                "fact_ids": [first, second],
                "state": state,
                "claim_paths": [e["claim_path"] for e in entries],
                "verified": all(e["verified"] for e in entries) if entries else None,
                "evidence_ids": list(dict.fromkeys(
                    [x for e in entries for x in e["evidence_ids"]] if entries else label_evidence
                )),
            })
    return out


def label_reads_by_fact(
    requests: Mapping[str, Mapping[str, Any]],
    coverage: Sequence[Mapping[str, Any]],
    domain_of_query: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Fact id -> per label domain the evidence ids of its label sections that reached the plan, and
    the lookup outcomes per domain (rows of safety_domains.label_evidence_coverage)."""
    out: dict[str, dict[str, Any]] = {}
    for fact_id, request in requests.items():
        wanted = {n.casefold() for n in request.get("medicine_names") or []}
        reads: dict[str, Any] = {"outcomes": {}}
        for row in coverage:
            domain = domain_of_query.get(str(row.get("query_id") or ""))
            if domain not in LABEL_REQUEST_DOMAINS or str(row.get("generic_name") or "").casefold() not in wanted:
                continue
            outcomes = reads["outcomes"].setdefault(domain, [])
            if row.get("outcome") not in outcomes:
                outcomes.append(row.get("outcome"))
            evidence = reads.setdefault(domain, [])
            for identifier in row.get("included_evidence_ids") or []:
                if identifier not in evidence:
                    evidence.append(identifier)
        out[fact_id] = reads
    return out


def medication_review_record(
    *,
    assessment: Mapping[str, Any] | None,
    requests: Mapping[str, Mapping[str, Any]],
    addressing: Sequence[Mapping[str, Any]],
    label_reads: Mapping[str, Mapping[str, Any]],
    pairs: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The doctor's record of the patient's own medicines in this run (artifact.medication_review)."""
    by_fact = {str(row["fact_id"]): row for row in addressing}
    medicines = []
    for fact in current_medication_facts(assessment):
        fid = str(fact["fact_id"])
        request = requests.get(fid) or {"medicine_names": medicine_names(fact),
                                        "label_questions": {d: None for d in LABEL_REQUEST_DOMAINS}}
        reads = label_reads.get(fid) or {}
        label = {}
        for domain in LABEL_REQUEST_DOMAINS:
            outcomes = list((reads.get("outcomes") or {}).get(domain) or [])
            if not outcomes:
                asked = (request.get("label_questions") or {}).get(domain) and request.get("medicine_names")
                outcomes = ["no_lookup_recorded" if asked else "not_requested"]
            label[domain] = {"outcomes": outcomes, "evidence_ids": list(reads.get(domain) or [])}
        medicines.append({
            **(by_fact.get(fid) or {"fact_id": fid, "schedule_paths": [], "omitted_section_indexes": [],
                                     "state": "not_addressed"}),
            "medicine_names": list(request.get("medicine_names") or []),
            "label_questions": dict(request.get("label_questions") or {}),
            "label": label,
        })
    return {"contract": "medication-review/1", "medicines": medicines, "pairs": list(pairs)}


def pairs_not_assessed_finding(
    assessment: Mapping[str, Any] | None, pairs: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """One disclosure naming each medicine in a pair no retrieved interaction evidence covered."""
    from app.features.plan_generation.domain.finding_subjects import SUBJECT_MAX_CHARS

    open_pairs = [p for p in pairs if p["state"] in {"not_assessed", "reported_without_evidence"}]
    if not open_pairs:
        return []
    facts = {str(f["fact_id"]): f for f in current_medication_facts(assessment)}
    named = list(dict.fromkeys(fid for p in open_pairs for fid in p["fact_ids"]))
    return [{
        "kind": MEDICATION_PAIRS_NOT_ASSESSED,
        "outcome": "DOCTOR_ATTENTION",
        "decision_class": "record",
        "detail": (
            f"{len(open_pairs)} pair(s) of the patient's current medicines were not assessed for "
            "interactions from retrieved evidence: no interaction section of either medicine's label "
            "reached the plan, or the interaction reported for the pair cites no retrieved passage"
        ),
        "paths": named,
        "pairs": [p["fact_ids"] for p in open_pairs],
        "reported_without_evidence": [p["fact_ids"] for p in open_pairs if p["state"] == "reported_without_evidence"],
        "subjects": {fid: case_fact_subject(facts[fid])
                     for fid in named if fid in facts and case_fact_subject(facts[fid])},
    }]


def medication_review_for_run(
    *,
    assessment: Mapping[str, Any] | None,
    plan: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
    delivered_paths: Mapping[str, str],
    addressing: Sequence[Mapping[str, Any]],
    label_requests: Mapping[str, Mapping[str, Any]],
    query_audit: Sequence[Mapping[str, Any]],
    pack: Sequence[Any],
    safety_searched: Mapping[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """artifact.medication_review for one run, and the not-assessed-pairs disclosure."""
    from .safety_domains import label_evidence_coverage

    label_reads = label_reads_by_fact(label_requests, label_evidence_coverage(query_audit, pack), safety_searched)
    pairs = medication_pairs(
        assessment=assessment, plan=plan, verdicts=verdicts, delivered_paths=delivered_paths,
        label_reads=label_reads,
    )
    record = medication_review_record(
        assessment=assessment, requests=label_requests, addressing=addressing, label_reads=label_reads,
        pairs=pairs,
    )
    return record, pairs_not_assessed_finding(assessment, pairs)
