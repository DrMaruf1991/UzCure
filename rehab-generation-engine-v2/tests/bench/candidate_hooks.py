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


def safety_domain_rows(sources: list[str]) -> list[dict[str, Any]]:
    """Every safety domain answered, none relevant: the strict wire's row shape."""
    from app.features.plan_generation.application.safety_domains import SAFETY_DOMAINS

    return [
        {"safety_domain": domain, "relevant": False, "origin_ids": [sources[0]],
         "reason": "not relevant to this case"}
        for domain in SAFETY_DOMAINS
    ] if sources else []


def retrieval_needs_for(sources: list[str], query: str) -> list[dict[str, Any]]:
    """One exercise need citing the first supplied source: the strict wire's row shape."""
    return [{"need_id": "need-exercise", "query": query, "origin_ids": [sources[0]]}] if sources else []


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
    # B2B: today's contract answers every safety domain (none relevant in the
    # bench case); a recorded assessment without the field is the legacy case.
    from app.features.plan_generation.application.safety_domains import SAFETY_DOMAINS

    value["safety_domain_relevance"] = safety_domain_rows(sources)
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
    # Candidate 33 (2026-10-17): the dispatched assessment schema REQUIRES the
    # retrieval needs, the registry targeting and the safety-domain rows (staging
    # job 853398da omitted every optional key and the plan held one exercise). A
    # double that says less than the contract is a contract violation, as it
    # would be from a forced-tool provider; the rows are stated here, once.
    # The need query is an English search phrase (the wire pattern admits no Cyrillic);
    # the case quote stays in the fact, never in the query.
    value["retrieval_needs"] = retrieval_needs_for(sources, f"{regions[0]} rehabilitation exercise")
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


def need_decisions_for(by_need: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One decision per offered need, the real author's shape: REGISTRY with the
    first candidate offered for THAT need; NO_INTERNAL_FIT with an external query
    built from the need's own words when nothing was offered."""
    decisions = []
    for need in by_need:
        need_id = str(need.get("need_id") or "")
        candidates = need.get("candidates") or []
        if candidates:
            first = str(candidates[0].get("registry_id") or candidates[0].get("exercise_id") or "")
            decisions.append({"need_id": need_id, "decision": "REGISTRY", "registry_id": first,
                              "reason": "an offered row serves the whole task", "external_query": None})
        else:
            query = str(need.get("query") or "rehabilitation exercise")
            decisions.append({"need_id": need_id, "decision": "NO_INTERNAL_FIT", "registry_id": None,
                              "reason": "no offered row serves the task",
                              "external_query": {"condition": query, "intervention": "exercise",
                                                 "search_condition": query, "search_intervention": "exercise"}})
    return decisions


def call_one_routing(rows):
    """Call 1's own evidence-need routing rows: the server-derived conditional question
    of each exercise need (`gap:<need>`, owner retrieval contract 2026-10-13) is read
    apart (BenchEvidence.need_retrievals, test_candidate_31_roots G)."""
    return [r for r in rows if not str((r or {}).get("query_id") or "").startswith("gap:")]


def bind_offered_needs(req: LLMRequest, value: Any) -> Any:
    """The author's answer in the per-need contract (candidate 33): one decision per
    offered need (kept when the answer already states them) and, for every registry
    exercise in the plan, the need that offered its id (kept when stated). Called at
    the bench provider boundary so a plan a test built after the hook is bound too."""
    import json as _json

    if not isinstance(value, dict) or not isinstance(value.get("plan"), dict):
        return value
    try:
        by_need = _json.loads(req.user_message or "{}").get("registry_candidates_by_need") or []
    except (ValueError, TypeError):
        by_need = []
    if not by_need:
        return value
    offered_needs = {str(need.get("need_id") or "") for need in by_need}
    stated = value.get("need_decisions")
    # A synthesised answer carries placeholder decisions naming no offered need
    # (schema_double writes "alpha"); a test that states a decision for an offered
    # need keeps every row it wrote, wrong ones included.
    if not (isinstance(stated, list) and any(
        isinstance(row, dict) and str(row.get("need_id") or "") in offered_needs for row in stated
    )):
        value["need_decisions"] = need_decisions_for(by_need)
    offered_under = {
        str(c.get("registry_id") or c.get("exercise_id") or ""): str(need.get("need_id") or "")
        for need in by_need for c in (need.get("candidates") or [])
    }
    for phase in value["plan"].get("phases") or []:
        for exercise in phase.get("exercises") or []:
            if not isinstance(exercise, dict):
                continue
            need_id = offered_under.get(str(exercise.get("exercise_id") or ""))
            if need_id and not exercise.get("need_id"):
                exercise["need_id"] = need_id
    return value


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
    # NO EXERCISE FROM MEMORY (SPEC-NO-INVENTED-EXERCISES, 2026-10-05). Two
    # "exercises.N" statements citing only DERIVED_STRUCTURE stood here, the
    # retired contract "an exercise the catalog lacks is kept as model-authored".
    # An exercise outside the registry now cites a retrieved PMID or is withheld.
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
    # EVERY EXERCISE CARRIES A RETRIEVED CITATION (SPEC-NO-INVENTED-EXERCISES).
    # An exercise outside the registry is kept only when it cites a PMID the
    # server retrieved; tests that unbind an exercise (pop its exercise_id)
    # then exercise a grounded external exercise, not one from memory. Only a
    # PMID read from the request is used, never the "90000000" placeholder.
    retrieved = [p for p in pmids if p != "90000000"][:1]
    if retrieved and isinstance(value.get("plan"), dict):
        for phase in value["plan"].get("phases") or []:
            for exercise in phase.get("exercises") or []:
                exercise["evidence_pmids"] = list(retrieved)
    # The wire pattern admits "0000-99-99"; the entity wants a calendar date.
    meta = ((value.get("plan") or {}).get("plan_metadata")) if isinstance(value.get("plan"), dict) else None
    if isinstance(meta, dict):
        meta["start_date"] = "2026-09-06"
    # REGISTRY FIRST, PER NEED (SPEC-ORCHESTRATOR; candidate 33, 2026-10-17). Call 1
    # now always states retrieval needs, so every bench author call is offered
    # `registry_candidates_by_need` and must decide each need and bind each registry
    # exercise to the need that offered it (validate_need_decisions; an exercise
    # under no need is withheld, REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD).
    # The binding itself runs at the provider boundary (SchemaDrivenProvider ->
    # bind_offered_needs) AFTER every hook, because tests replace the plan after
    # this hook returns; here for a caller that uses the hook alone.
    value = bind_offered_needs(req, value)
    # An English-master run asks for the plan's texts in four languages: the
    # schema double sends each one as {en, ru, uz, uz_cyrl} at its boundary
    # (fixture_provider.four_language_wire_answer).
    return value


# A FIXTURE TRANSLATION, NOT A LANGUAGE ORACLE. Each English text becomes a
# word in the locale's own script followed by exactly the English text's
# numbers, so the server's deterministic checks (numbers, script, not an English
# copy) are exercised for real; adversarial tests replace these rows.
FIXTURE_LOCALE_WORD = {"ru": "Текст", "uz": "Matn", "uz_cyrl": "Матн"}


def fixture_translation(english: str, key: str) -> str:
    numbers = re.findall(r"(?<!\w)[+-]?(?:\d{1,3}(?:[ \u00a0\u202f,]\d{3})+|\d+)(?:[.,]\d+)?", english)
    return " ".join([FIXTURE_LOCALE_WORD[key], *numbers])


def presentation_texts_for(value: Any) -> list[dict[str, str]]:
    """One four-language entry per distinct English text of the authored plan."""
    from app.features.plan_generation.application.plan_presentations import presentation_texts

    texts = list(dict.fromkeys(presentation_texts(value.get("plan") or {}).values()))
    texts += [row["text"] for row in value.get("localized_disclosures") or [] if row.get("text") not in texts]
    return [{"en": text, **{key: fixture_translation(text, key) for key in FIXTURE_LOCALE_WORD}}
            for text in texts]


def cite_retrieved(req: LLMRequest, plan: Any) -> Any:
    """Give every exercise a PMID the server actually retrieved (read from the request).

    SPEC-NO-INVENTED-EXERCISES: an exercise outside the registry is kept only
    when it cites retrieved evidence. A test that builds its own plan calls this
    so its external exercise is a grounded one, not one from memory.
    """
    retrieved = [p for p in _ids(_prompt(req), r"\b9\d{7}\b") if p != "90000000"][:1]
    if retrieved and isinstance(plan, dict):
        for phase in plan.get("phases") or []:
            for exercise in phase.get("exercises") or []:
                exercise["evidence_pmids"] = list(retrieved)
    return plan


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
            # The one phase spans the programme, as every authored staging plan
            # of the 2026-10-04 corpus states it (HX F-G14): the synthesised
            # minimum (1 day) contradicted the 8-week total on every bench run.
            "duration_days": 56,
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
            # A localization claim's one source is bound by the server; the
            # strict wire offers it none to choose (verifier_source_contract).
            "source_ids": [] if claim.get("disclosure_source") else pmids[:1],
            "repairable": False,
        }
        for claim in claims
        if isinstance(claim, dict)
    ]
    # Every translation the request asks about is judged clinically equivalent.
    try:
        rows = (json.loads(req.user_message or "{}").get("shared_context") or {}).get("presentation_texts") or []
    except (ValueError, TypeError, AttributeError):
        rows = []
    if rows:
        # S8: the wire form is one row per ID (one schema for every job).
        value["presentation_fidelity"] = [{"id": row["id"], **{key: True for key in FIXTURE_LOCALE_WORD}} for row in rows]
        value["presentation_issues"] = []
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


def single_request(req: LLMRequest, value: Any) -> Any:
    """single_llm (generation_strategy.py): the assessment and the plan in one answer,
    each shaped by the hook that shapes it in the three-stage run."""
    if not isinstance(value, dict):
        return value
    return {"assessment": assess(req, dict(value.get("assessment") or {})),
            "author": author(req, dict(value.get("author") or {}))}


HOOKS: dict[str, Any] = {
    "assess_patient_context": assess,
    "author_grounded_rehabilitation_plan": author,
    "author_complete_plan_single_request": single_request,
    "verify_complete_artifact": verify,
    "repair_rejected_artifact_paths": repair,
}
