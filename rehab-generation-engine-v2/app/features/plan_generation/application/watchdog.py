"""THE POST-JOB WATCHDOG: deterministic invariants over PERSISTED data (owner
directive 2026-10-16, docs/UZCURE-WATCHDOG-DIRECTIVE-2026-10-16.md §2-§4).

After every terminal generation - succeeded, draft, stopped, failed, timed
out - the worker calls `audit_job`, which loads the job's own durable records
(result, events, call ledger, evidence ledger, registry identities, the four
presentations) and grades them against the invariants below. Nothing here
calls a provider, regenerates anything or reads clinical text into a log.
The audit is ONE durable `watchdog_audit` event; a BLOCK verdict reaches
approval_readiness as WATCHDOG_BLOCK, so the plan cannot be approved or
delivered until the record is understood.

Every verdict names its evidence (JSON paths and ids), the earliest bad
state it can prove, the owner file and a hypothesis (never a diagnosis):
the watchdog reports, it never rewrites clinical content.

Checks (W-xx), severity BLOCK | ATTENTION | INFO:
  W-01 registry identities      an exercise id that is not a registry row the job saw
  W-02 evidence identities      a cited pmid / evidence id the job never retrieved
  W-03 media binding            a bound video whose exercise or content hash is not at its path
  W-04 medication preservation  a current medication fact absent from the schedule and from every finding
  W-05 dropped facts disclosed  a need that references a fact the assessment dropped, with no finding
  W-06 localization             English prose or number drift in a READY ru/uz/uz-cyrl presentation
  W-07 completion truth         the served body's own self-check disagrees with itself
  W-08 claim provenance         a claim grounded on a fact id or evidence id the job does not hold
  W-10 call accounting          physical calls above the cap, or two completed rows of one request
  W-11 timing truth             slo_exceeded / four_language_slo_met disagree with the measured time
  W-12 vendor truth             a served vendor other than the recorded decision, or no decision at all
  W-13 worker events            displaced claims and restarts are named (INFO)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

EVENT_TYPE = "watchdog_audit"
CONTRACT_VERSION = "watchdog/1.0.0"
BLOCK, ATTENTION, INFO = "BLOCK", "ATTENTION", "INFO"
NON_ENGLISH = ("ru", "uz", "uz-cyrl")
_ID_LIKE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{2,}$")


def verdict(check: str, severity: str, *, evidence: list[str], first_bad_state: str, owner: str,
            hypothesis: str, detail: str = "", signature: str = "") -> dict[str, Any]:
    """One verdict; `signature` dedupes the same defect across jobs (issue key = check:signature)."""
    return {"check": check, "severity": severity, "detail": detail, "evidence": sorted(set(evidence))[:40],
            "first_bad_state": first_bad_state, "owner": owner, "hypothesis": hypothesis,
            "issue_key": f"{check}:{signature or first_bad_state}"}


def _exercises(plan: Mapping[str, Any]) -> list[tuple[str, dict]]:
    out = []
    for p, phase in enumerate(plan.get("phases") or []):
        for e, exercise in enumerate((phase or {}).get("exercises") or []):
            if isinstance(exercise, dict):
                out.append((f"phases.{p}.exercises.{e}", exercise))
    return out


def _leaf(node: Any, path: str) -> Any:
    for key in [part for part in str(path or "").split(".") if part]:
        if isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        elif isinstance(node, dict):
            node = node.get(key)
        else:
            return None
    return node


def _cited_ids(node: Any, keys: tuple[str, ...]) -> set[str]:
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in keys:
                    if isinstance(child, list):
                        found.update(str(x) for x in child if isinstance(x, (str, int)))
                    elif isinstance(child, (str, int)):
                        found.add(str(child))
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(node)
    return {x for x in found if x}


# Findings that DISCLOSE a medication omission for the fact ids they name.
_MEDICATION_DISCLOSURE_KINDS = frozenset({"medication_not_addressed", "medication_omitted", "medication_not_scheduled", "medication_schedule_disclosure"})
# Verifier codes that disclose a withheld or dropped fact (the facts the plan could not use).
_MEDICATION_DISCLOSURE_CODES = frozenset({"UNVERIFIABLE_FACTS_WITHHELD", "FACTS_DROPPED_FOR_QUOTATION", "MEDICATION_OMITTED", "MEDICATION_NOT_SCHEDULED"})


def _finding_text(findings: Iterable[Any]) -> str:
    parts = []
    for row in findings or ():
        if isinstance(row, dict):
            for key in ("subject", "detail", "message", "paths", "subjects"):
                value = row.get(key)
                parts.append(" ".join(str(v) for v in value) if isinstance(value, list) else str(value or ""))
    return " ".join(parts).lower()


def _medication_facts(case_facts: Iterable[Any]) -> list[dict]:
    rows = []
    for fact in case_facts or ():
        if not isinstance(fact, dict):
            continue
        notes = fact.get("assessment_annotations") if isinstance(fact.get("assessment_annotations"), dict) else {}
        category = str(fact.get("category") or "")
        if category == "source_excerpt":
            category = str(notes.get("category") or "")
        presence = str(fact.get("presence") or notes.get("presence") or "")
        temporality = str(fact.get("temporality") or notes.get("temporality") or "")
        if category == "medication" and presence in ("present", "") and temporality in ("current", ""):
            rows.append(fact)
    return rows


def _first_drug_token(fact: Mapping[str, Any]) -> str:
    text = str(fact.get("value") or fact.get("source_quote") or "").strip().lower()
    match = re.match(r"[a-zа-яёўқғҳʻ'’/\-]+", text)
    return match.group(0) if match and len(match.group(0)) >= 4 else ""


# W-14b: a paid-path stage that never ran or was rejected before generating, on a job
# that delivered no plan (staging 2026-10-17 11:35: two authors `budget_refused` by the
# engineering ledger, two verifies `provider_error` 400 "Schema is too complex").
_NOT_RUN_OUTCOMES = frozenset({"budget_refused", "provider_error", "context_overflow", "claim_lost"})
_NOT_RUN_OWNERS = {
    "budget_refused": "app/features/plan_generation/infrastructure/engineering_spend_budget.py",
    "provider_error": "app/features/plan_generation/infrastructure/anthropic_provider.py",
    "context_overflow": "app/features/plan_generation/application/context_estimator.py",
}
_NOT_RUN_HYPOTHESES = {
    "budget_refused": "the shared spend authorization refused the reservation (engineering_spend_refused in the log)",
    "provider_error": "the vendor rejected the request before generating; its words are the ledger row's provider_error",
    "context_overflow": "the request does not fit the model window",
}


def audit(body: Mapping[str, Any], *, registry_ids: set[str] | None = None, evidence_ids: set[str] | None = None,
          presentations: Mapping[str, Mapping[str, str]] | None = None, master_texts: Mapping[str, str] | None = None,
          ledger_rows: Iterable[Mapping[str, Any]] = (), events: Iterable[Mapping[str, Any]] = (),
          physical_call_cap: int | None = None, never_sent_outcomes: Iterable[str] = (),
          master_plan: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Grade one persisted job. Pure: no I/O. `body` is the job as the read serves it
    (result, generation_completion, timing, stage_usage, provider_selection, ...).
    `master_texts` is the ENGLISH MASTER's authored texts by path
    (plan_presentations._authored_texts over __meta.artifact.clinical_master); the
    stored result body is the presented view in the requested language, never the
    master (Fable audit 2026-10-16, finding 1). `presentations` maps each locale to
    its `text_by_path`. `never_sent_outcomes` are ledger outcomes the recorder
    never dispatched (call_ledger.NEVER_SENT_OUTCOMES): not physical calls.
    `master_plan` is the canonical English plan (`clinical_master.plan`): the
    STORED body is the presented view, whose exercises carry no `exercise_id`
    (identity lives in registry_provenance / occurrence_id; the read projects
    it), so identities, bindings, facts and claims are judged on the master
    (live staging 2026-10-17 01:11 UTC: 12 false W-01 and 11 false W-03 on
    the first four audited jobs). Without a master the body is judged."""
    from app.features.plan_generation.application.job_truth import self_check

    result = body.get("result") if isinstance(body.get("result"), Mapping) else {}
    meta = result.get("__meta") if isinstance(result.get("__meta"), Mapping) else {}
    # The plan whose identities are judged: the master when the job holds one.
    plan: Mapping[str, Any] = master_plan if isinstance(master_plan, Mapping) and master_plan.get("phases") else result
    # The job's case facts live in the stored body, not in the master (staging 2026-10-17
    # 03:50 UTC: the master held 82 claim rows and 0 case_facts, the body 34 facts; judged
    # on the master every claim was W-08 and no medication fact reached W-04).
    facts: list[Any] = result.get("case_facts") if isinstance(result.get("case_facts"), list) else (plan.get("case_facts") if isinstance(plan.get("case_facts"), list) else [])
    safety = meta.get("safety") if isinstance(meta.get("safety"), Mapping) else {}
    findings = result.get("findings") if isinstance(result.get("findings"), list) else []
    verdicts: list[dict[str, Any]] = []

    # W-01 registry identities
    provenance = meta.get("exercise_provenance") if isinstance(meta.get("exercise_provenance"), list) else []
    seen_registry = {str(row.get("exercise_id")) for row in provenance if isinstance(row, dict) and row.get("origin") == "registry"}
    for path, exercise in _exercises(plan):
        rp0 = exercise.get("registry_provenance") if isinstance(exercise.get("registry_provenance"), dict) else {}
        eid = exercise.get("exercise_id") or rp0.get("registry_id")
        if exercise.get("origin") == "registry" or exercise.get("registry_provenance"):
            rp = exercise.get("registry_provenance") if isinstance(exercise.get("registry_provenance"), dict) else {}
            bad = (not isinstance(eid, str) or not _ID_LIKE.match(eid)
                   or (rp and str(rp.get("registry_id")) != str(eid))
                   or (registry_ids is not None and str(eid) not in registry_ids)
                   or (seen_registry and str(eid) not in seen_registry))
            if bad:
                verdicts.append(verdict("W-01", BLOCK, evidence=[path, f"exercise_id={eid}"], detail="registry exercise id is not a registry row this job saw",
                                        first_bad_state="plan.phases exercise with an unknown registry identity",
                                        owner="app/features/plan_generation/application/candidate_pipeline.py",
                                        hypothesis="an authored or re-admitted exercise carries a registry id the registry never offered", signature="unknown_registry_id"))
        elif eid not in (None, "") and registry_ids is not None and str(eid) in registry_ids:
            verdicts.append(verdict("W-01", ATTENTION, evidence=[path], detail="a registry id on an exercise not marked registry-origin",
                                    first_bad_state="exercise origin disagrees with its identity", owner="app/features/plan_generation/application/candidate_pipeline.py",
                                    hypothesis="origin label lost after admission", signature="origin_mismatch"))

    # W-02 evidence identities
    plan_only = {k: v for k, v in plan.items() if k != "__meta"}
    from app.features.plan_generation.infrastructure.drug_label_source import is_label_evidence_id

    cited = {c for c in _cited_ids(plan_only, ("evidence_pmids", "pmids", "evidence_ids", "evidence_id")) if not is_label_evidence_id(c)}
    if evidence_ids is not None and cited:
        unknown = sorted(c for c in cited if c not in evidence_ids)
        if unknown:
            verdicts.append(verdict("W-02", BLOCK, evidence=[f"pmid={u}" for u in unknown], detail=f"{len(unknown)} cited evidence id(s) the job never retrieved",
                                    first_bad_state="a citation outside the retrieved evidence pack", owner="app/features/plan_generation/application/candidate_pipeline.py",
                                    hypothesis="the verifier's membership check missed a citation path, or the evidence ledger lost rows", signature="uncited_evidence"))

    # W-03 media binding
    bindings = safety.get("media_bindings") if isinstance(safety.get("media_bindings"), list) else []
    for row in bindings:
        if not isinstance(row, dict) or row.get("media_state") != "BOUND":
            continue
        path = str(row.get("claim_path") or "")
        exercise = _leaf(plan, path)
        rp = exercise.get("registry_provenance") if isinstance(exercise, dict) and isinstance(exercise.get("registry_provenance"), dict) else {}
        if not isinstance(exercise, dict) or str(exercise.get("exercise_id") or rp.get("registry_id")) != str(row.get("registry_id")) \
                or (rp.get("registry_content_sha256") and row.get("registry_content_sha256") and rp["registry_content_sha256"] != row["registry_content_sha256"]):
            verdicts.append(verdict("W-03", BLOCK, evidence=[path, f"registry_id={row.get('registry_id')}"], detail="a bound video does not belong to the exercise at its path",
                                    first_bad_state="media binding path/identity disagrees with the plan", owner="app/features/plan_generation/application/candidate_pipeline.py",
                                    hypothesis="the plan was renumbered after the binding was written", signature="binding_path_mismatch"))

    # W-04 medication preservation
    schedule = plan.get("medication_schedule") if isinstance(plan.get("medication_schedule"), list) else []
    scheduled = " ".join(str((row or {}).get("medication") or "") for row in schedule if isinstance(row, dict)).lower()
    # Suppressed only by a finding ABOUT this fact that discloses the omission (its
    # paths name the fact id), never by any finding text that happens to contain the
    # name (staging 2026-10-17: a label-lookup finding in English hid six omissions on
    # the en job while Uzbek tokens fired on the uz job; Fable F-08).
    finding_text = _finding_text(findings)
    disclosures = [row for row in findings if isinstance(row, dict)
                   and (str(row.get("kind") or "") in _MEDICATION_DISCLOSURE_KINDS or str(row.get("code") or "") in _MEDICATION_DISCLOSURE_CODES)]
    disclosed_ids = {str(p) for row in disclosures for p in (row.get("paths") or [])}
    disclosure_text = _finding_text(disclosures)
    for fact in _medication_facts(facts):
        names = [" ".join(str(n or "").split()).lower() for n in (fact.get("medicine_names") or []) if str(n or "").strip()]
        token = _first_drug_token(fact)
        candidates = names or ([token] if token else [])
        fact_id = str(fact.get("fact_id") or "")
        disclosed = fact_id in disclosed_ids or any(name in disclosure_text for name in candidates) or (token and token in disclosure_text)
        if candidates and not any(name in scheduled for name in candidates) and not disclosed:
            verdicts.append(verdict("W-04", ATTENTION, evidence=[f"case_facts[{fact.get('fact_id')}]"], detail="a current medication fact is neither scheduled nor named by a finding",
                                    first_bad_state="medication fact absent from the delivered plan", owner="app/features/plan_generation/application/llm_functions.py",
                                    hypothesis="the fact was dropped (quote rule) or the author omitted it without a disclosure", signature="medication_not_reflected"))

    # W-05 dropped facts referenced by needs must be disclosed
    closure = safety.get("need_closure") if isinstance(safety.get("need_closure"), Mapping) else {}
    for ref in closure.get("unknown_fact_refs") or []:
        if str(ref).lower() not in finding_text and not any(str(ref) in str(row.get("paths") or "") for row in findings if isinstance(row, dict)):
            verdicts.append(verdict("W-05", ATTENTION, evidence=[f"need_closure.unknown_fact_refs:{ref}"], detail="a need references a fact the plan no longer holds, with no finding naming it",
                                    first_bad_state="dangling fact reference after a fact drop", owner="app/features/plan_generation/application/candidate_pipeline.py",
                                    hypothesis="facts dropped for an invalid quotation left their needs unexplained", signature="dangling_fact_ref"))

    # W-06 localization of READY presentations
    completion = body.get("generation_completion") if isinstance(body.get("generation_completion"), Mapping) else {}
    states = completion.get("locale_states") if isinstance(completion.get("locale_states"), Mapping) else {}
    if presentations and master_texts:
        from app.features.plan_generation.infrastructure.language_check import expected_script, observed_script
        from app.features.plan_generation.application.numeric_equivalence import can_resolve_words, same_literal_numbers
        for lang in NON_ENGLISH:
            if states.get(lang) != "READY" or lang not in presentations:
                continue
            texts = presentations[lang]
            wrong_script, drift, wordable = [], [], []
            for path, english in master_texts.items():
                text = texts.get(path) if isinstance(texts, Mapping) else None
                if not isinstance(english, str) or not isinstance(text, str) or len(text.split()) < 4:
                    continue
                if text == english and observed_script(text) != expected_script(lang):
                    wrong_script.append(path)
                elif not same_literal_numbers(english, text, lang):
                    (drift if not can_resolve_words(english, text, lang) else wordable).append(path)
            if wrong_script:
                verdicts.append(verdict("W-06", BLOCK, evidence=[f"{lang}:{p}" for p in wrong_script], detail=f"{len(wrong_script)} English text(s) served unchanged in a READY {lang} presentation",
                                        first_bad_state=f"presentation {lang} READY with English prose", owner="app/features/plan_generation/application/plan_presentations.py",
                                        hypothesis="a path exempt from the script check carries prose", signature=f"english_in_{lang}"))
            if drift:
                verdicts.append(verdict("W-06", BLOCK, evidence=[f"{lang}:{p}" for p in drift], detail=f"{len(drift)} text(s) whose numbers differ from the English master",
                                        first_bad_state=f"presentation {lang} numeric drift", owner="app/features/plan_generation/application/numeric_equivalence.py",
                                        hypothesis="a translation changed a dose, count or degree", signature=f"number_drift_{lang}"))
            if wordable:
                # One side's literals are a subset of the other's: a number written as a word
                # ("twice" <-> "2 раза"), which the fidelity gate proved by the verifier's span
                # alignment before the view became READY. This literal re-read has no alignment
                # and asks, never blocks (staging 2026-10-17 15:11, job 853398da; Fable, item 5).
                verdicts.append(verdict("W-06", ATTENTION, evidence=[f"{lang}:{p}" for p in wordable], detail=f"{len(wordable)} READY text(s) whose literal numbers differ only by a number written as a word",
                                        first_bad_state=f"presentation {lang} literal subset", owner="app/features/plan_generation/application/numeric_equivalence.py",
                                        hypothesis="a number written as a word, aligned by the verifier", signature=f"number_words_{lang}"))
    unjudged = int(body.get("presentation_fidelity_unjudged_count") or 0)
    if unjudged and not any(isinstance(r, dict) and str(r.get("kind") or r.get("code") or "").lower() == "presentation_fidelity_unjudged" for r in findings):
        verdicts.append(verdict("W-06", ATTENTION, evidence=["presentation_fidelity_unjudged"], detail="translations the verifier never judged carry no finding",
                                first_bad_state="unjudged fidelity without disclosure", owner="app/features/plan_generation/application/candidate_pipeline.py",
                                hypothesis="verifier returned no fidelity rows and the finding was not emitted", signature="unjudged_without_finding"))

    # W-07 completion truth
    check = self_check(body)
    if not check.get("consistent", True):
        verdicts.append(verdict("W-07", BLOCK, evidence=[v.get("invariant", "") for v in check.get("violations", [])], detail="the served body's projections disagree",
                                first_bad_state=str((check.get("violations") or [{}])[0].get("invariant") or "self_check"), owner="app/features/plan_generation/application/job_truth.py",
                                hypothesis="two readers of the same record computed different states", signature="self_check"))

    # W-08 claim provenance
    fact_ids = {str(f.get("fact_id")) for f in facts if isinstance(f, dict) and f.get("fact_id")}
    for index, row in enumerate(plan.get("claim_provenance") or []):
        if not isinstance(row, dict):
            continue
        missing_facts = [f for f in (row.get("patient_fact_ids") or []) if str(f) not in fact_ids]
        missing_evidence = [e for e in (row.get("evidence_pmids") or []) if evidence_ids is not None and not is_label_evidence_id(str(e)) and str(e) not in evidence_ids]
        if missing_facts or missing_evidence:
            verdicts.append(verdict("W-08", BLOCK, evidence=[f"claim_provenance.{index}", *[f"fact={f}" for f in missing_facts], *[f"pmid={e}" for e in missing_evidence]],
                                    detail="a claim is grounded on an id the job does not hold", first_bad_state="claim provenance names an unknown id",
                                    owner="app/features/plan_generation/application/candidate_pipeline.py", hypothesis="fact drop or evidence loss after grounding", signature="unknown_grounding_id"))

    # W-10 call accounting
    never_sent = {str(o) for o in never_sent_outcomes}
    # Every ledger row, never-sent ones included: W-14b judges a stage that never ran
    # (Fable, 2026-10-17: the filtered list below hid the refused author calls of jobs
    # bfeaf29f and 5aa1d9d1 from the check written for them).
    every_row = [dict(r) for r in ledger_rows if isinstance(r, Mapping)]
    rows = [r for r in every_row if str(r.get("outcome")) not in never_sent]
    completed = [r for r in rows if str(r.get("outcome")) == "completed"]
    if physical_call_cap is not None and len(rows) > physical_call_cap:
        verdicts.append(verdict("W-10", BLOCK, evidence=[f"ledger_rows={len(rows)}", f"cap={physical_call_cap}"], detail="more physical requests than the job's cap",
                                first_bad_state="a reservation above the cap", owner="app/features/plan_generation/application/call_ledger.py", hypothesis="a cap bypass or a retry outside the ledger", signature="over_cap"))
    seen_sha: dict[str, int] = {}
    for r in completed:
        sha = str(r.get("prompt_sha") or "")
        if sha:
            seen_sha[sha] = seen_sha.get(sha, 0) + 1
    duplicates = [sha for sha, n in seen_sha.items() if n > 1]
    if duplicates:
        verdicts.append(verdict("W-10", ATTENTION, evidence=[f"prompt_sha={s[:12]}" for s in duplicates], detail="the same request completed more than once",
                                first_bad_state="duplicate completed call", owner="app/features/plan_generation/infrastructure/call_recorder.py", hypothesis="a retry re-bought a completed answer", signature="duplicate_call"))
    usage = body.get("stage_usage") if isinstance(body.get("stage_usage"), Mapping) else {}
    booked = sum(int((v or {}).get("physical_calls") or 0) for v in usage.values() if isinstance(v, Mapping))
    if rows and booked and booked != len(rows):
        verdicts.append(verdict("W-10", ATTENTION, evidence=[f"stage_usage.physical_calls={booked}", f"ledger_rows={len(rows)}"], detail="stage usage and the ledger count differ",
                                first_bad_state="usage/ledger disagreement", owner="app/features/plan_generation/application/generation_condition.py", hypothesis="a usage row lost to an outage", signature="usage_ledger_mismatch"))

    # W-14 stage-output truth: a paid call that produced no answer text on a job that
    # delivered no plan (staging 2026-10-17: four author timeouts, release CLEAR ×4;
    # Fable F-09). The signature groups every job of one (model, effort) under one issue.
    if not plan.get("phases"):
        for row in rows:
            if str(row.get("outcome")) in ("timeout", "aborted", "failed") and str(row.get("stage") or "").startswith("author") \
                    and not (row.get("stream_output_chars") or 0):
                verdicts.append(verdict("W-14", ATTENTION, evidence=[f"ledger.id={row.get('id')}", f"stage={row.get('stage')}", f"outcome={row.get('outcome')}",
                                                                      f"deadline_s={row.get('deadline_s')}", f"first_delta_ms={row.get('stream_first_delta_ms')}", f"usage_basis={row.get('usage_basis')}"],
                                        detail="a paid author call emitted no answer text before it ended, and the job delivered no plan",
                                        first_bad_state="author stage ended with zero output chars", owner="app/features/plan_generation/application/candidate_budget.py",
                                        hypothesis="the effort, model or deadline contract cannot produce a first token in the stage window",
                                        signature=f"author_no_output:{row.get('model')}:{row.get('reasoning_effort')}"))
        for row in every_row:
            outcome, stage = str(row.get("outcome")), str(row.get("stage") or "")
            if outcome in _NOT_RUN_OUTCOMES and (stage.startswith("author") or stage.startswith("verify")):
                verdicts.append(verdict("W-14", ATTENTION, evidence=[f"ledger.id={row.get('id')}", f"stage={stage}", f"outcome={outcome}", f"error_class={row.get('error_class')}"],
                                        detail="a paid-path stage did not run or was rejected before generating, and the job delivered no plan",
                                        first_bad_state=f"{stage} ended {outcome} without a provider answer",
                                        owner=_NOT_RUN_OWNERS.get(outcome, "app/features/plan_generation/infrastructure/call_recorder.py"),
                                        hypothesis=_NOT_RUN_HYPOTHESES.get(outcome, "see the ledger row's error class"),
                                        signature=f"stage_not_run:{stage.split('_')[0]}:{outcome}:{row.get('error_class') or '-'}"))

    # W-11 timing truth
    timing = body.get("timing") if isinstance(body.get("timing"), Mapping) else {}
    e2e, objective = timing.get("end_to_end_seconds"), timing.get("slo_objective_seconds")
    if isinstance(e2e, (int, float)) and isinstance(objective, (int, float)):
        if e2e > objective:
            verdicts.append(verdict("W-11", ATTENTION, evidence=[f"end_to_end={e2e}", f"objective={objective}"], detail="the generation missed its performance objective",
                                    first_bad_state="end_to_end_seconds above slo_objective_seconds", owner="app/features/plan_generation/application/dispatch_budget.py",
                                    hypothesis="a stage ran to its deadline; see W-14 and the ledger", signature="slo_missed"))
        if timing.get("slo_exceeded") is not (e2e > objective):
            verdicts.append(verdict("W-11", BLOCK, evidence=["timing.slo_exceeded", f"end_to_end={e2e}"], detail="slo_exceeded disagrees with the measured time",
                                    first_bad_state="timing contract contradiction", owner="app/features/plan_generation/application/generation_timing.py", hypothesis="a clock origin changed", signature="slo_flag"))
        complete = body.get("outcome") == "completed_four_language"
        four = timing.get("four_language_slo_met")
        if four is None:
            if complete:
                verdicts.append(verdict("W-11", ATTENTION, evidence=["timing.four_language_slo_met", *[str(i) for i in (timing.get("timing_issues") or [])][:5]], detail="a completed job states no four-language SLO verdict (timing issues recorded)",
                                        first_bad_state="timing verdict withheld", owner="app/features/plan_generation/application/generation_timing.py", hypothesis="an event timestamp the timing contract could not order", signature="four_lang_unstated"))
        elif four is not (complete and e2e <= objective):
            verdicts.append(verdict("W-11", BLOCK, evidence=["timing.four_language_slo_met", f"outcome={body.get('outcome')}"], detail="four_language_slo_met disagrees with outcome and time",
                                    first_bad_state="timing contract contradiction", owner="app/features/plan_generation/application/generation_timing.py", hypothesis="outcome and timing computed from different records", signature="four_lang_flag"))

    # W-12 vendor truth
    selection = body.get("provider_selection") if isinstance(body.get("provider_selection"), Mapping) else None
    # The decision is recorded per attempt (provider_selection.py); the ledger holds every
    # attempt's rows, so only the latest attempt's vendors are judged against it.
    attempts = [int(r.get("attempt_no") or 0) for r in rows]
    latest_attempt = max(attempts) if attempts else 0
    vendors = {str(r.get("provider")) for r in rows if r.get("provider") and int(r.get("attempt_no") or 0) == latest_attempt}
    if rows and selection is None:
        verdicts.append(verdict("W-12", ATTENTION, evidence=[f"ledger_vendors={sorted(vendors)}"], detail="requests were sent but no vendor decision is recorded on the job",
                                first_bad_state="provider_selected event missing", owner="app/features/plan_generation/jobs/worker.py", hypothesis="the record write was fenced out or failed (logged)", signature="vendor_unrecorded"))
    elif selection and vendors and vendors != {str(selection.get("effective"))}:
        verdicts.append(verdict("W-12", BLOCK, evidence=[f"ledger_vendors={sorted(vendors)}", f"effective={selection.get('effective')}"], detail="the ledger's vendor is not the recorded decision",
                                first_bad_state="vendor decision contradicts the ledger", owner="app/features/plan_generation/infrastructure/provider_selection.py", hypothesis="a fallback leg ran after the decision", signature="vendor_mismatch"))

    # W-13 worker events (INFO)
    kinds = [str(e.get("event_type")) for e in events if isinstance(e, Mapping)]
    claims = kinds.count("claimed")
    if claims > 1 or any(k in ("waiting_for_ai_service", "resumed", "restart") for k in kinds):
        verdicts.append(verdict("W-13", INFO, evidence=[f"claimed={claims}", *sorted({k for k in kinds if k in ('waiting_for_ai_service', 'resumed', 'restart')})],
                                detail="the job was claimed more than once or waited for the service", first_bad_state="first re-claim", owner="app/features/plan_generation/jobs/worker.py",
                                hypothesis="a timeout, outage or displacement; see the events", signature="reclaimed"))

    blocking = [v for v in verdicts if v["severity"] == BLOCK]
    return {"contract_version": CONTRACT_VERSION, "audited_at": datetime.now(timezone.utc).isoformat(),
            "job_id": body.get("job_id"), "outcome": body.get("outcome"), "status": body.get("status"),
            "engine_commit": body.get("engine_commit"), "image_id": body.get("image_id"),
            "verdicts": verdicts, "blocking": len(blocking), "attention": sum(v["severity"] == ATTENTION for v in verdicts),
            "issue_keys": sorted({v["issue_key"] for v in verdicts}), "release": "BLOCK" if blocking else "CLEAR"}
