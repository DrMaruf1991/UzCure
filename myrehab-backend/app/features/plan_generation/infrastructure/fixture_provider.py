"""Answer every generation stage locally, from recorded calls or from the schema.

WHY THIS EXISTS. Until now the product could not be run at all without a paid
vendor account: `Settings` refuses to start without `ANTHROPIC_API_KEY`, and
every generation reaches a real provider. That made the ordinary work of a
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
development or test, so a production or staging process cannot reach this file
even if the flag is set in its environment.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import asdict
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
# UZBEK LATIN NEEDS MORE THAN THE RIGHT SCRIPT. `looks_compliant` cannot tell
# Uzbek Latin from English by alphabet — they share one — so it reads a plan as
# English when the text carries three English function words and NO Uzbek
# signal. A plan's JSON supplies those three on its own (`for`, `day`, `week`
# appear in the field names), so a signal-free placeholder failed the whole
# plan: job 44d1764f, 2026-09-04, LANGUAGE_MISMATCH with an EMPTY list of
# offending paths, because no single field was wrong. `oʻ` is the tutuq
# belgisi from that gate's own `_UZBEK_LATIN_MARKERS` — the cheapest thing that
# is unmistakably Uzbek Latin and still obviously a placeholder.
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


# ponytail: kept only for ops/seed_local_evidence_cache.py's --from-patients
# bootstrap, whose keys the candidate's fixture stack never asks for (it answers
# evidence from FixtureEvidenceRetriever); delete both together.
def _subject_terms(text: str) -> list[str]:
    """A few words naming what this case is about, lifted verbatim.

    The diagnosis the server supplied, cut to four Latin words: a copy rather
    than a clinical judgement.
    """
    for pattern in (
        # The structured case payload, which carries the doctor's diagnosis.
        r"['\"]diagnosis['\"]\s*:\s*['\"]([^'\"]{3,200})['\"]",
        # The search-term stage, which is handed the concept as bare prose.
        r"Clinical concept:\s*\n(.{3,300}?)\n",
    ):
        match = re.search(pattern, text, re.DOTALL)
        if match:
            words = re.findall(r"[A-Za-z][A-Za-z-]{2,}", match.group(1))
            if words:
                return words[:4]
    return []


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
    return value


def apply_fixture_coverage(req, value):
    """Supply the typed transport contract, never a clinical evaluation oracle."""
    item = (req.tool_schema or {}).get("properties", {}).get("verdicts", {}).get("items", {})
    branches = item.get("anyOf", [item])
    if not any("requirement_state" in b.get("properties", {}) for b in branches):
        return value
    for row in value.get("verdicts", []):
        row["requirement_state"] = "SUPPORTED"
        branch = next((b for b in branches if row.get("claim_path") in
                       b.get("properties", {}).get("claim_path", {}).get("enum", [])), branches[0])
        row["associated_need_ids"] = branch.get("properties", {}).get("associated_need_ids", {}).get("items", {}).get("enum", [])
        if not row.get("source_ids"):
            branch = next((b for b in branches if row.get("claim_path") in
                           b.get("properties", {}).get("claim_path", {}).get("enum", [])), {})
            allowed = branch.get("properties", {}).get("source_ids", {}).get("items", {}).get("enum", [])
            row["source_ids"] = allowed[:1]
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
                "source_ids": (
                    [claim["disclosure_source"]["disclosure_id"]]
                    if claim.get("disclosure_source") else pmids[:1]
                ),
                "repairable": False,
            }
            for claim in payload.get("claims") or []
            if isinstance(claim, dict)
        ],
    )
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


_CANDIDATE_ANSWERS: dict[str, Callable[[LLMRequest, dict], dict]] = {
    "assess_patient_context": _assess_answer,
    "author_grounded_rehabilitation_plan": _author_answer,
    "verify_complete_artifact": _verify_answer,
    "repair_rejected_artifact_paths": _repair_answer,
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


class FixtureLLMProvider:
    """A provider that never opens a socket."""

    def __init__(self, fixture_dir: str | None = None) -> None:
        self._recorded = _load_recorded(fixture_dir)
        self.calls: list[dict[str, Any]] = []

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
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
                    return response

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
    return FixtureLLMProvider(fixture_dir=os.environ.get("LLM_FIXTURE_DIR") or None)
