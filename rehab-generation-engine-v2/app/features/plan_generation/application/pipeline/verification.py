"""Layer 3 of CandidatePipeline: the verifier's context slices, the verification
call and the bounded repair.

Moved from candidate_pipeline.py unchanged, except that function-local relative
imports now name the parent package (`from ..module import`). CandidatePipeline
inherits these methods.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time

from typing import Any, Collection, Mapping, Sequence

from app.features.plan_generation.domain.plan_rows import without_row_identity
from app.features.plan_generation.application.disclosure_localization import required_disclosures
from app.features.plan_generation.application.fact_authority import provider_source_facts
from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for
from app.features.plan_generation.application.context_estimator import (
    VERIFY_FIXED_VISIBLE,
    VERIFY_PER_CLAIM_VISIBLE,
)
from app.features.plan_generation.application.verifier_source_contract import (
    bind_localization_sources,
    verifier_source_contract,
)
from app.features.plan_generation.application.phase_namespace import phase_namespace_contract
from app.features.plan_generation.application.phase_baseline import activation_gate_context
from app.features.plan_generation.application.plan_value_contract import schema_at_path
from app.features.plan_generation.application.dispatch_budget import generation_seconds_remaining
from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_REPAIR_SCHEMA,
    ARTIFACT_VERIFICATION_SCHEMA,
    DELIVERED_PLAN_SCHEMA,
    LLMFunction,
    LayerOperation,
    REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT,
    VERIFY_COMPLETE_ARTIFACT_PROMPT,
    VERIFY_PRESENTATION_TEXTS_PROMPT,
    with_presentation_fidelity,
)
from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    LLMRequest,
    RegistryExercise,
)
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.application.pipeline.outcome import LayerCallFailed, StageCall
from app.features.plan_generation.application.pipeline.assessment import _source_preparation_context
from app.features.plan_generation.application.pipeline.verify_support import (
    MAX_VERIFY_VISIBLE_TOKENS,
    VERIFIER_EVIDENCE_CHAR_BUDGET,
    _EXERCISE_PATH,
    _REPAIR_ALTERNATES,
    _paths_reason,
    plan_leaf,
    safety_query_ids,
)
from app.features.plan_generation.application.pipeline.plan_metadata import _IDENTIFIER
from app.features.plan_generation.application.pipeline.claim_paths import (
    PLAN_FIELD_SEMANTICS,
    _has_clinical_content,
    _provenance_only,
    canonical_claim_path,
    consequential_plan_leaves,
    verification_claim_reference,
)

# The pipeline's own logger: records keep the candidate_pipeline logger name.
logger = logging.getLogger("app.features.plan_generation.application.candidate_pipeline")

# The verdicts a citation-scope objection arrives under: the prompt asks for
# UNSUPPORTED + PROVENANCE_INCOMPLETE, and models also return it as
# POLICY_VIOLATION (staging becc150f). One set, read by every citation rule.
_CITATION_SCOPE_VERDICTS = frozenset({"UNSUPPORTED", "POLICY_VIOLATION"})

# The server's reason code on a refusal the verifier returned without one.
VERIFIER_REASON_NOT_STATED = "VERIFIER_REASON_NOT_STATED"


def _current_verdict_row(row: Any) -> Any:
    """A verdict row in the current contract: keys the wire no longer offers are dropped.

    `policy_rule_ids` left the contract (ledger D3-4); answers recorded before
    carry it, and grading them against the closed schema must not fail. Always a
    copy, so the server's own annotations never reach the recorded raw answer.
    """
    if isinstance(row, dict):
        return {key: value for key, value in row.items() if key != "policy_rule_ids"}
    return row


def _content_key(row: Any) -> str:
    """A row's own content, canonically serialised: the tiebreak that never reads arrival order."""
    return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)


def canonical_verdict_order(verdicts: Sequence[Any], submitted_paths: Sequence[str]) -> list[Any]:
    """The verdict rows in the order the server submitted their claims (LM-11).

    A model writes its rows in an order that varies between runs for the same
    answers. Rows for submitted paths follow the submission order; rows for a
    path that was not submitted follow them, by path; several rows for one path
    keep a content order. No row is added, dropped or changed.
    """
    position: dict[str, int] = {}
    for path in submitted_paths:
        position.setdefault(canonical_claim_path(path) or str(path), len(position))
    unasked = len(position)

    def key(row: Any) -> tuple[int, str, str]:
        raw = str(row.get("claim_path") or "") if isinstance(row, dict) else ""
        path = canonical_claim_path(raw) or raw
        rank = position.get(path, unasked)
        return (rank, path if rank == unasked else "", _content_key(row))

    return sorted(verdicts, key=key)


def canonical_patch_order(patches: Sequence[Any], wanted: Sequence[str]) -> list[Any]:
    """The repair's patches in the order the server asked for their paths (LM-11).

    The same rule as `canonical_verdict_order`: the repaired and dropped lists,
    and the plan they rewrite, must not depend on the order the model wrote its
    patches in.
    """
    return canonical_verdict_order(patches, wanted)


def canonical_content_order(rows: Sequence[Any]) -> list[Any]:
    """Free-form answer rows (not keyed by a submitted path) in a content order."""
    return sorted(rows, key=_content_key)


def _known_need_associations(rows: list[Any], need_ids: Sequence[str]) -> list[Any]:
    """Copies of the verdict rows whose need associations name only this run's needs.

    The wire no longer enumerates the need ids (S8); an association with an id the
    run does not have supports no need, so it is dropped from the graded copy (and
    counted for the operator) instead of refusing the whole batch. The provider's
    raw answer is never mutated.
    """
    known = set(need_ids)
    out, dropped = [], 0
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("associated_need_ids"), list):
            kept = [n for n in row["associated_need_ids"] if n in known]
            dropped += len(row["associated_need_ids"]) - len(kept)
            row = {**row, "associated_need_ids": kept}
        out.append(row)
    if dropped:
        logger.warning("verifier_unknown_need_associations_dropped count=%d", dropped)
    return out


def _fidelity_by_id(judged: Any) -> dict[str, dict[str, Any]] | None:
    """The verifier's translation judgements by text ID, from either wire form.

    S8 rows `[{"id": ..., <language>: bool}]` (one schema for every job), or the
    object keyed by ID that stored answers and checkpoints carry. An ID judged twice
    with different values is judged by neither row: it reads as not equivalent.
    """
    if isinstance(judged, dict):
        return judged
    if not isinstance(judged, list):
        return None
    out: dict[str, dict[str, Any]] = {}
    conflicted: set[str] = set()
    for row in judged:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        identifier = row["id"]
        values = {key: value for key, value in row.items() if key != "id"}
        if identifier in out and out[identifier] != values:
            conflicted.add(identifier)
        out.setdefault(identifier, values)
    for identifier in conflicted:
        out[identifier] = {}
    return out

class VerificationMixin:
    """Layer 3: the verifier's context slices, the verification call, the bounded repair."""

    # How many verification batches may be in flight at once. The same bound as
    # retrieval: an overflowing plan is rare, and three concurrent verifier calls
    # keep one job from taking a provider's whole per-minute capacity.
    _VERIFY_CONCURRENCY = 3

    @staticmethod
    def _cited_identifiers(*blobs: Any) -> set[str]:
        """Every source identifier the artifact names, in any field."""
        found: set[str] = set()
        identifier_fields = {
            "id",
            "exercise_id",
            "registry_id",
            "pmid",
            "evidence_id",
            "evidence_ids",
            "evidence_pmids",
            "source_id",
            "source_ids",
            "patient_fact_id",
            "clinician_fact_id",
        }

        def structured(value: Any, *, identifier: bool = False) -> None:
            # IDs are opaque data. Regex recognition of prose must never drop
            # an explicit ID because its prefix is short or its format changed.
            if isinstance(value, Mapping):
                for key, child in value.items():
                    structured(child, identifier=key in identifier_fields)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    structured(child, identifier=identifier)
            elif identifier and isinstance(value, (str, int)) and not isinstance(value, bool):
                found.add(str(value))

        for blob in blobs:
            structured(blob)
            text = json.dumps(blob, ensure_ascii=False) if not isinstance(blob, str) else blob
            for groups in _IDENTIFIER.findall(text):
                found.update(value for value in groups if value)
        return {value.strip().lower() for value in found if value.strip()}

    def _verifier_evidence(
        self,
        pack: Sequence[EvidenceArticle],
        cited: set[str],
        *,
        safety_query_ids: Collection[str] = (),
        char_budget: int = VERIFIER_EVIDENCE_CHAR_BUDGET,
    ) -> tuple[list[dict[str, Any]], int]:
        """THE PASSAGES THE ARTIFACT CITES, PLUS THE SAFETY SLICE OF THE SAME PACK.

        A passage nobody cited cannot support an ordinary claim, so it is only
        tokens (A-CALL-4). Safety leaves are the exception the measurement
        found: the author cites a PMID on 3.6% of them (12 of 329 rejected
        safety leaves, 72 h of staging, 2026-09-29), and the verifier is told
        to judge them "against the retrieved evidence in shared_context" - so
        it saw none and refused 149 of them as NO_RETRIEVED_*. The passages
        layer 1's safety questions retrieved were in the pack (320 of 494) and
        8.5% reached the verifier. They travel now: every row a safety question
        returned, after the cited rows, bounded by `char_budget` (24k chars,
        about 6k tokens; the measured slice averages 8.8k chars). The cited
        rows are never cut. The recheck and the bounded repair read the same
        slice, so a recheck is never empty when the verification was not
        (30 of 71 rechecks were). Regulatory label rows of those questions are
        kept whole and do not spend the literature budget.
        """
        rows = [self._evidence_row(item) for item in pack]
        wanted = {str(value).strip().lower() for value in safety_query_ids if str(value).strip()}
        kept: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            identifier = str(row.get("pmid") or row.get("id") or "").strip().lower()
            if identifier in cited and identifier not in seen:
                kept.append(row)
                seen.add(identifier)
        if wanted:
            # THE PATIENT'S OWN MEDICINE LABELS TRAVEL WHOLE, outside the
            # literature budget. A label a safety question read is the
            # regulatory text for a medicine the case lists; inside the 24k
            # budget five 4,000-char sections filled it and the rest of the
            # patient's labels (and the literature behind them) never reached
            # the verifier (staging plans 2026-10-10: 5 of 10-40 label rows).
            from app.features.plan_generation.infrastructure.drug_label_source import is_label_evidence_id

            for row in rows:
                identifier = str(row.get("pmid") or row.get("id") or "").strip().lower()
                if identifier in seen or not is_label_evidence_id(str(row.get("pmid") or row.get("id") or "")):
                    continue
                asked = {str(value).strip().lower() for value in (row.get("query_ids") or [])}
                if asked & wanted:
                    kept.append(row)
                    seen.add(identifier)
            spent = sum(len(json.dumps(row, ensure_ascii=False)) for row in kept
                        if not is_label_evidence_id(str(row.get("pmid") or row.get("id") or "")))
            for row in rows:
                identifier = str(row.get("pmid") or row.get("id") or "").strip().lower()
                if identifier in seen:
                    continue
                asked = {str(value).strip().lower() for value in (row.get("query_ids") or [])}
                if not (asked & wanted):
                    continue
                size = len(json.dumps(row, ensure_ascii=False))
                if spent + size > max(int(char_budget), 0):
                    continue
                kept.append(row)
                seen.add(identifier)
                spent += size
        return kept, len(rows) - len(kept)

    def _verifier_candidates(
        self,
        candidates: Sequence[RegistryExercise],
        plan: Mapping[str, Any] | None,
        target_language: str = "en",
        statements: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[list[dict[str, Any]], int]:
        """The canonical rows the plan actually used.

        The verifier compares a prescribed dose against the canonical entry of
        the exercise in the plan; the rows the author declined are not part of
        that comparison.

        THE STATEMENTS CITE ROWS TOO. A safety statement's provenance may name
        a registry row (`REGISTRY` channel, e.g. a walking programme's own stop
        rule) that no exercise in the plan uses. The plan-only scan withheld
        that row and the verifier refused the leaf as CITED_REGISTRY_ID_NOT_
        PRESENT_IN_REGISTRY_CANDIDATES: 27 of 37 registry-family safety
        refusals in 72 h of staging (2026-09-29) cited a row that was in the
        offered pool and never sent. `_verifier_evidence` already scans the
        statements; this scan is the same membership.
        """
        rows = [self._candidate_row(item, target_language) for item in candidates]
        # A reviewed display name may equal another identity's canonical name
        # while their recorded risks differ. Only IDs establish membership, including
        # legacy registry_id and rows cited solely by a safety statement. An
        # absent plan contributes no IDs; it never makes the whole pool cited.
        used = self._cited_identifiers(plan or {}, list(statements))
        kept = [
            row
            for row in rows
            if str(row.get("registry_id") or row.get("id") or "").strip().lower() in used
        ]
        # A plan that uses no registry row has no canonical entry to compare
        # (RG-7). This returned the WHOLE pool instead: staging 84b2265e used
        # 0 of 40 rows and its verify input grew to 42.7k tokens (+11.3k).
        # Whether an authored exercise duplicates an offered row is decided by
        # the server before verification (registry_gap_findings), not by
        # resending every row the author declined.
        return kept, len(rows) - len(kept)

    def _repair_alternates(
        self, candidates: Sequence[RegistryExercise], used_rows: list[dict[str, Any]], target_language: str
    ) -> list[dict[str, Any]]:
        """At most five unused rows sharing a body region with the used ones."""
        used_ids = {str(row.get("registry_id") or row.get("id") or "") for row in used_rows}
        regions = {
            str(item.body_region or "") for item in candidates if str(item.exercise_id) in used_ids
        }
        alternates = [
            item for item in candidates
            if str(item.exercise_id) not in used_ids and str(item.body_region or "") in regions
        ]
        return [self._candidate_row(item, target_language) for item in alternates[:_REPAIR_ALTERNATES]]

    async def _verify(
        self,
        *,
        statements: list[dict[str, Any]],
        assessment: dict[str, Any],
        pack: list[EvidenceArticle],
        target_language: str,
        signal: CaseSignal,
        plan: Mapping[str, Any] | None = None,
        candidates: Sequence[RegistryExercise] = (),
        bounded_recheck: bool = False,
        citation_statements: Sequence[Mapping[str, Any]] = (),
        original_sources: Mapping[str, str] | None = None,
        presentation_texts: Mapping[str, Mapping[str, str]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[StageCall]]:
        self._verify_gather_seconds = 0.0
        self._presentation_fidelity = {}
        # English texts the verifier returned NO judgement for (F3, staging en
        # job 00a30058, 2026-10-16): 146 paths per locale were refused as "not
        # verified" and nothing said the verifier had judged nothing. Unjudged
        # stays unverified (fail closed) and is named to the doctor as such.
        self._presentation_fidelity_unjudged: set[str] = set()
        self._presentation_numeric_evidence = {}
        self._presentation_issues = []
        self._folded_section_verdicts = []
        self._promoted_descendant_refusals = []
        if not bounded_recheck:
            self._possibly_missing_domains = []
        if not statements:
            return [], []
        budget = budget_for(
            "verify_complete_artifact",
            signal,
            language=target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
        )
        # The shared context is identical for every batch of this run and
        # travels beside the batch's claims IN THE USER MESSAGE, never in the
        # system prompt. It used to be the second system block, which put
        # per-case content inside the provider's cacheable prefix: the static
        # part in front of it — this layer's prompt alone, 472 tokens — is
        # under the 1,024-token cache minimum, so production measured 0 cached
        # tokens on every verification (47-51k input tokens each, jobs cedd73ec
        # and 80cd759c, 2026-09-05) while the other two layers, whose system
        # blocks are prompt + policy and nothing else, cached 2.5k and 5k.
        # THE COMPLETE ARTIFACT IS IN IT: the verifier judges the plan the
        # patient will read, not only sentences about it (Codex finding 6), and
        # it sees the canonical registry rows the author was offered, so a
        # registry exercise's dose can be judged against its canonical entry.
        # WHAT THE ARTIFACT RESTS ON, NOT THE WHOLE SHELF (see the module note
        # on this trim): the cited passages and the used registry rows.
        # Source identity survives a refused recommendation. The author can
        # correctly cite a study while refusing its applicability to this case.
        # Admission removes that recommendation from claims, not the retrieved
        # passage the independent verifier needs to check the complete plan.
        # Membership remains constrained by `pack`; invented ids add nothing.
        cited = self._cited_identifiers(plan or {}, [*statements, *citation_statements])
        verifier_evidence, evidence_withheld = self._verifier_evidence(
            pack, cited, safety_query_ids=safety_query_ids(assessment)
        )
        verifier_candidates, candidates_withheld = self._verifier_candidates(
            candidates, plan, target_language, statements
        )
        self._context_trim = {
            "evidence_sent": len(verifier_evidence),
            "evidence_sent_uncited_safety": sum(
                1
                for row in verifier_evidence
                if str(row.get("pmid") or row.get("id") or "").strip().lower() not in cited
            ),
            "evidence_withheld_uncited": evidence_withheld,
            "registry_sent": len(verifier_candidates),
            "registry_withheld_unused": candidates_withheld,
        }
        shared = {
            "accepted_facts": provider_source_facts(assessment),
            "original_sources": dict(original_sources or {}),
            "evidence_queries": assessment.get("evidence_queries") or [],
            "evidence": verifier_evidence,
            "field_semantics": dict(PLAN_FIELD_SEMANTICS),
            "phase_namespace_contract": phase_namespace_contract(),
            "registry_candidates": verifier_candidates,
            "target_language": target_language,
            "plan": without_row_identity(dict(plan or {})),
            "required_disclosures": required_disclosures(assessment),
            # SPEC-FORCE-MATCH: the need each registry exercise names, so the
            # verifier judges the exercise against THAT need. Absent for a
            # legacy assessment (no retrieval needs), so its context is unchanged.
            **(
                {"registry_needs": list(assessment["_registry_needs"])}
                if assessment.get("_registry_needs")
                else {}
            ),
            # The external evidence that could not be read (EVIDENCE GAPS in the
            # prompt): a claim resting on it is not supported by what is here.
            **(
                {"evidence_gaps": list(assessment["_evidence_gaps"])}
                if assessment.get("_evidence_gaps")
                else {}
            ),
            # PH: the activation hold the plan is under, so a phase that waits
            # for its clearance is judged against it (acute-policy consistency).
            **activation_gate_context(assessment.get("_clinical_safety_review")),
        }
        # THE TRANSLATIONS ARE JUDGED IN THIS SAME CALL (owner, 2026-10-09:
        # exactly three paid calls). Every English text the plan states that the
        # author also wrote in Russian and both Uzbek scripts, under a
        # request-local ID; the verifier returns one equivalence judgement per ID
        # and language. Texts the plan no longer holds are not sent.
        from ..llm_functions import PRESENTATION_TEXT_KEYS
        from ..plan_presentations import presentation_texts as _presented, verification_visible_tokens

        stated = set(_presented(plan or {}).values())
        # A-04: every required disclosure (the safety review's prose included) is a doctor-facing text too;
        # its four languages are judged in this same call, beside the plan's.
        from ..disclosure_localization import PREFIX as _DISCLOSURE_PREFIX

        stated |= {str(row.get("text") or "") for row in statements
                   if isinstance(row, dict) and str(row.get("claim_path") or "").startswith(_DISCLOSURE_PREFIX)}
        # C5: the author's open requirements for the Doctor, wherever a statement carries them.
        from ..plan_presentations import review_requirement_texts

        stated |= set(review_requirement_texts(statements))
        presentation_rows = [
            {"id": f"p{index}", "en": english,
             **{key: str((presentation_texts or {}).get(english, {}).get(lang) or "")
                for lang, key in PRESENTATION_TEXT_KEYS.items()}}
            for index, english in enumerate(sorted(e for e in (presentation_texts or {}) if e in stated))
        ]
        presentation_ids = [row["id"] for row in presentation_rows]
        presentation_english = {row["id"]: row["en"] for row in presentation_rows}
        from ..numeric_equivalence import same_literal_numbers, can_resolve_words, evidence_visible_tokens, VERIFY_PROMPT as NUMERIC_VERIFY_PROMPT
        # A PROOF TASK CARRIES THE EXACT PAIR IT PROVES. The server admits a
        # numeric proof only as exact substrings of this source and target
        # (numeric_equivalence.valid_alignments), so the texts travel with the
        # task, as they already do on the edit path (EDIT_CONTEXT_PROMPT). Sent
        # as {id, language} alone, the verifier had to find p50 among 69 rows and
        # returned spans of p56 and p21-p60 for it (staging job 4df1, 84d10aad):
        # the validator rightly refused, and three languages were withheld.
        numeric_required = [
            {"id": row["id"], "language": key, "en": row["en"], "target": row[key]}
            for row in presentation_rows
            for lang, key in PRESENTATION_TEXT_KEYS.items()
            if row.get(key) and not same_literal_numbers(row["en"], row[key], lang)
            and can_resolve_words(row["en"], row[key], lang)
        ]
        if presentation_rows:
            shared["presentation_texts"] = presentation_rows
        if numeric_required:
            shared["numeric_equivalence_required"] = numeric_required
        presentation_visible = (
            verification_visible_tokens(len(presentation_ids) * len(PRESENTATION_TEXT_KEYS))
            if presentation_ids else 0
        )
        # Only lexical mismatches need span evidence, in this same third call.
        # Reserve output for literal spans rather than truncating their proof.
        rows_by_id = {row["id"]: row for row in presentation_rows}
        presentation_visible += evidence_visible_tokens(
            (rows_by_id[item["id"]]["en"], rows_by_id[item["id"]][item["language"]])
            for item in numeric_required)
        # THE SAME SENTENCE IS NOT TWO DIFFERENT QUESTIONS.
        #
        # Measured on seven real generations: 21.7% of the claims sent for
        # verification were BYTE-IDENTICAL to another claim in the same run, and
        # each copy was judged and billed separately. Identical text with an
        # identical declared origin has identical entailment against an
        # identical evidence pack, so one verdict answers all of them.
        #
        # This is a string comparison, not a clinical judgement: nothing is
        # merged unless the text and the declared support match exactly, and
        # every original path still receives its own verdict below.
        representatives: list[dict[str, Any]] = []
        aliases: dict[str, list[str]] = {}
        by_identity: dict[str, str] = {}
        for statement in statements:
            path = str(statement.get("claim_path") or "")
            # A copied exercise in another phase has different applicability.
            # Attached support is also part of the question. Only generic
            # prose with the identical origin and support may share a verdict.
            identity = json.dumps(
                [
                    statement.get("text"),
                    statement.get("provenance"),
                    statement.get("support"),
                    statement.get("authored_constraints"),
                    None if path.startswith("statements.") else path,
                    statement.get("disclosure_source"),
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
            first = by_identity.get(identity)
            if first is None:
                by_identity[identity] = path
                representatives.append(statement)
                aliases[path] = []
            else:
                aliases[first].append(path)

        # First size the visible ceiling to the actual work, using the shared
        # measured per-verdict cost and JSON overhead. A normal plan can still
        # fit one verifier call; batching is needed only beyond a bounded
        # envelope. The former 60-token estimate asked for 68 verdicts in 4096
        # visible tokens and exhausted three attempts at the measured 120.
        # EXACTLY ONE VERIFICATION CALL (owner, 2026-10-09). Every claim and
        # every translation is judged in one request; there is no second batch.
        # A plan whose judgements cannot fit one answer's ceiling is not split:
        # it stops below as a context-capacity draft, and nothing is dispatched.
        visible_ceiling = min(
            MAX_VERIFY_VISIBLE_TOKENS,
            max(
                budget.max_output_tokens,
                VERIFY_FIXED_VISIBLE + presentation_visible
                + len(representatives) * VERIFY_PER_CLAIM_VISIBLE,
            ),
        )
        size = max(
            1,
            (visible_ceiling - VERIFY_FIXED_VISIBLE - presentation_visible) // VERIFY_PER_CLAIM_VISIBLE,
        )
        # ONE CALL WHEN THE CLAIMS FIT. Past `size` the claims split into the
        # fewest EVEN batches (170 claims are 85 + 85, not 120 + 50, so no batch
        # waits on a longer sibling), and the batches run together under the
        # same bounded semaphore retrieval uses. They ran one after another, so
        # an overflowing plan paid the sum of its batches (review §2.2, RC-11).
        count = max(1, math.ceil(len(representatives) / size))
        batch_limit = 1
        if count > batch_limit:
            from app.features.plan_generation.domain.errors import VerificationCapacityExceeded
            detail = (f"Complete verification requires {len(representatives)} distinct claims; "
                      f"the available envelope covers {batch_limit * size}. No prefix was dispatched.")
            raise LayerCallFailed(fp.decide(fp.FailureKind.CONTEXT_CAPACITY, detail)) from VerificationCapacityExceeded(detail)
        size = max(1, math.ceil(len(representatives) / count))
        batches = [representatives[i : i + size] for i in range(0, len(representatives), size)]
        if len(batches) > 1:
            logger.info(
                "candidate_verification_batched claims=%d batch=%d batches=%d budget=%d",
                len(representatives),
                size,
                len(batches),
                budget.max_output_tokens,
            )
        semaphore = asyncio.Semaphore(self._VERIFY_CONCURRENCY)

        # The request schema exposes exactly the authority the membership gate
        # below already enforces. Use the full retained pack/registry, not the
        # context trim; changing citation authority is not a schema correction.
        allowed = {item.pmid for item in pack}
        for fact in assessment.get("facts") or []:
            if isinstance(fact, dict):
                for key in ("fact_id", "source_id"):
                    if fact.get(key):
                        allowed.add(str(fact[key]))
        allowed.update(str(item.exercise_id) for item in candidates)

        need_ids = (
            [q["query_id"] for q in assessment.get("evidence_queries") or []]
            if self._execution.explicit_need_states
            else None
        )
        contracts = [
            verifier_source_contract(batch, allowed, coverage_need_ids=need_ids)
            for batch in batches
        ]
        # THE ROUTING KEY NAMES WHAT IS THE SAME ACROSS JOBS. The wire schema
        # carries this batch's claim paths and the run's source ids, so a key
        # hashed from it was unique per request (22 distinct keys for 22
        # verify calls, staging 2026-10-04) and identical instructions never
        # met on one cache machine. The base contract is the stable part.

        # ONE WIRE SCHEMA FOR EVERY JOB (S8). The strict schema heads the provider's
        # cached prefix, before the instructions; this batch's claim paths and
        # source ids, and this run's need ids, made it unique per request (first
        # difference ~200 tokens in, below the 1,024-token cache minimum: 0 cached
        # tokens on every staging verify call even with a shared routing key).
        # Those identities travel in the input; the server binds them after the
        # answer: localization sources (bind_localization_sources, from the
        # contract), the episode-source membership gate, the coverage grade below.
        from ..recommendation_coverage import wire_coverage_schema

        routing_schema = (
            wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA)
            if need_ids is not None
            else ARTIFACT_VERIFICATION_SCHEMA
        )
        disclosures = shared["required_disclosures"]

        async def one(batch: list[dict[str, Any]], source_contract: Any) -> Any:
            async with semaphore:
                from ..recommendation_coverage import COVERAGE_PROMPT
                verify_schema = routing_schema
                return await self._call(
                    LLMRequest(
                        # THE INVARIANT BLOCKS ONLY, byte-identical across cases, so
                        # the prefix is cacheable exactly as it is for the other layers.
                        system=[
                            {"type": "text", "text": VERIFY_COMPLETE_ARTIFACT_PROMPT + ("\n" + COVERAGE_PROMPT if self._execution.explicit_need_states else "")},
                            *([{"type": "text", "text": VERIFY_PRESENTATION_TEXTS_PROMPT}] if presentation_ids else []),
                            *([{"type": "text", "text": NUMERIC_VERIFY_PROMPT}] if numeric_required else []),
                            {"type": "text", "text": self._policy_block()},
                            *_source_preparation_context(assessment.get("_source_preparation_redactions") or []),
                        ],
                        # shared_context FIRST, claims last: with sort_keys the
                        # claims came first and every batch of one run diverged
                        # after 47 characters (Astra, 2026-09-05), so the large
                        # shared block could never be a common prefix. The inner
                        # objects stay canonically sorted; only the envelope order
                        # is fixed by hand.
                        user_message=(
                            '{"shared_context": '
                            + json.dumps(shared, ensure_ascii=False, sort_keys=True)
                            + ', "claims": '
                            + json.dumps(
                                [
                                    verification_claim_reference(s, plan, disclosures)
                                    for s in batch
                                ],
                                ensure_ascii=False,
                                sort_keys=True,
                            )
                            + "}"
                        ),
                        tool_schema=with_presentation_fidelity(verify_schema, presentation_ids, include_numeric=bool(numeric_required)),
                        cache_routing_schema=routing_schema,
                        tool_name="verify_complete_artifact",
                        max_output_tokens=min(
                            visible_ceiling,
                            max(
                                budget.max_output_tokens,
                                VERIFY_FIXED_VISIBLE + presentation_visible + len(batch) * VERIFY_PER_CLAIM_VISIBLE,
                            ),
                        ),
                        thinking_effort=budget.thinking_effort,
                        routing_tier=budget.routing_tier,
                        deadline_s=budget.deadline_s,
                        generation_stage=LayerOperation.BOUNDED_RECHECK.value
                        if bounded_recheck
                        else "verify_complete_artifact",
                        technical_attempt_limit=1,
                        complexity_class=signal.complexity_class,
                        # Every row of the answer, not only the claims: one presentation
                        # fidelity row per presented text rides in the same answer, and an
                        # under-count lets the tier projection choose the slower tier (W3-10).
                        answer_items=len(batch) + len(presentation_ids),
                        call_reason=(
                            _paths_reason("recheck claim", [str(s.get("claim_path")) for s in batch])
                            if bounded_recheck
                            else f"{len(batch)} claims"
                        ),
                    )
                )

        # EVERY BATCH RUNS TO ITS END. A sibling's failure does not cancel a call
        # already paid for; its answer is kept (and checkpointed by the recovery
        # layer), so a retry replays it instead of buying it again.
        #
        # TIMED HERE, AROUND THE GATHER ONLY (RC-11 fix round 2, Minor): `run()`
        # reads `self._verify_gather_seconds` for the segment's wall time,
        # exactly as `evidence_retrieval` is booked. Timing the whole method
        # instead (fix round 1) also billed dedup, evidence/registry trimming,
        # JSON building, envelope grading and alias expansion as LLM time.
        gather_started = time.monotonic()
        results = await asyncio.gather(
            *(one(batch, contract) for batch, contract in zip(batches, contracts)),
            return_exceptions=True,
        )
        self._verify_gather_seconds = round(time.monotonic() - gather_started, 3)
        verdicts: list[dict[str, Any]] = []
        calls: list[StageCall] = []
        failure: LayerCallFailed | None = None
        for index, result in enumerate(results):
            if isinstance(result, LayerCallFailed):
                failure = failure or result
                continue
            if isinstance(result, BaseException):
                raise result
            calls.append(
                self._record(
                    "verify_complete_artifact",
                    index,
                    result,
                    operation=LayerOperation.BOUNDED_RECHECK.value if bounded_recheck else None,
                )
            )
            # THE ENVELOPE VALIDATED IS THE ONE THE VERIFIER SENT. A synthetic
            # envelope built here would pass whatever the provider omitted
            # (Codex finding 9b), so each batch's own output is graded against
            # the contract before a single verdict is taken from it.
            from ..recommendation_coverage import coverage_schema, validate_states
            # A localization claim's one source is the server's to bind: the
            # wire offered it none to choose (verifier_source_contract). Bound
            # on copies, before any grading, so the recorded answer stays raw.
            answer = result.tool_input
            if isinstance(answer, dict) and any(key in answer for key in (
                    "presentation_fidelity", "presentation_issues", "numeric_equivalence")):
                # The translation judgements are graded on their own (one boolean
                # per ID and language, by the wire schema); the clinical envelope
                # below is graded exactly as before.
                answer = dict(answer)
                judged = _fidelity_by_id(answer.pop("presentation_fidelity", None))
                issues = answer.pop("presentation_issues", None)
                numeric_rows = answer.pop("numeric_equivalence", None)
                unjudged: list[str] = []
                for identifier, english in presentation_english.items():
                    row = judged.get(identifier) if isinstance(judged, dict) and isinstance(judged.get(identifier), dict) else None
                    if row is None:
                        unjudged.append(english)
                        row = {}
                    self._presentation_fidelity[english] = {
                        lang: row.get(key) is True for lang, key in PRESENTATION_TEXT_KEYS.items()
                    }
                if unjudged:
                    self._presentation_fidelity_unjudged.update(unjudged)
                    logger.warning(
                        "verifier_presentation_fidelity_unjudged texts=%d of=%d judged_rows=%d",
                        len(unjudged), len(presentation_english), len(judged) if isinstance(judged, dict) else 0,
                    )
                from ..numeric_equivalence import bind_evidence
                requested_numeric = {(item["id"], item["language"]) for item in numeric_required}
                seen_numeric: dict[tuple[str, str], list[Any]] = {}
                for row in numeric_rows if isinstance(numeric_rows, list) else []:
                    if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("language"), str):
                        identity = (row["id"], row["language"])
                        if identity in requested_numeric:
                            seen_numeric.setdefault(identity, []).append(row.get("alignments"))
                for (identifier, key), evidence_rows in seen_numeric.items():
                    if len(evidence_rows) != 1:
                        continue  # duplicate or conflicting attestations prove nothing
                    english = presentation_english[identifier]
                    lang = next(lang for lang, wire in PRESENTATION_TEXT_KEYS.items() if wire == key)
                    if (self._presentation_fidelity.get(english) or {}).get(lang) is not True:
                        continue
                    evidence = bind_evidence(english, rows_by_id[identifier][key], lang, evidence_rows[0])
                    if evidence is not None:
                        self._presentation_numeric_evidence.setdefault(english, {})[lang] = evidence
                for row in issues if isinstance(issues, list) else []:
                    if isinstance(row, dict) and row.get("id") in presentation_english:
                        self._presentation_issues.append({
                            "id": str(row["id"]), "language": str(row.get("language") or ""),
                            "issue": str(row.get("issue") or "")[:300],
                            # The request-local id names nothing after this call: keep its English.
                            "en": presentation_english[row["id"]],
                        })
            if isinstance(answer, dict) and isinstance(answer.get("verdicts"), list):
                rows = [_current_verdict_row(row) for row in answer["verdicts"]]
                if need_ids is not None:
                    rows = _known_need_associations(rows, need_ids)
                answer = {**answer, "verdicts": bind_localization_sources(rows, contracts[index])}
            envelope_failure = fp.assess_model_output(
                payload=answer,
                schema=coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, [q["query_id"] for q in assessment.get("evidence_queries") or []]) if self._execution.explicit_need_states else ARTIFACT_VERIFICATION_SCHEMA,
            )
            if envelope_failure is None and self._execution.explicit_need_states:
                coverage_error = validate_states((answer or {}).get("verdicts") or [], claims=statements)
                if coverage_error:
                    envelope_failure = fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS, coverage_error)
            if envelope_failure is not None:
                failure = failure or LayerCallFailed(envelope_failure)
                continue
            if not bounded_recheck:
                # Only rows grounded in this episode's own sources survive
                # (owner decision LM-8/PL-7); nothing here touches the plan.
                episode_ids = set(original_sources or {}) | {
                    str(fact.get(key) or "")
                    for fact in assessment.get("facts") or []
                    if isinstance(fact, dict)
                    for key in ("source_id", "fact_id", "id")
                }
                episode_ids.discard("")
                known = {str(row.get("domain") or "").strip().casefold() for row in self._possibly_missing_domains}
                # Content order, not arrival order: of two rows naming one
                # domain the kept one must not depend on which was written first.
                for row in canonical_content_order((answer or {}).get("possibly_missing_domains") or []):
                    if not isinstance(row, dict):
                        continue
                    domain = str(row.get("domain") or "").strip()
                    cited = [str(item) for item in row.get("source_ids") or [] if str(item).strip()]
                    if not domain or not cited or not set(cited) <= episode_ids or domain.casefold() in known:
                        continue
                    known.add(domain.casefold())
                    self._possibly_missing_domains.append(
                        {"domain": domain, "source_ids": cited, "reason": str(row.get("reason") or "").strip()}
                    )
            for row in list((answer or {}).get("verdicts") or []):
                if isinstance(row, dict):
                    row["claim_path"] = canonical_claim_path(row.get("claim_path")) or str(
                        row.get("claim_path") or ""
                    )
                    # A REFUSAL STATES WHY (ledger LM-13). The schema cannot
                    # require a code for refusals only, so a reasonless one
                    # reached the doctor's review item with no reason at all.
                    # It stays a refusal; the record says the reason is missing.
                    if str(row.get("verdict") or "") != "SUPPORTED" and not [
                        code for code in (row.get("reason_codes") or []) if str(code).strip()
                    ]:
                        row["reason_codes"] = [VERIFIER_REASON_NOT_STATED]
                    verdicts.append(row)
        if failure is not None:
            # A CALL THAT FAILED WAS STILL A CALL, even a sibling's (Important
            # 1). `run()` appends only the raised failure's own `failed_call`
            # (`:1485-1487`), so every OTHER failed batch's billed record was
            # silently dropped here -- the old sequential loop could not hit
            # this because it stopped at the first failure; concurrency is
            # what creates the orphan.
            extra = [
                sibling.failed_call
                for sibling in results
                if isinstance(sibling, LayerCallFailed)
                and sibling is not failure
                and isinstance(getattr(sibling, "failed_call", None), StageCall)
            ]
            failure.completed_calls = calls + extra + list(getattr(failure, "completed_calls", []))
            raise failure

        # THE SERVER'S ORDER, NOT THE MODEL'S (LM-11). The verifier lists its
        # verdicts in whatever order it writes them, and that order varies run
        # to run for one and the same set of answers. Everything below that
        # keeps "the first" row (a refused descendant governing its leaf, the
        # coverage row of a unit, the repair's rejected-path list, the artifact
        # and its signature) read it, so identical judgements produced
        # different artifacts and different repair requests. The rows are put
        # in the order the claims were submitted; a row for a path nobody
        # asked, and a duplicate row for one path, fall back to their own
        # content - never to the order of arrival.
        verdicts = canonical_verdict_order(verdicts, [str(s.get("claim_path") or "") for batch in batches for s in batch])

        # Every path that shared a representative gets the representative's
        # verdict, so no claim is left unanswered by the deduplication.
        for row in list(verdicts):
            for alias in aliases.get(str(row.get("claim_path") or ""), ()):
                copy = dict(row)
                copy["claim_path"] = alias
                copy["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "VERDICT_SHARED_WITH_IDENTICAL_CLAIM"
                ]
                verdicts.append(copy)
        # AN ANSWER AT THE WRONG GRANULARITY DOES NOT GOVERN.
        #
        # The server asks one question per item of a clinical list
        # (`safety_alerts.0`, `.1`, `.2`). A verifier that also
        # returns a verdict for the bare section is answering a question nobody
        # asked, and acting on it withholds every item — which is the whole
        # defect per-item leaves exist to prevent (staging job c10bdae3,
        # 2026-09-06, lost a complete English plan that way). The item verdicts
        # govern; the section verdict is folded and recorded, never silent.
        # The same holds one level up: `diet_plan` is asked per field
        # (`diet_plan.tailored_for`, `diet_plan.additional_recommendations.0`),
        # so a bare `diet_plan` verdict is an ancestor nobody asked about.
        asked = {str(s.get("claim_path") or "") for s in statements if isinstance(s, dict)}
        item_parents = {
            ".".join(path.split(".")[:depth])
            for path in asked
            for depth in range(1, path.count(".") + 1)
        } - asked
        folded_section_verdicts = [
            str(row.get("claim_path"))
            for row in verdicts
            if str(row.get("claim_path")) in item_parents
        ]
        if folded_section_verdicts:
            verdicts = [row for row in verdicts if str(row.get("claim_path")) not in item_parents]
            self._folded_section_verdicts = sorted(set(folded_section_verdicts))

        # A REFUSAL BENEATH A LEAF GOVERNS THE LEAF (LM-9). The verifier also
        # answers the author's own statements, and those can sit beneath a
        # server leaf (`phases.0.exercises.0.notes`, `safety_alerts.0` under a
        # one-item `safety_alerts`, `diet_plan.recommended_foods.0.purpose`).
        # When such a path holds content the plan delivers, a refusal of it is
        # a refusal of part of that leaf: the leaf cannot be delivered as
        # verified. It used to be filed as "an author sentence beneath a
        # verified leaf", withheld from the statements only, and the refused
        # content was delivered unmarked (staging f03ecbe8). The refusal now
        # becomes the leaf's own verdict, BEFORE the server's re-classification
        # rules below, so it is repaired, withheld or drafted - and disclosed -
        # by exactly the rules a direct refusal of the leaf meets. The leaf's
        # own SUPPORTED answer cannot outvote it and is recorded beside it. A
        # statement path that names nothing the plan delivers (the author's
        # justification sentence) is still only the author's claim.
        from ..disclosure_localization import PREFIX as DISCLOSURE_PREFIX

        plan_units = sorted(consequential_plan_leaves(plan or {}), key=len, reverse=True)
        unit_set = set(plan_units)
        # Under typed needs, one verdict row per unit is the coverage contract
        # (`recommendation_coverage.build_coverage` reads exactly one): a unit
        # already refused in its own right keeps its own refusal, and of
        # several refused descendants the first governs. Every one of them is
        # recorded in the granularity gate. Without typed needs no coverage is
        # built, and a unit's own provenance-only refusal can still be
        # re-classed below, so every content refusal beneath it is kept.
        single_row = bool(self._execution.explicit_need_states)
        own_refusal = {
            str(row.get("claim_path"))
            for row in verdicts
            if single_row
            and str(row.get("claim_path")) in unit_set
            and str(row.get("verdict") or "") != "SUPPORTED"
        }
        promoted: list[dict[str, Any]] = []
        also_refused: list[dict[str, str]] = []
        for row in verdicts:
            path = str(row.get("claim_path") or "")
            if (
                str(row.get("verdict") or "") == "SUPPORTED"
                or path in unit_set
                or path.startswith("statements.")
                or path.startswith(DISCLOSURE_PREFIX)
            ):
                continue
            unit = next((leaf for leaf in plan_units if path.startswith(leaf + ".")), None)
            if unit is None or unit not in asked:
                continue
            if not _has_clinical_content(plan_leaf(plan or {}, path)):
                continue
            # CITATION SCOPE IS NOT CONTENT. The verify prompt defines
            # UNSUPPORTED + PROVENANCE_INCOMPLETE as a statement "true to the
            # accepted facts" that cited the wrong fact; the leaf's content is
            # judged by the leaf's own question. Such a refusal costs the
            # author's sentence (folded below), is recorded in the
            # granularity gate, and never buys a repair of the leaf: replayed
            # on the staging record of f03ecbe8 it would have bought one the
            # live run did not, for a citation the server owns.
            # POLICY_VIOLATION + PROVENANCE_INCOMPLETE is the same objection
            # (the re-class below and the server-leaf rule both treat it so):
            # tested on UNSUPPORTED alone, it was promoted, re-classed
            # repairable and bought a repair of the leaf for citation scope
            # (ledger A01-1 / deep-3 C-5).
            if str(row.get("verdict") or "") in _CITATION_SCOPE_VERDICTS and _provenance_only(
                row.get("reason_codes")
            ):
                also_refused.append(
                    {"refused_path": path, "leaf": unit, "verdict": str(row.get("verdict") or ""),
                     "scope": "citation_only_not_promoted"}
                )
                continue
            if unit in own_refusal or (single_row and any(p["claim_path"] == unit for p in promoted)):
                also_refused.append(
                    {"refused_path": path, "leaf": unit, "verdict": str(row.get("verdict") or "")}
                )
                continue
            own = [
                r for r in verdicts
                if str(r.get("claim_path")) == unit and str(r.get("verdict") or "") == "SUPPORTED"
            ]
            needs = list(
                dict.fromkeys(
                    [n for r in own for n in (r.get("associated_need_ids") or [])]
                    + list(row.get("associated_need_ids") or [])
                )
            )
            copy = {**row, "claim_path": unit, "_refused_descendant": path}
            if "associated_need_ids" in row:
                copy["associated_need_ids"] = needs
            promoted.append(copy)
        if also_refused:
            self._promoted_descendant_refusals.extend(also_refused)
        if promoted:
            refused_units = {row["claim_path"] for row in promoted}
            outvoted = [
                str(row.get("claim_path"))
                for row in verdicts
                if str(row.get("claim_path")) in refused_units
                and str(row.get("verdict") or "") == "SUPPORTED"
            ]
            verdicts = [
                row
                for row in verdicts
                if not (
                    str(row.get("claim_path")) in refused_units
                    and str(row.get("verdict") or "") == "SUPPORTED"
                )
            ]
            verdicts.extend(promoted)
            self._promoted_descendant_refusals += [
                {
                    "refused_path": row["_refused_descendant"],
                    "leaf": row["claim_path"],
                    "verdict": str(row.get("verdict") or ""),
                    "leaf_supported_answer_outvoted": row["claim_path"] in outvoted,
                }
                for row in promoted
            ]

        # Membership again: the adjudicator may not introduce an id either. A
        # verdict that rests on an id the server never retrieved is not merely
        # trimmed of that id and kept — its support was never real, so it is
        # UNSUPPORTED and unrepairable, and the run holds (Codex finding 9a).
        #
        # THE UNIVERSE IS EVERYTHING THE VERIFIER WAS HANDED, not the evidence
        # pack alone. It is asked for "supporting or conflicting source IDs" and
        # is shown accepted facts (fact ids and their source ids) and the
        # registry candidates; citing those is correct. A universe of PubMed
        # ids only flipped 36 correct verdicts on production job cedd73ec
        # (2026-09-05, the owner's own test) and held a plan that had passed.
        server_leaves = {
            str(s.get("claim_path") or "")
            for s in statements
            if isinstance(s, dict) and s.get("server_leaf")
        }
        for row in verdicts:
            # A SERVER LEAF'S PROVENANCE IS THE SERVER'S. The leaf claim is the
            # plan content itself, placed before the adjudicator by the server
            # with the author's supporting sentences attached; nothing in the
            # repair contract can add fact ids to it. On staging job c470b2bc
            # (2026-09-06) twelve repaired leaves came back "add provenance for
            # fact-24, fact-25 ..." a second time and the run held on
            # bookkeeping no patch could perform. An objection to a leaf that
            # names only citation scope - which facts should also be cited -
            # is not an objection to the content: the leaf is SUPPORTED with
            # the ids the adjudicator itself named as the support.
            if (
                not self._execution.explicit_need_states
                and str(row.get("claim_path") or "") in server_leaves
                and str(row.get("verdict") or "") in _CITATION_SCOPE_VERDICTS
                and _provenance_only(row.get("reason_codes"))
            ):
                row["verdict"] = "SUPPORTED"
                row["repairable"] = False
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "SERVER_LEAF_PROVENANCE_IS_SERVER_OWNED"
                ]
            # PROVENANCE COMPLETION IS A REPAIR. The adjudicator returned
            # POLICY_VIOLATION + PROVENANCE_INCOMPLETE with an instruction of
            # the form "add fact-14 as provenance" for four safety alerts on
            # staging job becc150f (2026-09-06); POLICY_VIOLATION is
            # unrepairable by contract, so the one bounded repair never ran and
            # a plan whose statements were true to the record was held on
            # citation bookkeeping. The bounded repair may cite an accepted
            # fact, so the row is re-classed as a repairable UNSUPPORTED; the
            # repaired claim is re-verified like any other.
            if (
                str(row.get("verdict") or "") == "POLICY_VIOLATION"
                and "PROVENANCE_INCOMPLETE" in [str(c) for c in (row.get("reason_codes") or [])]
                and str(row.get("repair_instruction") or "").strip()
            ):
                row["verdict"] = "UNSUPPORTED"
                row["repairable"] = True
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "PROVENANCE_COMPLETION_REPAIRABLE"
                ]
            # A CALENDAR FIELD IS THE DOCTOR'S TO SET, NEVER A PAID REPAIR
            # (ledger audit-2 C.6-1 / AUDIT-MAIN Q20). An INSUFFICIENT_INFORMATION
            # here was re-classed repairable, so date and week arithmetic bought
            # a repair + recheck (~$0.10, ~22 s); a repair that withheld the
            # field then left a required integer empty and failed the job. Any
            # refusal of these paths is unrepairable; the pipeline hands them to
            # the doctor (`scheduling_awaiting_doctor`).
            if (
                str(row.get("verdict") or "") != "SUPPORTED"
                and str(row.get("claim_path") or "") in PLAN_FIELD_SEMANTICS
            ):
                row["repairable"] = False
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "SCHEDULING_METADATA_FOR_DOCTOR"
                ]
            cited =[str(value) for value in (row.get("source_ids") or [])]
            # An absence is source support ONLY for its own translation, never
            # evidence for an ordinary clinical recommendation.
            claim = next(
                (s for s in statements if s.get("claim_path") == row.get("claim_path")), {}
            )
            local_allowed = set(allowed)
            if claim.get("disclosure_source"):
                local_allowed = {claim["disclosure_source"]["disclosure_id"]}
            invented = [value for value in cited if value not in local_allowed]
            row["source_ids"] = [value for value in cited if value in local_allowed]
            if invented and str(row.get("verdict") or "") == "SUPPORTED":
                row["verdict"] = "UNSUPPORTED"
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "SOURCE_ID_NOT_RETRIEVED"
                ]
                row["repairable"] = False
        # The promoted row keeps the verifier's contract shape; where it came
        # from is named in a reason code, added only now so the server's
        # citation-scope rule above judged the verifier's own codes.
        for row in verdicts:
            origin = row.pop("_refused_descendant", None)
            if origin:
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    f"REFUSED_BENEATH_LEAF:{origin}"
                ]
        return verdicts, calls

    async def _repair(
        self,
        repairable: list[str],
        statements: list[dict[str, Any]],
        verdicts: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        signal: CaseSignal,
        target_language: str,
        *,
        assessment: Mapping[str, Any] | None = None,
        candidates: Sequence[RegistryExercise] = (),
        plan: Mapping[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], StageCall]:
        wanted = set(repairable)
        remaining = generation_seconds_remaining(self._generation_deadline)
        budget = budget_for(
            LayerOperation.BOUNDED_REPAIR.value,
            signal,
            language=target_language,
            # HALF OF WHAT REMAINS: the independent recheck must still fit, or
            # the repair buys a value nothing can verify (the repair's reserve
            # in dispatch_budget.stage_reserve_seconds, applied by stage_deadline).
            remaining_job_seconds=remaining,
        )
        rejected = [row for row in verdicts if str(row.get("claim_path")) in wanted]
        claims = [s for s in statements if s["claim_path"] in wanted]
        evidence, _ = self._verifier_evidence(
            pack,
            self._cited_identifiers(plan or {}, statements, rejected),
            safety_query_ids=safety_query_ids(assessment),
        )
        # Non-exercise plan leaves cannot select replacement exercises. Keep
        # the canonical rows used by the whole plan; exercise/statement repairs
        # retain alternatives because the rejected prescription may need one.
        # Registry rows the repair needs: the canonical rows the plan uses, plus
        # a few same-region alternatives ONLY when a rejected path is itself an
        # exercise (it may need a replacement). A rejected phase text leaf such
        # as `phases.0.regression_criteria` selects no exercise. Measured on
        # staging (9/17 jobs, 2026-09-29): any `phases.` path re-sent the whole
        # 40-row pool, 43-48k chars and 41-49% of the repair input.
        registry, _ = self._verifier_candidates(candidates, plan, target_language, statements)
        if any(_EXERCISE_PATH.match(path) for path in wanted):
            registry = registry + self._repair_alternates(candidates, registry, target_language)
        # THE SCHEMA OF EACH REJECTED LEAF, NOT THE WHOLE PLAN'S (ledger V2-R1).
        # Every repair message carried the complete plan schema (~4k tokens)
        # whatever it repaired. A statements.N path is prose and needs none.
        # A path whose schema cannot be resolved falls back to the whole plan
        # schema, so the repair is never left without its target shape.
        plan_schema = DELIVERED_PLAN_SCHEMA
        target_schemas: dict[str, Any] = {}
        for path in sorted(wanted):
            if path.startswith("statements."):
                continue
            target_schemas[path] = schema_at_path(plan_schema, path)
        if any(value is None for value in target_schemas.values()):
            target_schemas = {"plan": plan_schema}
        response = await self._call(
            LLMRequest(
                system=[
                    {"type": "text", "text": REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT},
                    {"type": "text", "text": self._policy_block()},
                ],
                user_message=json.dumps(
                    {
                        "rejected": rejected,
                        "claims": claims,
                        "evidence": evidence,
                        "accepted_facts": provider_source_facts(assessment or {}),
                        "required_disclosures": required_disclosures(dict(assessment or {})),
                        "registry_candidates": registry,
                        "replacement_fields": {
                            path: "text" if path.startswith("statements.") else "plan_value_json"
                            for path in sorted(wanted)
                        },
                        "target_language": target_language,
                        "plan": without_row_identity(dict(plan or {})),
                        "target_schemas": target_schemas,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                tool_schema=ARTIFACT_REPAIR_SCHEMA,
                tool_name="repair_rejected_artifact_paths",
                call_reason=_paths_reason("rejected path", wanted),
                max_output_tokens=min(
                    32768,
                    max(
                        budget.max_output_tokens,
                        512
                        + sum(
                            len(str(s.get("text") or "")) // 3 + 600
                            for s in statements
                            if str(s.get("claim_path")) in wanted
                        ),
                    ),
                ),
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage="repair_rejected_artifact_paths",
                complexity_class=signal.complexity_class,
                technical_attempt_limit=1,
                answer_items=len(wanted),
            )
        )
        # The server's order of the rejected paths, not the model's (LM-11).
        patches = canonical_patch_order(
            list((response.tool_input or {}).get("patches") or []),
            [str(s.get("claim_path") or "") for s in claims],
        )
        # Recorded under LAYER 3, because that is whose work it is. The
        # operation keeps its own name in the stage label so the ledger can tell
        # a repair from an adjudication without inventing a fourth layer.
        return patches, self._record(
            LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
            0,
            response,
            operation=LayerOperation.BOUNDED_REPAIR.value,
        )
