"""What the candidate pipeline requires of a model answer, beyond its schema.

The list is short on purpose, and the shortness is the finding: where the
incumbent needed six hooks — five structural gates in one contract, id
membership in two places, a verdict per claim, and a date format stated only in
prose — the candidate needs three, and every one of them is id membership that
the server owns and re-checks.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.application.ports import LLMRequest


def _prompt(req: LLMRequest) -> str:
    return (req.user_message or "") + " ".join(
        str(block.get("text", "")) for block in (req.system or [])
    )


def _ids(text: str, pattern: str) -> list[str]:
    return list(dict.fromkeys(re.findall(pattern, text or "")))


def _supplied_ids(req: LLMRequest) -> list[str]:
    """The source ids the SERVER supplied, whatever they are called.

    A regex for the bench's own `src-N` naming meant a caller using the
    production ids — `case_history`, `document:12` — had every fact cite
    something nobody supplied, and the membership gate correctly held the run.
    Reading them from the payload makes the fixture faithful to any id scheme,
    which is what a real assessor does: it cites what it was given.
    """
    try:
        payload = json.loads(req.user_message or "{}")
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    supplied = list(payload.get("source_ids") or [])
    # The author and verifier are not handed `source_ids`; they are handed the
    # facts, and each fact cites the id it came from. Citing those is what the
    # membership gate admits (2026-09-05: a fabricated `src-1` here was, quite
    # correctly, withheld once patient-fact ids were checked for membership).
    for key in ("accepted_facts", "facts", "already_accepted_facts"):
        for fact in payload.get(key) or []:
            if isinstance(fact, dict) and fact.get("source_id"):
                supplied.append(fact["source_id"])
    ids = list(dict.fromkeys(str(value) for value in supplied if str(value).strip()))
    return ids or _ids(_prompt(req), r"\bsrc-\d+") or ["src-1"]


def assess(req: LLMRequest, value: Any) -> Any:
    """Facts cite supplied source ids; the retrieval plan is stated here."""
    if not isinstance(value, dict):
        return value
    text = _prompt(req)
    sources = _supplied_ids(req)
    payload = json.loads(req.user_message or "{}")
    case = str(payload.get("case") or "")
    # Quote a real observation, not the whole narrative (which would copy the
    # entire case into both downstream stages and defeat the shared context).
    sentence = re.match(r".*?[.!?](?:\s|$)", case, flags=re.DOTALL)
    quote = sentence.group(0).strip() if sentence else case.strip()
    regions = [term for term in ("knee", "hip") if term in text] or ["knee"]
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["facts"] = [
        {
            "category": "index_condition",
            "field": "diagnosis",
            "value": quote,
            "source_id": sources[0],
            "source_quote": quote,
            "presence": "present",
            "temporality": "current",
            "certainty": "confirmed",
            "reporter": "unknown",
            "laterality": "unknown",
        }
    ] if case.strip() else []
    value["data_quality"] = {"missing_required_facts": [], "blocking_missing_facts": [], "contradictions": []}
    value["field_classifications"] = [
        {"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}
    ]
    value["acute_findings"] = [
        {"rule_id": "acute-chest-pain", "state": "ABSENT", "source_ids": [sources[0]]}
    ]
    value["proposed_disposition"] = "PROCEED"
    value["disposition_reason"] = "facts suffice for safe planning; nothing acute is present"
    value["evidence_queries"] = [
        {
            "query_id": "q-exercise",
            "condition": "knee arthroplasty rehabilitation",
            "intervention": "supervised progressive exercise",
            "population": "adults after joint replacement",
            "rehabilitation_phase": "early",
            "drugs": [],
            "domain": "exercise",
            "status": "REQUIRED",
            "reason": "the plan rests on exercise evidence",
            "origin_ids": [sources[0]],
            "search_condition": "knee arthroplasty",
            "search_intervention": "exercise",
        },
        {
            "query_id": "q-drug",
            "condition": "anticoagulant exercise safety",
            "intervention": "exercise",
            "population": "adults on anticoagulation",
            "rehabilitation_phase": "early",
            "drugs": ["enoxaparin"],
            "domain": "drug_interaction",
            "status": "SUPPLEMENTARY",
            "reason": "the case names an anticoagulant",
            "origin_ids": [sources[0]],
            "search_condition": "anticoagulants",
            "search_intervention": "exercise",
        },
    ]
    value["registry_targeting"] = {
        "specialties": ["generic"],
        "body_regions": regions,
        "condition_keywords": ["rehabilitation"],
    }
    # `requires_query_decomposition` used to be set here. It is not in the
    # assessment schema, and once the whole schema is validated (2026-09-05) a
    # field the contract never declared is a refusal, as it would be from a
    # forced-tool provider.
    value.pop("requires_query_decomposition", None)
    return value


# How many consequential statements the authored plan carries. The incumbent
# measured 150 claim leaves for a real case; the bench uses a comparable number
# so the verification batching being measured is the real shape rather than a
# one-batch special case. Overridden per run by the caller when a shape is
# being varied deliberately.
AUTHORED_STATEMENT_COUNT = 150


def author(req: LLMRequest, value: Any) -> Any:
    """A plan whose statements cite the pack, plus some the catalog never held."""
    if not isinstance(value, dict):
        return value
    text = _prompt(req)
    pmids = _ids(text, r"\b9\d{7}\b") or ["90000000"]
    registry_ids = _ids(text, r"BENCH-EX-\d{4}")
    facts = _supplied_ids(req)
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    # Answer in the language the request named. The schema enum starts at "en",
    # so a synthesised answer always claimed English and the pipeline used to
    # relabel the artifact to match it.
    import json as _json

    try:
        asked = _json.loads(req.user_message or "{}").get("target_language")
    except (ValueError, TypeError):
        asked = None
    value["target_language"] = str(asked or "en")
    # This deterministic fixture echoes source prose, not a language-quality
    # oracle. Localization/semantic adversaries replace these rows explicitly.
    value["localized_disclosures"] = [
        {"disclosure_id": row["disclosure_id"], "text": row["source_text"]}
        for row in _json.loads(req.user_message or "{}").get("required_disclosures", [])
    ]

    statements: list[dict[str, Any]] = []
    for index in range(AUTHORED_STATEMENT_COUNT):
        if index % 3 == 0:
            provenance = {"channel": "GENERAL_EVIDENCE", "pmid": pmids[index % len(pmids)]}
        elif index % 3 == 1 and registry_ids:
            provenance = {
                "channel": "REGISTRY",
                "registry_id": registry_ids[index % len(registry_ids)],
            }
        else:
            provenance = {"channel": "PATIENT_FACT", "patient_fact_id": facts[0]}
        # Distinct text per claim, with a duplicate share close to the 21.7%
        # measured across seven real generations, so deduplication is exercised
        # at a realistic rate rather than collapsing an unrealistic corpus.
        text = (
            f"a clinically consequential sentence about item {index - index % 5}"
            if index % 5 == 0
            else f"a clinically consequential sentence about item {index}"
        )
        statements.append(
            {
                "claim_path": f"statements.{index}",
                "text": text,
                "provenance": provenance,
                "support_state": "SUPPORTED",
            }
        )
    # Two exercises the catalog does not hold. A miss is a NORMAL path: the
    # author proposes them, they are kept and marked model-authored, and the
    # bench counts them so a regression to "registry or nothing" is visible.
    for offset in range(2):
        statements.append(
            {
                "claim_path": f"exercises.{offset}",
                "text": "a movement the catalog does not contain",
                "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "d-1"},
                "support_state": "SUPPORTED",
            }
        )
    # EVERY EXERCISE IN THE PLAN CARRIES A STATEMENT AT ITS OWN PATH.
    #
    # Layer 3 adjudicates statements and the patient reads the plan, so an
    # exercise no statement names is an exercise nobody verified. The fixture
    # used to author the two independently, which meant the bench could not
    # have caught that gap — the pipeline now refuses it, and the fixture has to
    # be the shape a real author would produce.
    statements.extend(statements_for_plan_exercises(facts[0]))
    value["statements"] = statements
    # The plan in the shape production renders. Layer 2 authors the delivered
    # schema directly, so nothing translates between the author and the screen.
    offered = registry_ids[0] if registry_ids else None
    value["plan"] = delivered_plan([offered], language=str(asked or "en"))
    # Two exercises the catalog does not hold. A miss is a NORMAL path: the
    # author proposes them, they are kept and marked model-authored, and the
    # bench counts them so a regression to "registry or nothing" is visible.
    for offset in range(2):
        statements.append(
            {
                "claim_path": f"exercises.{offset}",
                "text": "a movement the catalog does not contain",
                "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "d-1"},
                "support_state": "SUPPORTED",
            }
        )
    # EVERY EXERCISE IN THE PLAN CARRIES A STATEMENT AT ITS OWN PATH.
    #
    # Layer 3 adjudicates statements and the patient reads the plan, so an
    # exercise no statement names is an exercise nobody verified. The fixture
    # used to author the two independently, which meant the bench could not
    # have caught that gap — the pipeline now refuses it, and the fixture has to
    # be the shape a real author would produce.
    statements.extend(statements_for_plan_exercises(facts[0]))
    value["statements"] = statements
    # A complete plan body: the server re-checks the sections the contract
    # requires, so a stub with only a phase number is refused — which is the
    # point of checking. The exercise cites a registry row when one was offered
    # and is authored without one when the catalog held nothing, because both
    # are normal outcomes.
    # The plan in the shape production renders, so nothing translates between
    # the author and the doctor's screen.
    value["plan"] = delivered_plan(
        [registry_ids[0] if registry_ids else None], language=str(asked or "en")
    )
    # The wire pattern admits "0000-99-99"; the entity wants a calendar date.
    meta = ((value.get("plan") or {}).get("plan_metadata")) if isinstance(value.get("plan"), dict) else None
    if isinstance(meta, dict):
        meta["start_date"] = "2026-09-06"
    return value


def delivered_plan(exercise_ids, language="en"):
    """A complete plan in the shape production renders, for the given exercises.

    Built by synthesising the REAL delivered schema and then filling in what the
    test cares about, so a change to that schema cannot leave this fixture
    quietly invalid — which is exactly what a hand-written copy does.

    `None` in the list is an exercise the catalog does not hold, which is a
    normal outcome: the author proposes it and it is kept, marked model-authored.
    Free text is written in the plan language's own script, because the pipeline
    checks each leaf's script (A-CLIN-4).
    """
    from tests.bench.schema_double import synthesise
    from app.features.plan_generation.application.llm_functions import (
        delivered_plan_schema,
    )
    from app.features.plan_generation.infrastructure.fixture_provider import (
        FIXTURE_PROSE,
        script_for_language,
    )

    prose = FIXTURE_PROSE.get(str(language).lower(), FIXTURE_PROSE["en"])
    plan = synthesise(delivered_plan_schema(), word=script_for_language(language))
    plan["verdict"] = "proceed"
    plan["decision"] = "proceed"
    plan["plan_metadata"].update(
        {
            "patient_name": "Anonim",
            "patient_id": "0",
            # A real calendar date: the wire pattern cannot say "February has 28
            # days", the entity can, and a synthesised minimum could be either.
            "start_date": "2026-09-06",
            "diagnosis_short": prose["diagnosis"],
            "total_duration_weeks": 8,
            "total_duration_days": 56,
        }
    )
    exercises = []
    for index, exercise_id in enumerate(exercise_ids):
        exercise = dict(plan["phases"][0]["exercises"][0])
        exercise.update({"name": f"{prose['movement']} {index}", "sets": 3, "reps": 10})
        exercise.pop("exercise_id", None)
        if exercise_id:
            exercise["exercise_id"] = exercise_id
        exercises.append(exercise)
    plan["phases"][0].update(
        {
            "phase_number": 1,
            "phase_name": prose["phase"],
            "goal": prose["goal"],
            "exercises": exercises,
        }
    )
    plan["reassessment"] = [prose["review"]]
    plan["uncertainty"] = [prose["unknown"]]
    return plan


def statements_for_plan_exercises(fact_id: str, phases: int = 1, per_phase: int = 1):
    """One statement per exercise path, so verification covers the plan body."""
    return [
        {
            "claim_path": f"phases.{phase}.exercises.{index}",
            "text": f"this movement suits this patient ({phase}.{index})",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": fact_id},
            "support_state": "SUPPORTED",
        }
        for phase in range(phases)
        for index in range(per_phase)
    ]


def verify(req: LLMRequest, value: Any) -> Any:
    """One verdict per claim in the batch, citing only ids from the pack."""
    if not isinstance(value, dict):
        return value
    try:
        claims = json.loads(req.user_message or "{}").get("claims") or []
    except (ValueError, TypeError):
        claims = []
    pmids = _ids(_prompt(req), r"\b9\d{7}\b")
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["verdicts"] = [
        {
            "claim_path": str(claim.get("claim_path") or ""),
            "verdict": "SUPPORTED",
            "reason_codes": [],
            "source_ids": [claim["disclosure_source"]["disclosure_id"]]
            if claim.get("disclosure_source") else pmids[:1],
            "repairable": False,
        }
        for claim in claims
        if isinstance(claim, dict)
    ]
    from app.features.plan_generation.infrastructure.fixture_provider import apply_fixture_coverage
    return apply_fixture_coverage(req, value)


def repair(req: LLMRequest, value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    try:
        rejected = json.loads(req.user_message or "{}").get("claims") or []
    except (ValueError, TypeError):
        rejected = []
    value["contract_version"] = CONTRACT_VERSION
    value["policy_version"] = "bench-policy/1"
    value["patches"] = [
        {
            "claim_path": str(claim.get("claim_path") or ""),
            "action": "WITHHOLD",
            "preserved_reason_codes": ["UNSUPPORTED"],
        }
        for claim in rejected
        if isinstance(claim, dict)
    ]
    return value


HOOKS: dict[str, Any] = {
    "assess_patient_context": assess,
    "author_grounded_rehabilitation_plan": author,
    "verify_complete_artifact": verify,
    "repair_rejected_artifact_paths": repair,
}
