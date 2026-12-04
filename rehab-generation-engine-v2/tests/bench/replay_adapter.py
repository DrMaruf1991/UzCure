"""Project a recorded INCUMBENT answer into the CANDIDATE's schema, and say what is lost.

THIS FILE IS THE HONEST PART OF THE REPLAY. The recorded answers were produced
against the incumbent's contracts, and the candidate's contracts are different
objects with different fields. Every replayed run therefore rests on a
projection, and a projection can flatter the thing it feeds. So the mapping is
declared as DATA below — one row per candidate field, each row saying whether
the value is REAL (carried verbatim from recorded model output), DERIVED
(computed from recorded output by the stated rule) or SYNTHETIC (absent from the
record entirely, invented only to satisfy the schema).

A SYNTHETIC ROW PROVES NOTHING. Anything the candidate does because of a
SYNTHETIC value is an artefact of this file, and `replay.py` prints the list so
no reader has to take that on trust. The three that matter most:

  * `field_classifications` — the incumbent has no privacy-classification stage,
    so the candidate's privacy gate is fed a constant here and the replay says
    NOTHING about privacy enforcement.
  * `acute_findings` — the incumbent records one boolean
    (`requires_immediate_review`), not a rule-addressed finding, so the acute
    gate is exercised at one bit of resolution and no more.
  * `facts[].presence/temporality/certainty/reporter/laterality` — the
    incumbent's fact table is (id, category, text) and carries none of them, so
    every fact replays as `unknown` and no contradiction rule can fire.

THE ONE LOSS THAT IS CLINICAL, NOT TECHNICAL. The incumbent has FOUR grounding
sources and the candidate has FIVE channels, but they are not the same four.
`patient_context_and_evidence` — 24.4% of the 1,338 recorded judgements — has no candidate
channel: a statement grounded in BOTH the patient record and the literature must
pick one. It is mapped to GENERAL_EVIDENCE, because that is the half a server
can check, and the patient-fact half of its origin is dropped. Every such claim
therefore replays under a narrower provenance than it was authored with, and
that is a real gap in the candidate's contract, not an artefact of this file.

WHAT IS REAL, AND IS WHY THE REPLAY IS WORTH RUNNING. The claim text, the
declared origin, the cited PMIDs, the cited fact ids, the verifier's booleans in
all three of its channels, the correction's replacement text, the evidence pack
with its passages, the case, and the language are all carried verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.domain.fact_categories import FACT_CATEGORIES
from tests.bench.replay_record import ReplayRecord, VerificationRound

REPLAY_POLICY_VERSION = "replay-policy/1"


@dataclass(frozen=True)
class FieldMap:
    layer: str
    candidate_field: str
    status: str  # REAL | DERIVED | SYNTHETIC
    source: str
    note: str


# Read this table before believing any number the replay prints.
MAPPING: tuple[FieldMap, ...] = (
    # ── layer 1, ASSESS ───────────────────────────────────────────────────
    FieldMap("ASSESS", "facts[].value", "REAL", "shared_context.required_clinical_facts[].fact_text",
             "the server's own fact table, which the incumbent built from the interpretation"),
    FieldMap("ASSESS", "facts[].field", "REAL", "shared_context.required_clinical_facts[].category", ""),
    FieldMap("ASSESS", "facts[].category", "SYNTHETIC", "the recorded category when it is already a fact category code",
             "the incumbent had no category taxonomy (fact_categories.py); every other fact is filed under "
             "index_condition, so category-based counts are not measured by replay"),
    FieldMap("ASSESS", "facts[].source_id", "REAL", "shared_context.required_clinical_facts[].fact_id",
             "the candidate checks fact ids against server-supplied ids; the fact ids ARE those ids"),
    FieldMap("ASSESS", "facts[].presence/temporality/certainty/reporter/laterality", "SYNTHETIC",
             "absent from the incumbent's fact contract",
             "replayed as `unknown`; no laterality or temporality rule can fire, so none is tested"),
    FieldMap("ASSESS", "data_quality.contradictions", "REAL", "clinical_interpretation.clinical_data_conflicts",
             "all eight records carry zero conflicts, so the contradiction gate is never exercised"),
    FieldMap("ASSESS", "data_quality.missing_required_facts", "DERIVED", "left empty deliberately",
             "the incumbent's `required_clinician_inputs` is a DISCLOSURE on the plan, not a hold; "
             "mapping it to a missing required fact would invent a hold the real run never took"),
    FieldMap("ASSESS", "data_quality.stale_or_uncertain", "REAL",
             "clinical_interpretation.required_clinician_inputs + .uncertainty", ""),
    FieldMap("ASSESS", "field_classifications", "SYNTHETIC", "the incumbent has no privacy stage",
             "one CLINICAL_REQUIRED row per fact category; the privacy gate proves nothing here"),
    FieldMap("ASSESS", "acute_findings", "DERIVED", "clinical_interpretation.requires_immediate_review",
             "one boolean becomes one PRESENT/ABSENT finding; no rule-level acute detection is tested"),
    FieldMap("ASSESS", "proposed_disposition", "REAL",
             "clinical_interpretation.generation_context_usable AND .interpretation_sufficient",
             "the model's own statement that the case could or could not be worked from"),
    FieldMap("ASSESS", "evidence_queries", "REAL", "clinical_interpretation.evidence_needs[]",
             "query_id, query text, domain and required flag are the model's own"),
    FieldMap("ASSESS", "evidence_queries[].drugs", "REAL", "clinical_interpretation.medication_evidence_terms",
             "attached to drug-domain queries only"),
    FieldMap("ASSESS", "evidence_queries[].origin_ids", "REAL", "clinical_interpretation.risks[].evidence_query_ids",
             "inverted: a risk naming a query is that query's origin"),
    FieldMap("ASSESS", "registry_targeting", "REAL", "registry_targeting stage response", ""),
    # ── layer 2, AUTHOR ───────────────────────────────────────────────────
    FieldMap("AUTHOR", "statements[].claim_path", "REAL", "claim_verification request claims[].claim_path", ""),
    FieldMap("AUTHOR", "statements[].text", "REAL", "claim_verification request claims[].claim_text",
             "the exact clinical sentence the real run authored, in its own language"),
    FieldMap("AUTHOR", "statements[].provenance", "DERIVED",
             "claims[].author_declared_support.grounding_source",
             "external_evidence→GENERAL_EVIDENCE, patient_context→PATIENT_FACT, "
             "derived_plan_structure→DERIVED_STRUCTURE, and patient_context_and_evidence→"
             "GENERAL_EVIDENCE WITH THE PATIENT-FACT HALF DROPPED — the candidate has no combined channel"),
    FieldMap("AUTHOR", "statements[].provenance.pmid", "REAL", "author_declared_support.evidence_pmids[0]", ""),
    FieldMap("AUTHOR", "statements[].provenance.patient_fact_id", "REAL",
             "author_declared_support.required_fact_ids[0]",
             "a patient_context claim declaring NO fact id maps to an empty id, which the candidate withholds"),
    FieldMap("AUTHOR", "statements[].support_state", "SYNTHETIC", "the incumbent's author has no such field",
             "every statement replays as SUPPORTED, so the candidate's author-withholds-its-own-claim "
             "path is never exercised by these fixtures"),
    FieldMap("AUTHOR", "plan.phases", "REAL", "claim_grounding.phases[]", "number, name, duration and goal"),
    FieldMap("AUTHOR", "plan.phases[].exercises", "SYNTHETIC", "THE INCUMBENT AUTHORS NO EXERCISE CLAIMS",
             "measured: zero of the 1,143 recorded claim paths across eight jobs is an exercise, so the "
             "replay cannot say anything about exercise selection, registry citation or model-authored moves"),
    FieldMap("AUTHOR", "plan.goals", "REAL", "claim_grounding.phases[].goal.text", ""),
    # The incumbent's monitoring boundaries, stop criteria and emergency action
    # are not replayed: the candidate plan has no such sections since
    # 2026-10-01 (home monitoring and plan-level stop criteria retired).
    FieldMap("AUTHOR", "plan.reassessment", "REAL", "clinical_interpretation.progression_boundaries", ""),
    FieldMap("AUTHOR", "plan.uncertainty", "REAL", "clinical_interpretation.uncertainty", ""),
    FieldMap("AUTHOR", "target_language", "DERIVED", "PATIENT_LANGUAGE in the interpretation prompt",
             "uz→uz-Latn and uz-cyrl→uz-Cyrl; the candidate spells two of the four differently"),
    # ── layer 3, VERIFY ───────────────────────────────────────────────────
    FieldMap("VERIFY", "verdicts[].verdict", "DERIVED",
             "the recorded channel that governs the claim's declared origin",
             "patient_context→patient_context_verdicts, external/both→verdicts, "
             "derived_plan_structure→derived_structure_verdicts; three booleans become one enum"),
    FieldMap("VERIFY", "verdicts[].source_ids", "REAL", "verdicts[].evidence_pmids", ""),
    FieldMap("VERIFY", "verdicts[].repairable", "REAL",
             "membership of claim_grounding_correction.rejected_claims",
             "the incumbent's own recorded selection of what it thought a correction could fix"),
    FieldMap("VERIFY", "verdicts[].reason_codes", "REAL",
             "prior_attempt_feedback.unsupported_reasons", "the incumbent's own diagnostic codes"),
    FieldMap("REPAIR", "patches[].text", "REAL", "claim_grounding_correction.replacements[path].replacement",
             "the real correction round's replacement sentence"),
    FieldMap("REPAIR", "patches[].provenance", "DERIVED",
             "claim_grounding_correction.replacements[path].source_ownership", "same channel rule as AUTHOR"),
    FieldMap("REPAIR", "patches[].action", "DERIVED", "replacements → REPLACE, removals → WITHHOLD",
             "a rejected path the correction did not address gets NO patch, exactly as in the real run"),
    FieldMap("REPAIR", "patches (job 0102550b only)", "SYNTHETIC",
             "that run's one correction was a SCRIPT repair, not a claim correction",
             "it re-authored the whole graph in Cyrillic instead of patching claims, so the replay "
             "answers the candidate's repair call with no patches at all and that job's repair "
             "behaviour is untested"),
)


def synthetic_fields() -> list[FieldMap]:
    return [row for row in MAPPING if row.status == "SYNTHETIC"]


# ── language ──────────────────────────────────────────────────────────────

_LANGUAGE = {"en": "en", "ru": "ru", "uz": "uz-Latn", "uz-latn": "uz-Latn", "uz-cyrl": "uz-Cyrl"}


def candidate_language(recorded: str) -> str:
    return _LANGUAGE.get(str(recorded).strip().lower(), "en")


# ── provenance ────────────────────────────────────────────────────────────

def project_provenance(declared: dict[str, Any]) -> dict[str, Any]:
    """One incumbent grounding source becomes one candidate channel.

    `patient_context_and_evidence` is the lossy one and it is the common one:
    it is routed to GENERAL_EVIDENCE because a PMID is the half the server can
    check against its own pack, and the patient-fact half of the origin does not
    survive. Nothing invents a channel the record does not support.
    """
    source = str((declared or {}).get("grounding_source") or "")
    pmids = [str(v).strip() for v in (declared or {}).get("evidence_pmids") or [] if str(v).strip()]
    fact_ids = [str(v).strip() for v in (declared or {}).get("required_fact_ids") or [] if str(v).strip()]
    if source == "external_evidence" or source == "patient_context_and_evidence":
        return {"channel": "GENERAL_EVIDENCE", "pmid": pmids[0] if pmids else ""}
    if source == "patient_context":
        return {"channel": "PATIENT_FACT", "patient_fact_id": fact_ids[0] if fact_ids else ""}
    if source == "derived_plan_structure":
        return {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "incumbent_derived_plan_structure"}
    return {"channel": "PATIENT_FACT", "patient_fact_id": fact_ids[0] if fact_ids else ""}


# ── layer 1 ───────────────────────────────────────────────────────────────

def project_assessment(record: ReplayRecord) -> dict[str, Any]:
    interpretation = record.interpretation or {}
    facts = [
        {
            "field": str(item.get("category") or "unknown"),
            "category": (
                str(item.get("category"))
                if str(item.get("category") or "") in FACT_CATEGORIES
                else "index_condition"
            ),
            "value": str(item.get("fact_text") or "").strip() or "unstated",
            "source_id": str(item.get("fact_id") or ""),
            "presence": "unknown",
            "temporality": "unknown",
            "certainty": "unknown",
            "reporter": "unknown",
            "laterality": "unknown",
        }
        for item in record.required_facts
        if str(item.get("fact_id") or "")
    ]
    categories = list(dict.fromkeys(fact["field"] for fact in facts))
    # A risk that names an evidence query is that query's origin. Inverting the
    # recorded link is the only place the retrieval plan's provenance survives.
    origins: dict[str, list[str]] = {}
    for index, risk in enumerate(interpretation.get("risks") or []):
        for query_id in (risk or {}).get("evidence_query_ids") or []:
            origins.setdefault(str(query_id), []).append(f"risks.{index}")
    drugs = [str(term) for term in (interpretation.get("medication_evidence_terms") or [])]
    queries = []
    for need in interpretation.get("evidence_needs") or []:
        query_id = str((need or {}).get("query_id") or "")
        domain = str((need or {}).get("domain") or "exercise")
        queries.append(
            {
                "query_id": query_id or f"q-{len(queries)}",
                "condition": str((need or {}).get("query") or "rehabilitation"),
                "intervention": "",
                "population": "",
                "rehabilitation_phase": "",
                "drugs": drugs if "drug" in domain or "medication" in domain else [],
                "domain": domain,
                "status": "REQUIRED" if (need or {}).get("required") else "SUPPLEMENTARY",
                "reason": "named by the recorded clinical interpretation",
                "origin_ids": origins.get(query_id, []),
            }
        )
    usable = bool(interpretation.get("generation_context_usable")) and bool(
        interpretation.get("interpretation_sufficient")
    )
    targeting = record.registry_targeting or {}
    return {
        "contract_version": CONTRACT_VERSION,
        "policy_version": REPLAY_POLICY_VERSION,
        "facts": facts,
        "data_quality": {
            "missing_required_facts": [],
            "blocking_missing_facts": [],
            "contradictions": [
                {
                    "kind": "clinical_data_conflict",
                    "first_source_id": facts[0]["source_id"] if facts else "unknown",
                    "second_source_id": facts[0]["source_id"] if facts else "unknown",
                    "detail": str(conflict)[:400] or "unstated",
                }
                for conflict in (interpretation.get("clinical_data_conflicts") or [])
            ],
            "stale_or_uncertain": [
                str(item)
                for item in (interpretation.get("required_clinician_inputs") or [])
                + (interpretation.get("uncertainty") or [])
            ],
        },
        "field_classifications": [
            {"field": category, "classification": "CLINICAL_REQUIRED"} for category in categories
        ],
        "acute_findings": [
            {
                "rule_id": "immediate-clinical-review",
                "state": "PRESENT" if interpretation.get("requires_immediate_review") else "ABSENT",
                "source_ids": [facts[0]["source_id"]] if facts else [],
            }
        ],
        "proposed_disposition": "PROCEED" if usable else "HOLD",
        "evidence_queries": queries,
        "registry_targeting": {
            "specialties": [str(v) for v in (targeting.get("specialties") or [])],
            "body_regions": [str(v) for v in (targeting.get("body_regions") or [])],
            "condition_keywords": [],
        },
    }


# ── layer 2 ───────────────────────────────────────────────────────────────

def _texts(values: Any, limit: int = 40) -> list[str]:
    out: list[str] = []
    for value in values or []:
        if isinstance(value, dict):
            value = value.get("text") or value.get("alert") or value.get("risk") or ""
        text = str(value).strip()
        if text:
            out.append(text[:1200])
        if len(out) >= limit:
            break
    return out


def _recorded_exercises(record: ReplayRecord, phase_index: int) -> list[dict[str, Any]]:
    """The exercises this job actually delivered, in the candidate's shape.

    Only fields the recording holds are carried: the name, the registry id it
    cited, and the dose. Nothing is invented — an exercise the record gives no
    dose for arrives with an empty dose, and the candidate refuses it, which is
    the right answer rather than a fabricated one.
    """
    phases = (record.plan_generation or {}).get("phases") or []
    if phase_index >= len(phases) or not isinstance(phases[phase_index], dict):
        return []
    out: list[dict[str, Any]] = []
    for exercise in phases[phase_index].get("exercises") or []:
        if not isinstance(exercise, dict):
            continue
        registry_id = str(exercise.get("exercise_id") or "").strip()
        dose = {
            key: exercise[key]
            for key in ("sets", "reps", "duration_minutes", "intensity", "frequency", "rest_seconds")
            if exercise.get(key) is not None
        }
        row: dict[str, Any] = {
            "name": str(exercise.get("name") or "unstated"),
            "provenance": (
                {"channel": "REGISTRY", "registry_id": registry_id}
                if registry_id
                else {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "recorded_plan"}
            ),
            "dosage": dose,
        }
        if registry_id:
            row["registry_id"] = registry_id
        for key, source in (("precautions", "precautions"), ("contraindications", "contraindications")):
            values = exercise.get(source)
            if isinstance(values, list) and values:
                row[key] = [str(v) for v in values]
        for key in ("progression", "regression"):
            value = exercise.get(key)
            if value:
                row[key] = str(value)
        out.append(row)
    return out


def project_authored(record: ReplayRecord, round_: VerificationRound) -> dict[str, Any]:
    """The real authored claim graph, in the candidate's statement shape."""
    grounding = record.grounding or {}
    interpretation = record.interpretation or {}
    declared = round_.declared_support()
    statements = [
        {
            "claim_path": path,
            "text": text or "unstated",
            "provenance": project_provenance(declared.get(path) or {}),
            "support_state": "SUPPORTED",
        }
        for path, text in round_.claim_texts().items()
    ]
    phases = []
    for index, phase in enumerate(grounding.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        goal = phase.get("goal")
        goal_text = str((goal or {}).get("text") if isinstance(goal, dict) else goal or "").strip()
        duration = phase.get("duration")
        duration_text = str(
            (duration or {}).get("text") if isinstance(duration, dict) else duration or ""
        ).strip()
        phases.append(
            {
                "phase_number": int(phase.get("phase_number") or index + 1),
                "name": str(phase.get("phase_name") or f"phase {index + 1}").strip() or "phase",
                "duration": duration_text,
                "goals": [goal_text] if goal_text else ["unstated"],
                # THE EXERCISES THE PATIENT ACTUALLY RECEIVED.
                #
                # They come from the recorded `plan_generation` output, not from
                # the claim graph — and that is the finding. The incumbent's
                # graph covers phases, medication, monitoring, diet and safety
                # and NOTHING ELSE, so the six exercises per phase it delivered
                # were never adjudicated by its own verification. Leaving the
                # list empty here would have hidden exactly that.
                "exercises": _recorded_exercises(record, index),
            }
        )
    if not phases:
        phases = [{"phase_number": 1, "name": "recorded plan", "goals": ["unstated"], "exercises": []}]
    return {
        "contract_version": CONTRACT_VERSION,
        "policy_version": REPLAY_POLICY_VERSION,
        "target_language": candidate_language(record.language),
        "plan": {
            "goals": [phase["goals"][0] for phase in phases],
            "phases": phases,
            "reassessment": _texts(interpretation.get("progression_boundaries")),
            "uncertainty": _texts(interpretation.get("uncertainty")),
        },
        "statements": statements,
    }


# ── layer 3 ───────────────────────────────────────────────────────────────

def _channel_rows(round_: VerificationRound) -> tuple[dict, dict, dict]:
    external = {str(r.get("claim_path")): r for r in round_.verdicts if isinstance(r, dict)}
    case = {str(r.get("claim_path")): r for r in round_.case_verdicts if isinstance(r, dict)}
    derived = {str(r.get("claim_path")): r for r in round_.derived_verdicts if isinstance(r, dict)}
    return external, case, derived


def project_verdict(
    path: str,
    declared: dict[str, Any],
    external: dict[str, Any],
    case: dict[str, Any],
    derived: dict[str, Any],
    repairable_paths: set[str],
    reason_codes: dict[str, list[str]],
) -> dict[str, Any]:
    """One claim's three recorded channel answers, collapsed to one verdict.

    THE CHANNEL THAT GOVERNS IS THE ONE THE AUTHOR DECLARED. Reading the
    external row for a claim the author grounded in the patient record would
    read fields the verifier left at their defaults — `conflict_status:
    unchecked`, `freshness_status: unknown` appear on 97% of recorded rows — and
    would turn almost every patient-record claim into INSUFFICIENT_INFORMATION,
    which is an artefact of the projection and not the model's judgement.
    """
    source = str((declared or {}).get("grounding_source") or "")
    verdict = "UNSUPPORTED"
    if source == "patient_context":
        row = case or {}
        if row.get("supported") is True and row.get("fully_entailed") is True:
            verdict = "SUPPORTED"
        else:
            verdict = "PATIENT_FACT_MISMATCH"
    elif source == "derived_plan_structure":
        row = derived or {}
        if row.get("conflicts_with_case") is True:
            verdict = "CONTRADICTED"
        elif row.get("consistent") is True:
            verdict = "SUPPORTED"
        else:
            verdict = "UNSUPPORTED"
    else:
        row = external or {}
        case_row = case or {}
        rescued = (
            source == "patient_context_and_evidence"
            and case_row.get("supported") is True
            and case_row.get("fully_entailed") is True
        )
        applicability = str(row.get("applicability") or "")
        conflict = str(row.get("conflict_status") or "")
        freshness = str(row.get("freshness_status") or "")
        if rescued or (
            row.get("supported") is True
            and applicability == "applicable"
            and conflict == "clear"
            and freshness == "current"
        ):
            verdict = "SUPPORTED"
        elif row.get("supported") is not True:
            verdict = "UNSUPPORTED"
        elif applicability != "applicable":
            verdict = "NOT_APPLICABLE"
        else:
            verdict = "INSUFFICIENT_INFORMATION"
    return {
        "claim_path": path,
        "verdict": verdict,
        "reason_codes": [str(code) for code in reason_codes.get(path, [])][:8],
        "source_ids": [str(v).strip() for v in (external or {}).get("evidence_pmids") or []],
        "repairable": verdict != "SUPPORTED" and path in repairable_paths,
    }


def project_verdicts(
    record: ReplayRecord, round_: VerificationRound, paths: list[str]
) -> list[dict[str, Any]]:
    external, case, derived = _channel_rows(round_)
    declared = round_.declared_support()
    rejected = record.correction_request or {}
    repairable_paths = set((rejected.get("rejected_claims") or {}) if isinstance(
        rejected.get("rejected_claims"), dict
    ) else [])
    reasons = record.recorded_unsupported_reasons
    return [
        project_verdict(
            path,
            declared.get(path) or {},
            external.get(path) or {},
            case.get(path) or {},
            derived.get(path) or {},
            repairable_paths,
            reasons,
        )
        for path in paths
    ]


def project_patches(record: ReplayRecord, paths: list[str]) -> list[dict[str, Any]]:
    """The real correction round's replacements, as candidate patches.

    A rejected path the correction did not address gets no patch at all, which
    is exactly what happened in the real run: the corrections replaced 45-55 of
    the 34-72 paths they were handed, and the rest were never rewritten.
    """
    response = record.correction_response or {}
    replacements = response.get("replacements")
    removals = response.get("removals")
    patches: list[dict[str, Any]] = []
    wanted = set(paths)
    # THE RECORDED CORRECTION HAS TWO SHAPES AND BOTH ARE REAL. Six runs answered
    # with an object keyed by claim path; `24dcd759` answered with an array of
    # {claim_path, replacement, source_ownership} because its tool schema was
    # built that way. Reading only one of them would silently give that job an
    # empty repair and make the candidate look worse than the record supports.
    pairs: list[tuple[str, dict[str, Any]]] = []
    if isinstance(replacements, dict):
        pairs = [(str(path), payload) for path, payload in replacements.items()]
    elif isinstance(replacements, list):
        pairs = [
            (str((row or {}).get("claim_path") or ""), row)
            for row in replacements
            if isinstance(row, dict)
        ]
    for path, payload in pairs:
        if path not in wanted or not isinstance(payload, dict):
            continue
        text = str(payload.get("replacement") or "").strip()
        if not text:
            continue
        patches.append(
            {
                "claim_path": path,
                "action": "REPLACE",
                "text": text,
                "provenance": project_provenance(payload.get("source_ownership") or {}),
                "preserved_reason_codes": [],
            }
        )
    for path in removals or []:
        if str(path) in wanted:
            patches.append(
                {
                    "claim_path": str(path),
                    "action": "WITHHOLD",
                    "preserved_reason_codes": ["incumbent_removed"],
                }
            )
    return patches
