"""Answer every generation stage locally, from recorded calls or from the schema.

WHY THIS EXISTS. Until now the product could not be run at all without a paid
vendor account: every generation reaches a real provider (and `Settings`
then refused to start without `ANTHROPIC_API_KEY`, a requirement LM-23
removed: the engine routes OpenAI only). That made the ordinary work of a
local environment — click through Rehab Input, watch progression, read the
generated plan, do it again in four languages, on a laptop and on a
Chromebook — cost money per attempt, so in practice it was done against a
long-lived container nobody could rebuild.

`FixtureLLMProvider` closes that gap. It answers a call two ways, in order:

1. from a RECORDED call, when a fixture directory holds the same
   `(stage, prompt_sha)` the pipeline is asking for. That is a real reply a
   real model gave, so a plan replayed this way carries real clinical text;
2. otherwise by SYNTHESISING the smallest value satisfying the stage's own
   `tool_schema`, so a case nobody recorded still runs to completion.

The second kind of answer is structurally valid and clinically meaningless. It
exists to exercise screens and state machines, never to judge a plan. Anything
it produces is stamped `provider="local-fixture"` and costs 0.0, so a plan
built this way is identifiable in the job row, in the ledger and on the screen
rather than passing for a generated one.

IT CANNOT RUN OUTSIDE DEVELOPMENT. `Settings.validate_fixture_mode` refuses to
construct a configuration with `LLM_FIXTURE_MODE=true` unless `ENVIRONMENT` is
development or test, so a production process cannot reach this file even if
the flag is set in its environment. The staging container runs
ENVIRONMENT=development (read 2026-10-09, myrehab-staging-api-1, with
LLM_FIXTURE_MODE=false), so there the flag alone is what keeps it off.
"""

from __future__ import annotations

import contextvars

import hashlib
import json
import logging
import os
import re
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Any, Callable

from app.features.plan_generation.application.ports import EvidenceArticle, LLMRequest, LLMResponse
from app.features.plan_generation.infrastructure.replay_provider import (
    ReplayMiss,
    ScriptedLLMProvider,
)
from app.features.plan_generation.infrastructure.schema_synthesis import (
    SchemaSynthesisError,
    resolve_ref,
    synthesise,
)

logger = logging.getLogger(__name__)

PROVIDER_NAME = "local-fixture"

# The script a synthesised string is built from, per delivered language. The
# language gate checks a plan against the script its language is written in, so
# a Latin placeholder in a Russian plan is refused and what a local run would
# then exercise is the refusal, not the screen.
#
# The Uzbek-Latin placeholder carries `oʻ` (the tutuq belgisi) from the days
# of the word-list gate `looks_compliant`, which read a signal-free Latin plan
# as English (job 44d1764f, 2026-09-04). That gate and its word lists are
# deleted (SPEC-X4); the placeholder is still Latin and still obviously one.
#
# THE CYRILLIC ENTRIES ARE PHRASES, AND THE LENGTH IS MEASURED. The same gate
# asks a Cyrillic plan for a SHARE: at least 20% of its letters in Cyrillic,
# counted over the serialised plan, keys and identifiers included. Free text in
# a real plan is sentences; one word per field is not, and the arithmetic says
# so — run over the plan job 7a23ae4c actually produced, with every string value
# replaced by N copies of "альфа":
#
#     1 word  -> 470 Cyrillic / 2592 Latin = 0.153   REFUSED
#     2 words -> 940                        = 0.266
#     3 words -> 1410                       = 0.352
#
# So a single word failed on prose VOLUME while being in exactly the right
# script, and ru and uz-Cyrl died at LANGUAGE_MISMATCH with an empty path list
# (jobs 933b7a05 and b3836bc1). Three words, for margin as a plan gains phases.
_SCRIPT_BY_LANGUAGE: dict[str, str] = {
    "en": "alpha",
    "uz": "oʻalfa",
    "ru": "альфа бета гамма",
    "uz-cyrl": "алфа бета гамма",
}

# Placeholder plan prose in each plan language's own script, for the local
# fixture (P1-T11) and the bench author. The pipeline checks every plan leaf's
# script, so a fixture plan must be written in the language it is for.
# Clinically meaningless by design.
FIXTURE_PROSE: dict[str, dict[str, str]] = {
    "en": {
        "diagnosis": "rehabilitation after joint surgery",
        "phase": "early",
        "goal": "control pain and restore range",
        "review": "review at two weeks",
        "unknown": "the discharge summary is not available",
        "movement": "movement",
        "days": "days",
    },
    "ru": {
        "diagnosis": "реабилитация после операции на суставе",
        "phase": "ранний",
        "goal": "уменьшить боль и восстановить объём движений",
        "review": "повторная оценка через две недели",
        "unknown": "выписной эпикриз недоступен",
        "movement": "упражнение",
        "days": "дней",
    },
    "uz": {
        "diagnosis": "boʻgʻim operatsiyasidan keyingi reabilitatsiya",
        "phase": "erta",
        "goal": "ogʻriqni kamaytirish va harakat hajmini tiklash",
        "review": "ikki haftadan keyin qayta baholash",
        "unknown": "chiqarish xulosasi mavjud emas",
        "movement": "mashq",
        "days": "kun",
    },
    "uz-cyrl": {
        "diagnosis": "бўғим операциясидан кейинги реабилитация",
        "phase": "эрта",
        "goal": "оғриқни камайтириш ва ҳаракат ҳажмини тиклаш",
        "review": "икки ҳафтадан кейин қайта баҳолаш",
        "unknown": "чиқариш хулосаси мавжуд эмас",
        "movement": "машқ",
        "days": "кун",
    },
}


def script_for_language(language: str | None) -> str:
    return _SCRIPT_BY_LANGUAGE.get(str(language or "en").lower(), "alpha")


def target_language(req: LLMRequest) -> str | None:
    """Which language THIS request wants its free text written in.

    Every candidate stage but verify carries `target_language` in its payload;
    verify returns None, which synthesises in English only fields its answer
    overwrites.
    """
    return str(_payload(req).get("target_language") or "") or None


def _load_recorded(directory: str | None) -> ScriptedLLMProvider | None:
    """Every exported fixture in `directory`, merged into one scripted provider.

    Merging rather than choosing means a local environment can hold the
    recordings of several real generations at once and each stage is answered by
    whichever recording saw that exact prompt.
    """
    if not directory:
        return None
    root = Path(directory)
    if not root.is_dir():
        logger.warning("LLM_FIXTURE_DIR %s is not a directory; synthesis only", directory)
        return None
    calls: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("skipping unreadable fixture %s: %s", path.name, exc)
            continue
        found = payload.get("calls")
        if isinstance(found, list):
            calls.extend(item for item in found if isinstance(item, dict))
    if not calls:
        logger.warning("no recorded calls under %s; synthesis only", directory)
        return None
    logger.info("local fixture provider loaded %d recorded calls from %s", len(calls), directory)
    return ScriptedLLMProvider(calls)


def _missing_required(value: Any, schema: Any, root: dict[str, Any], path: str = "") -> list[str]:
    """The `required` keys this value does not carry, at any depth.

    Structural only: it asks whether the keys the schema demands are present,
    never whether their contents are any good. That is the whole question a
    replayed answer has to survive, and it needs no jsonschema dependency to
    ask.
    """
    if not isinstance(schema, dict):
        return []
    schema = resolve_ref(schema, root)
    if isinstance(value, list):
        items = schema.get("items")
        return [
            miss
            for index, item in enumerate(value)
            for miss in _missing_required(item, items, root, f"{path}[{index}]")
        ]
    if not isinstance(value, dict):
        return []
    missing = [
        f"{path}.{name}".lstrip(".") for name in (schema.get("required") or []) if name not in value
    ]
    properties = schema.get("properties") or {}
    for name, item in value.items():
        missing.extend(
            _missing_required(item, properties.get(name), root, f"{path}.{name}".lstrip("."))
        )
    return missing


# ── the three-call pipeline's four stages ─────────────────────────────────
#
# A synthesised value satisfies a schema and nothing else, and the pipeline
# checks more than schemas: facts must quote the case verbatim, every id must
# be one the server supplied, every claim needs a verdict, and the plan must
# bind to the registry. These answer each stage from ITS OWN REQUEST (the ids,
# evidence and registry rows the server sent), so the local stack and
# Playwright run the real candidate path with no vendor and no PubMed.
# Clinically meaningless by design, and stamped `local-fixture`.


def _payload(req: LLMRequest) -> dict[str, Any]:
    try:
        value = json.loads(req.user_message or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _policy(req: LLMRequest) -> dict[str, Any]:
    """The bundle the server sent as the second system block."""
    for block in req.system or []:
        text = str((block or {}).get("text") or "")
        if text.startswith("VERSIONED_POLICY_BUNDLE:"):
            try:
                return json.loads(text.split("\n", 1)[1])
            except (IndexError, ValueError):
                return {}
    return {}


def _assess_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION

    payload, policy = _payload(req), _policy(req)
    sources = [str(s) for s in payload.get("source_ids") or []] or ["case_history"]
    case = str(payload.get("case") or "")
    sentence = re.match(r".*?[.!?](?:\s|$)", case, flags=re.DOTALL)
    quote = (sentence.group(0) if sentence else case).strip()
    vocabulary = payload.get("registry_vocabulary") or {}
    specialties = list(vocabulary.get("specialties") or [])[:1]
    classes = policy.get("field_classification_map") or {}
    field = next((name for name, kind in classes.items() if kind == "CLINICAL_REQUIRED"), "case")
    value.update(
        contract_version=CONTRACT_VERSION,
        policy_version=str(policy.get("policy_version") or PROVIDER_NAME),
        facts=[
            {
                "category": "index_condition",
                "field": field,
                "value": quote,
                "source_id": sources[0],
                "source_quote": quote,
                "presence": "present",
                "temporality": "current",
                "certainty": "confirmed",
                "reporter": "unknown",
                "laterality": "unknown",
            }
        ]
        if quote
        else [],
        data_quality={
            "missing_required_facts": [],
            "blocking_missing_facts": [],
            "contradictions": [],
        },
        field_classifications=[{"field": field, "classification": "CLINICAL_REQUIRED"}],
        acute_findings=[
            {"rule_id": str(rule["rule_id"]), "state": "ABSENT", "source_ids": [sources[0]]}
            for rule in policy.get("acute_danger_taxonomy") or []
            if isinstance(rule, dict) and rule.get("rule_id")
        ],
        current_acute_status="NONE",
        proposed_disposition="PROCEED",
        disposition_reason="local fixture: nothing acute is stated",
        # Required server-side since 2026-10-17 (candidate 31): an assessment states its
        # exercise needs and safety-domain rows; an empty list is a stated answer.
        retrieval_needs=[{"need_id": "fixture-need", "query": "exercise", "origin_ids": [sources[0]]}],
        safety_domain_relevance=[],
        evidence_queries=[
            {
                "query_id": "fixture-exercise",
                "condition": "rehabilitation",
                "intervention": "exercise",
                "population": "adults",
                "rehabilitation_phase": "early",
                "drugs": [],
                "domain": "exercise",
                "status": "REQUIRED",
                "reason": "local fixture",
                "origin_ids": [sources[0]],
                "search_condition": "rehabilitation",
                "search_intervention": "exercise",
            }
        ],
        registry_targeting={
            "specialties": specialties,
            "body_regions": list(vocabulary.get("body_regions") or [])[:1],
            # NOT "rehabilitation". That word is in `_CONDITION_STOPWORDS`
            # (every registry row is rehabilitation), so
            # `_expand_condition_keywords` discarded it and tier 1 of
            # `pool_for` never ran a single query. Tier 2 (region) then
            # applies the SAME specialty filter as `base` plus an
            # independently-picked region, and nothing guarantees the two
            # co-occur: against the real seeded gate registry (P4-T4,
            # 2026-09-12), `specialties[:1]`/`body_regions[:1]` picked
            # ('burns',)/('ADL',) — 15 burns rows, 28 ADL rows, 0 with both —
            # so every fixture-mode job stopped at REGISTRY_POOL_EMPTY after
            # one call.
            #
            # The specialty just picked is itself a usable term: it is not a
            # stopword, and tier 1 also ILIKE-matches `specialty` directly, so
            # it always finds that specialty's own rows without depending on
            # a region pairing. Verified against the same gate registry: all
            # 16 real jobs then completed in 3 calls.
            "condition_keywords": specialties,
        },
    )
    return value


def _author_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    from app.features.plan_generation.application.llm_functions import (
        CONTRACT_VERSION,
        delivered_plan_schema,
    )

    payload, policy = _payload(req), _policy(req)
    language = str(payload.get("target_language") or "en")
    prose = FIXTURE_PROSE.get(language.lower(), FIXTURE_PROSE["en"])
    pmids = [
        str(r["pmid"])
        for r in payload.get("evidence") or []
        if isinstance(r, dict) and r.get("pmid")
    ]
    registry = [
        str(r["registry_id"])
        for r in payload.get("registry_candidates") or []
        if isinstance(r, dict) and r.get("registry_id")
    ]
    # SPEC-ORCHESTRATOR: candidates arrive per need; the fixture takes the
    # first need that offers one, names that need, and decides every need.
    by_need = [n for n in payload.get("registry_candidates_by_need") or [] if isinstance(n, dict)]
    need_id = None
    registry_name: str | None = None
    for need in by_need:
        rows = [r for r in need.get("candidates") or [] if isinstance(r, dict) and r.get("registry_id")]
        if rows and need_id is None:
            need_id, registry = str(need.get("need_id")), [str(rows[0]["registry_id"])]
            registry_name = rows[0].get("name") if isinstance(rows[0].get("name"), str) else None
    if registry and registry_name is None:
        for r in payload.get("registry_candidates") or []:
            if isinstance(r, dict) and str(r.get("registry_id")) == registry[0] and isinstance(r.get("name"), str):
                registry_name = r["name"]
    facts = [
        str(f["fact_id"])
        for f in payload.get("accepted_facts") or []
        if isinstance(f, dict) and f.get("fact_id")
    ]
    plan = synthesise(delivered_plan_schema(), word=script_for_language(language))
    exercise = dict(plan["phases"][0]["exercises"][0])
    exercise.update(name=prose["movement"], sets=3, reps=10)
    exercise.pop("exercise_id", None)
    if registry:
        exercise["exercise_id"] = registry[0]
        # A REGISTRY EXERCISE IS NAMED BY THE REGISTRY (RG-10, the real author's
        # contract): the reviewed four-language name binds at verify time only when
        # the authored English equals the registry's, so a fixture word here left the
        # stored name unconfirmed and closed ru/uz/uz-Cyrl with
        # registry_text_not_verified (bench four-language corpus on candidates 32-35,
        # the first runs in which the fixture's stated need retrieved a real row).
        if registry_name:
            exercise["name"] = registry_name
    exercise["need_id"] = need_id
    exercise["evidence_pmids"] = [] if registry else pmids[:1]
    plan["phases"] = [
        {
            **plan["phases"][0],
            "phase_number": 1,
            "phase_name": prose["phase"],
            "goal": prose["goal"],
            "duration_days": 14,
            "duration": f"14 {prose['days']}",
            "exercises": [exercise],
        }
    ]
    plan["plan_metadata"].update(
        patient_name="Anonim",
        patient_id="0",
        start_date=date.today().isoformat(),
        diagnosis_short=prose["diagnosis"],
        total_duration_weeks=2,
        total_duration_days=14,
    )
    plan.update(
        verdict="proceed",
        decision="proceed",
        reassessment=[prose["review"]],
        uncertainty=[prose["unknown"]],
        # No case names a medication, and a synthesised `dose_times` entry is a
        # word, not the HH:MM the author schema's pattern demands.
        medication_schedule=[],
    )
    if pmids:
        provenance = {"channel": "GENERAL_EVIDENCE", "pmid": pmids[0]}
    elif facts:
        provenance = {"channel": "PATIENT_FACT", "patient_fact_id": facts[0]}
    else:
        provenance = {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "local-fixture"}
    value.update(
        contract_version=CONTRACT_VERSION,
        policy_version=str(policy.get("policy_version") or PROVIDER_NAME),
        target_language=language,
        # Offline synthesis echoes each immutable source; it does not perform
        # or certify a translation. Keep the same coverage contract as the
        # real author without making a provider request.
        localized_disclosures=[
            {"disclosure_id": row["disclosure_id"], "text": row["source_text"]}
            for row in payload.get("required_disclosures") or []
        ],
        statements=[
            {
                "claim_path": "phases.0.exercises.0",
                "text": prose["goal"],
                "provenance": provenance,
                "support_state": "SUPPORTED",
            }
        ],
        plan=plan,
    )
    if by_need:
        value["need_decisions"] = [
            {
                "need_id": str(need.get("need_id")),
                "decision": "REGISTRY" if str(need.get("need_id")) == need_id else "NO_INTERNAL_FIT",
                "registry_id": registry[0] if str(need.get("need_id")) == need_id else None,
                "reason": prose["goal"],
                "external_query": None,
            }
            for need in by_need
        ]
    else:
        value.pop("need_decisions", None)
    return four_language_wire_answer(
        value, req.tool_schema, fixture_translation, mode=_PRESENTATION_TEXTS_MODE.get())


def four_language_wire_answer(value: Any, schema: Any, translate: Callable[[str, str], str],
                              mode: str = "complete") -> Any:
    """An author answer in the request's own wire: on the four-language AUTHOR
    wire every presented plan text becomes {en, ru, uz, uz_cyrl}.

    The local doubles (this provider, tests/bench/schema_double) build a plan in
    English and call this at their boundary, so the suite runs the real
    contract. A `presentation_texts` list a test hook supplied (the retired
    channel) is read as that test's translations of each English text and then
    removed: one source per text. `mode` reproduces what the retired list
    allowed - "omitted" or "partial" leaves a language out - which the
    four-language wire refuses; it exists to prove that.
    """
    from app.features.plan_generation.application.llm_functions import (
        PRESENTATION_TEXT_KEYS, four_language_answer, is_four_language_wire,
    )

    if not isinstance(value, dict) or not is_four_language_wire(schema):
        return value
    supplied = value.pop("presentation_texts", None)
    by_english = {row["en"]: row for row in supplied or [] if isinstance(row, dict) and isinstance(row.get("en"), str)}

    def text(english: str, language: str) -> str:
        key = PRESENTATION_TEXT_KEYS[language]
        if english in by_english:
            return str(by_english[english].get(key) or "")
        return translate(english, language)

    if isinstance(value.get("plan"), dict):
        value["plan"] = four_language_answer(value["plan"], text)
        if mode in ("omitted", "partial"):
            _leave_languages_out(value["plan"], every=1 if mode == "omitted" else 2)
    if _four_language_disclosures(schema) and isinstance(value.get("localized_disclosures"), list):
        # A-04: the master wire writes each disclosure in four languages; the double translates, never echoes.
        value["localized_disclosures"] = [
            {**row, "text": {"en": row["text"], **{key: text(row["text"], language)
                                                   for language, key in PRESENTATION_TEXT_KEYS.items()}}}
            if isinstance(row, dict) and isinstance(row.get("text"), str) else row
            for row in value["localized_disclosures"]
        ]
    if _four_language_requirements(schema) and isinstance(value.get("statements"), list):
        # C5: each open requirement for the Doctor in four languages ("" stays unwritten in all four).
        def four(item: Any) -> Any:
            if isinstance(item, str) and item.strip():
                return {"en": item, **{key: text(item, language) for language, key in PRESENTATION_TEXT_KEYS.items()}}
            return item

        value["statements"] = [
            {**row,
             **({"missing_support": [four(v) for v in row["missing_support"]]}
                if isinstance(row.get("missing_support"), list) else {}),
             **({"clarification_request": four(row["clarification_request"])} if "clarification_request" in row else {})}
            if isinstance(row, dict) else row
            for row in value["statements"]
        ]
    return value


def _four_language_requirements(schema: Any) -> bool:
    props = ((((schema or {}).get("properties") or {}).get("statements") or {}).get("items") or {}).get("properties") or {}
    request = props.get("clarification_request") or {}
    return any(isinstance(option, dict) and isinstance(option.get("properties"), dict)
               for option in (request.get("anyOf") or [request]))


def _four_language_disclosures(schema: Any) -> bool:
    props = (((schema or {}).get("properties") or {}).get("localized_disclosures") or {}).get("items") or {}
    text = (props.get("properties") or {}).get("text") or {}
    return any(isinstance(option, dict) and isinstance(option.get("properties"), dict)
               for option in (text.get("anyOf") or [text]))


def _leave_languages_out(plan: Any, every: int) -> None:
    from app.features.plan_generation.application.llm_functions import FOUR_LANGUAGE_KEYS

    seen = 0

    def walk(node: Any) -> None:
        nonlocal seen
        if isinstance(node, dict) and set(node) == set(FOUR_LANGUAGE_KEYS):
            if seen % every == 0:
                for key in FOUR_LANGUAGE_KEYS[1:]:
                    node.pop(key)
            seen += 1
            return
        for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            walk(child)

    walk(plan)


# HOW COMPLETE THE SYNTHESISED AUTHOR'S FOUR-LANGUAGE TEXTS ARE: "complete" (the
# default), "partial" or "omitted". Root L1 added the incomplete modes to show the
# retired list's omissions offline; on the four-language wire such an answer is
# not wire-valid, and the modes now prove the wire refuses it.
PRESENTATION_TEXTS_MODES = ("complete", "partial", "omitted")
PRESENTATION_TEXTS_MODE_ENV = "LLM_FIXTURE_PRESENTATION_TEXTS"
_PRESENTATION_TEXTS_MODE: "contextvars.ContextVar[str]" = contextvars.ContextVar(
    "fixture_presentation_texts_mode", default="complete")


def apply_fixture_coverage(req, value):
    """Supply the typed transport contract, never a clinical evaluation oracle."""
    item = (req.tool_schema or {}).get("properties", {}).get("verdicts", {}).get("items", {})
    branches = item.get("anyOf", [item])
    if not any("requirement_state" in b.get("properties", {}) for b in branches):
        return value
    # S8: the wire names no job identity; like the model, the double reads the run's need
    # ids and its citable sources from the input (a stored request may still carry enums).
    shared = (_payload(req).get("shared_context") or {}) if req.user_message else {}
    input_needs = [str(q["query_id"]) for q in shared.get("evidence_queries") or []
                   if isinstance(q, dict) and q.get("query_id")]
    input_sources = sorted(
        {str(r["pmid"]) for r in shared.get("evidence") or [] if isinstance(r, dict) and r.get("pmid")}
        | {str(f[k]) for f in shared.get("accepted_facts") or [] if isinstance(f, dict)
           for k in ("fact_id", "source_id") if f.get(k)}
        | {str(c["exercise_id"]) for c in shared.get("registry_candidates") or []
           if isinstance(c, dict) and c.get("exercise_id")}
    )
    for row in value.get("verdicts", []):
        row["requirement_state"] = "SUPPORTED"
        branch = next((b for b in branches if row.get("claim_path") in
                       b.get("properties", {}).get("claim_path", {}).get("enum", [])), branches[0])
        need_items = branch.get("properties", {}).get("associated_need_ids", {}).get("items", {})
        row["associated_need_ids"] = need_items["enum"] if "enum" in need_items else input_needs
        if not row.get("source_ids"):
            branch = next((b for b in branches if row.get("claim_path") in
                           b.get("properties", {}).get("claim_path", {}).get("enum", [])), {})
            source_items = branch.get("properties", {}).get("source_ids", {}).get("items", {})
            allowed = source_items["enum"] if "enum" in source_items else input_sources
            row["source_ids"] = allowed[:1]
        # NOTHING TO CITE IS NOT SUPPORT. The VERIFY wire admits SUPPORTED only
        # with a source (a localization claim excepted). With no citable source
        # in the input (every fact withheld, no evidence retrieved) the double
        # answered SUPPORTED with none - a wire-INVALID answer no strict model
        # can return (contract conformance, 2026-10-12). It answers what the
        # wire leaves: the coupled refusal, a missing patient fact.
        if (row.get("verdict") == "SUPPORTED" and not row.get("source_ids")
                and not str(row.get("claim_path") or "").startswith("statements.disclosure_")):
            row.update(verdict="INSUFFICIENT_INFORMATION", requirement_state="PATIENT_FACT_MISSING")
    return value


def _verify_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION

    payload, policy = _payload(req), _policy(req)
    evidence = (payload.get("shared_context") or {}).get("evidence") or []
    pmids = [str(r["pmid"]) for r in evidence if isinstance(r, dict) and r.get("pmid")]
    value.update(
        contract_version=CONTRACT_VERSION,
        policy_version=str(policy.get("policy_version") or PROVIDER_NAME),
        verdicts=[
            {
                "claim_path": str(claim.get("claim_path") or ""),
                "verdict": "SUPPORTED",
                "reason_codes": [],
                # A localization claim's one source is bound by the server;
                # the strict wire offers it none to choose.
                "source_ids": [] if claim.get("disclosure_source") else pmids[:1],
                "repairable": False,
            }
            for claim in payload.get("claims") or []
            if isinstance(claim, dict)
        ],
    )
    if "presentation_fidelity" in (req.tool_schema or {}).get("properties", {}):
        from app.features.plan_generation.application.llm_functions import PRESENTATION_TEXT_KEYS
        from app.features.plan_generation.application.plan_presentations import presentation_text_problem

        shared = payload.get("shared_context") or {}
        registry_texts = set()
        for candidate in shared.get("registry_candidates") or []:
            if not isinstance(candidate, dict):
                continue
            registry_texts.add(candidate.get("name"))
            registry_texts.update((candidate.get("instructions") or {}).values())
        # THE PLAN'S BOUND EXERCISE TEXTS ARE THE REGISTRY'S (bind_media rebinds a
        # registry exercise's name and instructions to the reviewed display texts
        # before verification). The verifier row carries the row's canonical
        # identity name, which differs from the reviewed English display name on
        # 1,266 of 2,461 registry rows ("Submaximal Aerobic - ALS" vs "Submaximal
        # Aerobic Exercise"), so a reviewed name judged by canonical identity alone
        # read as unverified and closed ru/uz/uz-Cyrl (bench four-language corpus,
        # candidates 32-36). A real verifier judges the texts themselves.
        for phase in (shared.get("plan") or {}).get("phases") or []:
            for exercise in (phase.get("exercises") or []) if isinstance(phase, dict) else []:
                if isinstance(exercise, dict):
                    for key in ("name", "instructions"):
                        if isinstance(exercise.get(key), str):
                            registry_texts.add(exercise[key])
        value["presentation_fidelity"] = []
        value["presentation_issues"] = []
        for row in shared.get("presentation_texts") or []:
            english, identifier = row.get("en"), row.get("id")
            if not isinstance(english, str) or not isinstance(identifier, str):
                continue
            judged = {}
            for lang, key in PRESENTATION_TEXT_KEYS.items():
                text = row.get(key)
                # A synthetic transport oracle, NOT clinical equivalence: own
                # marked text must match exactly; supplied registry prose must
                # pass the deterministic contract. Runtime still binds registry
                # text exactly before it can publish a presentation.
                valid = (presentation_text_problem(english, text, lang) is None
                         and (text == fixture_translation(english, lang)
                              or english in registry_texts))
                judged[key] = valid
                if not valid:
                    value["presentation_issues"].append({
                        "id": identifier, "language": key,
                        "issue": "Synthetic fixture presentation contract mismatch",
                    })
            value["presentation_fidelity"].append({"id": identifier, **judged})
    return apply_fixture_coverage(req, value)


def _repair_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION

    payload, policy = _payload(req), _policy(req)
    value.update(
        contract_version=CONTRACT_VERSION,
        policy_version=str(policy.get("policy_version") or PROVIDER_NAME),
        patches=[
            {
                "claim_path": str(claim.get("claim_path") or ""),
                "action": "WITHHOLD",
                "preserved_reason_codes": ["LOCAL_FIXTURE"],
            }
            for claim in payload.get("claims") or []
            if isinstance(claim, dict)
        ],
    )
    return value


_LATIN = "abcdefghijklmnopqrstuvwxyz"
_TO_CYRILLIC = str.maketrans(_LATIN + _LATIN.upper(), "абцдефгхийклмнопкрстуввксз" + "абцдефгхийклмнопкрстуввксз".upper())


def _latin_letter(ch: str) -> str:
    """One Cyrillic letter as a Latin letter, by its Unicode letter name
    (CYRILLIC SMALL LETTER SHA -> 's'). A fixture marker, not transliteration."""
    import unicodedata

    name = unicodedata.name(ch, "")
    if "LETTER " not in name:
        return ch
    letter = name.split("LETTER ", 1)[1].split()[0][:1]
    return letter.upper() if ch.isupper() else letter.lower()


def in_script(text: str, language: str) -> str:
    """`text` with its letters written in `language`'s script: a fixture is not a
    translation, but each locale's fixture is in that locale's script like a real
    answer, in BOTH directions.

    Cases arrive in Russian or Uzbek Cyrillic, so source prose routinely holds
    Cyrillic. Converting only Latin->Cyrillic left that Cyrillic inside the
    Uzbek Latin fixture, which the presentation validator correctly refused as
    a script mismatch (candidate04: four approvals 409 PRESENTATION_NOT_READY,
    language uz, state INVALID)."""
    from app.features.plan_generation.infrastructure.language_check import CYRILLIC_RANGE, expected_script
    from app.features.plan_generation.domain.entities import PlanLanguage

    if expected_script(PlanLanguage(language)) == "cyrillic":
        return text.translate(_TO_CYRILLIC)
    return "".join(
        _latin_letter(ch) if CYRILLIC_RANGE[0] <= ord(ch) <= CYRILLIC_RANGE[1] else ch for ch in text
    )


def fixture_translation(text: str, language: str) -> str:
    return in_script(f"[{language} fixture] {text}", language)


def _refresh_targets(req: LLMRequest, key: str) -> dict[str, list[str]]:
    """{sentence id: [wire target]} exactly as the request's own schema names them.

    The doctor-edit refresh (presentation_propagation) is the only sender of
    these two stages: one translation request and one check, each keyed by
    sentence id, each id naming its targets (en, ru, uz, uz_cyrl).
    """
    per_id = req.tool_schema["properties"][key]["properties"]
    return {identifier: list(leaf["properties"]) for identifier, leaf in per_id.items()}


def _translate_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    """Each supplied sentence, marked as a local fixture in each of its targets.

    Numbers are carried unchanged, as the presentation validator requires; the
    marker keeps a local run from passing English off as a translation. A
    sentence the doctor wrote in Russian or Uzbek gets its English the same way
    (Latin letters, "[en fixture]"), which is what normalizes it into the master.
    """
    from app.features.plan_generation.application.presentation_propagation import WIRE_KEY

    language = {wire: lang for lang, wire in WIRE_KEY.items()}
    source = json.loads(req.user_message)["source"]["entries"]
    return {"translations": {
        identifier: {target: fixture_translation(source[identifier]["text"], language[target])
                     for target in targets}
        for identifier, targets in _refresh_targets(req, "translations").items()
    }}


def _presentation_verify_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    return {"faithful": {identifier: {target: True for target in targets}
                         for identifier, targets in _refresh_targets(req, "faithful").items()},
            "issues": []}


def _single_request_answer(req: LLMRequest, value: dict[str, Any]) -> dict[str, Any]:
    """single_llm: the assessment and the authored plan in one answer (generation_strategy.py)."""
    return {"assessment": _assess_answer(req, value), "author": _author_answer(req, value)}


_CANDIDATE_ANSWERS: dict[str, Callable[[LLMRequest, dict], dict]] = {
    "assess_patient_context": _assess_answer,
    "author_grounded_rehabilitation_plan": _author_answer,
    "author_complete_plan_single_request": _single_request_answer,
    "verify_complete_artifact": _verify_answer,
    "repair_rejected_artifact_paths": _repair_answer,
    # The bounded recheck inside logical call 3 is sent with the verify schema
    # and payload (pipeline/verification.py), so it is answered as verify is
    # (C4-8: it had no answer and a local run died at its first repair).
    "recheck_repaired_artifact_paths": _verify_answer,
    # The doctor-edit refresh's two requests (presentation_propagation): one
    # translation and one check, keyed by sentence id. A generation sends neither.
    "translate_plan_presentations": _translate_answer,
    "verify_plan_presentations": _presentation_verify_answer,
}


class FixtureEvidenceRetriever:
    """Evidence for LLM_FIXTURE_MODE: deterministic, local, never PubMed."""

    per_query = 3

    def __init__(self) -> None:
        self.query_audit: list[dict[str, Any]] = []

    async def retrieve(self, query: Any) -> list[EvidenceArticle]:
        from app.features.plan_generation.infrastructure.evidence_retriever import (
            record_call_audit,
        )

        seed = hashlib.sha256(
            json.dumps(
                [query.condition, query.intervention, query.domain], ensure_ascii=False
            ).encode()
        ).hexdigest()
        articles = [
            EvidenceArticle(
                pmid=f"9{int(seed[index * 7 : (index + 1) * 7], 16) % 9_999_999:07d}",
                title=f"Local fixture evidence {index + 1} for {query.domain}",
                journal="Local fixture",
                year="2026",
                url="https://pubmed.ncbi.nlm.nih.gov/",
                passage="Local fixture passage: supervised exercise improved function in adults.",
                source=PROVIDER_NAME,
                domain=query.domain,
                query_ids=(query.query_id,) if query.query_id else (),
            )
            for index in range(self.per_query)
        ]
        # The per-query row PubMedEvidenceRetriever writes, here and into the
        # checkpoint wrapper's basket, so a fixture job's persisted audit is not empty.
        row = {
            "query": asdict(query),
            "kind": "retrieval_summary",
            "outcome": "returned",
            "memo_hit": False,
            "duration_ms": 0.0,
            "pmids": [a.pmid for a in articles],
            "estimated_cost_usd": None,
        }
        self.query_audit.append(row)
        record_call_audit(row)
        return articles



_RESERVED_ROW: "contextvars.ContextVar[int | None]" = contextvars.ContextVar("fixture_reserved_row", default=None)


async def reserve_like_the_adapter(req: Any) -> None:
    """The local stand-in honours the paid adapter's wire contract.

    openai_provider reserves the request's budget on its ledger row BEFORE it
    opens the stream, and every ledger reader relies on it: a pending row of a
    dead attempt with no reservation was never sent (call_ledger.possibly_sent).
    The fixture provider answered without reserving, so a gate that killed a
    fixture call mid-flight left a row that looked unsent although the stand-in
    "sent" it, and recovery re-bought its stage (fork A, 2026-10-09). Under the
    recording leaf (a ledger and a physical row) it now reserves once per row,
    as the adapter does; called directly, outside the leaf, it reserves nothing.
    """
    from app.features.plan_generation.application import call_ledger, spend_ledger

    row_id = spend_ledger._PHYSICAL_CALL_ID.get()
    if call_ledger.current() is None or row_id is None or _RESERVED_ROW.get() == row_id:
        return
    from .wire_spend_budget import reserve_wire_budget

    await reserve_wire_budget(
        input_tokens=max(1, len(str(getattr(req, "user_message", "") or "")) // 4),
        output_tokens=int(getattr(req, "max_output_tokens", 0) or 0),
        cost_usd="0",
        model=PROVIDER_NAME,
    )
    _RESERVED_ROW.set(row_id)

class FixtureLLMProvider:
    """A provider that never opens a socket."""

    def __init__(self, fixture_dir: str | None = None, *, presentation_texts: str = "complete") -> None:
        if presentation_texts not in PRESENTATION_TEXTS_MODES:
            raise ValueError(f"presentation_texts must be one of {PRESENTATION_TEXTS_MODES}")
        self._recorded = _load_recorded(fixture_dir)
        self._presentation_texts = presentation_texts
        self.calls: list[dict[str, Any]] = []

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        token = _PRESENTATION_TEXTS_MODE.set(self._presentation_texts)
        try:
            return await self._call_with_tool(req)
        finally:
            _PRESENTATION_TEXTS_MODE.reset(token)

    async def _call_with_tool(self, req: LLMRequest) -> LLMResponse:
        await reserve_like_the_adapter(req)
        stage = str(getattr(req, "generation_stage", None) or "unattributed")

        if self._recorded is not None:
            try:
                response = await self._recorded.call_with_tool(req)
            except ReplayMiss:
                pass  # No recording of this prompt; fall through to synthesis.
            else:
                # A RECORDING IS AN ANSWER TO THE PROMPT IT WAS RECORDED FOR.
                #
                # `ScriptedLLMProvider` matches on (stage, prompt_sha), and an
                # exact sha guarantees the same prompt and so the same tool
                # schema. A fixture may also key a call as `prompt_sha="*"`,
                # which says the opposite — answer this stage whatever the prompt
                # — and nothing then checked that the reply fit the schema the
                # request declared. This catches any stage whose wildcard
                # recording is the wrong shape.
                #
                # It drops the WHOLE recording: recorded and synthesised answers
                # to stages the pipeline cross-checks do not have to agree, and
                # their disagreement surfaces as a clinical gate failure.
                missing = _missing_required(response.tool_input, req.tool_schema, req.tool_schema)
                if missing:
                    logger.warning(
                        "recorded reply for stage %s does not satisfy this request's schema "
                        "(missing %s); dropping the recording and synthesising",
                        stage,
                        ", ".join(missing[:6]),
                    )
                    self._recorded = None
                else:
                    self.calls.append({"stage": stage, "source": "recorded"})
                    # A RECORDING BILLS NOTHING HERE (A04-3). It kept the live
                    # call's historical cost (e.g. USD 0.50) and was counted as
                    # spend. Tokens stay as recorded (they describe the prompt);
                    # the cost and the provider are this local run's.
                    return replace(
                        response,
                        estimated_cost_usd=0.0,
                        provider=PROVIDER_NAME,
                        model=PROVIDER_NAME,
                    )

        try:
            tool_input = synthesise(req.tool_schema, word=script_for_language(target_language(req)))
        except SchemaSynthesisError as exc:
            # Naming the stage and the schema path is the whole diagnostic
            # value: it says which stage sent a shape nothing can satisfy.
            raise RuntimeError(f"local fixture cannot answer stage {stage}: {exc}") from exc

        if isinstance(tool_input, dict):
            candidate_answer = _CANDIDATE_ANSWERS.get(stage)
            if candidate_answer is not None:
                tool_input = candidate_answer(req, tool_input)
            else:
                raise RuntimeError(f"local fixture has no answer for stage {stage}")

        self.calls.append({"stage": stage, "source": "synthesised"})
        raw = json.dumps(tool_input, ensure_ascii=False)
        return LLMResponse(
            tool_input=tool_input if isinstance(tool_input, dict) else {"value": tool_input},
            raw_text=raw,
            input_tokens=len(req.user_message or "") // 4,
            output_tokens=len(raw) // 4,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=0,
            model=PROVIDER_NAME,
            # Zero, and true. A local run must not add a cent to any spend
            # figure, or the cost tables stop meaning what they say.
            estimated_cost_usd=0.0,
            truncated=False,
            stop_reason="completed",
            provider=PROVIDER_NAME,
            reasoning_tokens=0,
        )

    async def preflight(self) -> dict:
        return {
            "ok": True,
            "transient": False,
            "model": PROVIDER_NAME,
            "error_type": None,
            "message": "local fixture provider; no vendor account in use",
            "latency_ms": 0,
        }

    def get_status_map(self) -> dict:
        return {PROVIDER_NAME: {"ok": True, "detail": "local fixtures"}}


def build_fixture_provider() -> FixtureLLMProvider:
    return FixtureLLMProvider(
        fixture_dir=os.environ.get("LLM_FIXTURE_DIR") or None,
        presentation_texts=os.environ.get(PRESENTATION_TEXTS_MODE_ENV) or "complete",
    )
