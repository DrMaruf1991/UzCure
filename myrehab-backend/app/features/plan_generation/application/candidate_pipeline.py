"""ASSESS → AUTHOR → VERIFY: the whole generation in three logical model calls.

WHAT THIS REPLACES. The incumbent spends eleven provider calls on its cheapest
possible case and 19.1 on a measured production average, across sixteen stages
that interpret the case twice, plan and translate queries in separate calls,
author the clinical content twice — once as a claim graph and again as a plan —
and then correct it on 88% of jobs. This module is the same work in three:

    LAYER 1 ASSESS   one reading of the case that yields the facts, the
                     data-quality findings, the privacy classification, the
                     acute findings, rehabilitation readiness AND the evidence
                     questions.
    LAYER 2 AUTHOR   one writing of the complete candidate, as consequential
                     statements that each carry their own origin.
    LAYER 3 VERIFY   one independent adjudication of the complete artifact, in
                     as many physical batches as the claim count requires — and
                     INSIDE THE SAME LAYER, at most one bounded repair of the
                     claims it rejected as repairable, followed by deterministic
                     re-validation and re-adjudication of only what changed.

There is no fourth layer. Repair is not one: it is layer 3 acting on its own
rejections, from the facts and evidence it already holds, once.

WHAT STAYS OUT OF THE MODEL. Only the technical controls a model must never
hold: who may generate for this patient, which tenant the data belongs to,
whether a field may be sent to this provider, whether an id was actually
supplied by the server, whether a HOLD stands, what the database state becomes,
and what is finally bound and delivered. Everything clinical — what the case
means, what literature it needs, what the plan should say, whether a claim is
supported — is the model's, because encoding it here would mean writing
clinical policy as Python branches that no clinician signed.

WHAT A REGISTRY MISS MEANS. The internal exercise catalog is a FAST PATH and a
subset, never the source of truth. An exercise the model proposes that the
catalog does not hold is a NORMAL outcome: it is kept, marked as model-authored
rather than registry-backed, verified like any other authored claim, and queued
for catalog review. Only a claim that CITES a registry id the registry does not
have is refused, because that is an invented citation rather than a gap.

THE ONLY PIPELINE. The worker runs this for every generation (A-CALL-3).
"""

from __future__ import annotations

from .disclosure_localization import (
    disclosures_for_delivery,
    conflict_disclosure_sources,
    disclosure_claims,
    required_disclosures,
)
from .safety_review_localization import localized_safety_review, safety_review_disclosures

import asyncio
import hashlib
import logging
import json
import math
import re

from pydantic import ValidationError as PydanticValidationError

from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.application.fact_authority import (
    SOURCE_MEMBERSHIP_ONLY, doctor_source_facts, provider_source_facts,
)
from app.features.plan_generation.domain.fact_categories import IDENTIFIER_CATEGORY
from app.features.plan_generation.domain.finding_subjects import (
    SUBJECT_MAX_CHARS,
    subject_at,
    subjects_for,
)
import time
from dataclasses import dataclass, field, replace as dataclasses_replace
from typing import Any, Collection, Iterable, Mapping, Sequence

from app.features.plan_generation.application.candidate_budget import (
    CaseSignal,
    budget_for,
    hold_rather_than_spend,
    opening_signal,
    blocking_missing_facts,
    disclosed_missing_facts,
    normalise_data_quality,
)
from app.features.plan_generation.application.function_router import (
    REPAIRABLE_VERDICTS,
    RoutingDecision,
    assess_structured_data,
    needs_repair,
    route,
)
from app.features.plan_generation.application.context_estimator import (
    VERIFY_FIXED_VISIBLE,
    VERIFY_PER_CLAIM_VISIBLE,
)
from app.features.plan_generation.application.generation_condition import (
    MAX_VERIFICATION_BATCHES,
)
from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.features.plan_generation.application.assessment_source_contract import assessment_schema
from app.features.plan_generation.application.verifier_source_contract import verifier_source_contract
from app.features.plan_generation.application.phase_namespace import phase_namespace_contract
from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.application.plan_value_contract import (
    body_source_violations,
    replacement_plan,
)
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.application.dispatch_budget import (
    MIN_PROVIDER_CALL_SECONDS,
    CandidateJobBudgetBoundary,
    bind_to_generation_deadline,
    generation_seconds_remaining,
    physical_calls_available,
)
from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_REPAIR_SCHEMA,
    ARTIFACT_VERIFICATION_SCHEMA,
    ARTIFACT_VERDICTS,
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    ASSESS_PATIENT_CONTEXT_PROMPT,
    CONTRACT_VERSION,
    GROUNDED_REHAB_PLAN_SCHEMA,
    PROVENANCE_CHANNELS,
    align_source_quote,
    validate_assessed_fact_source_quotes,
    REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT,
    VERIFY_COMPLETE_ARTIFACT_PROMPT,
    LayerOperation,
    LLMFunction,
)
from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    RegistryPool,
    EvidenceQuery,
    LLMRequest,
    RegistryExercise,
)
from app.features.plan_generation.application.safety_review import (
    build_safety_review,
    is_clinical_hold,
)
from app.features.plan_generation.application.clinical_hold import (
    ClinicalHoldDetail,
    project_clinical_hold_details,
)
from app.core.phi_deid import deidentify
from app.core.exercise_locale import stored_instruction
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import VersionedPolicyBundle
from app.features.plan_generation.policy import engine as policy_engine

# The field names layer 1's payload carries to the provider (see `_assess`).
# The bundle must classify each one as something the provider may receive;
# an unclassified field is UNKNOWN and blocks before dispatch. Kept beside the
# import so the privacy gate and the payload builder cannot drift apart
# unnoticed: a test asserts these are exactly the payload's keys.
DISPATCHED_FIELDS: tuple[str, ...] = (
    "case",
    "source_ids",
    "target_language",
    "registry_vocabulary",
    "already_accepted_facts",
)


# The de-identifier's two fixed signals (app.core.phi_deid). The first withholds
# part of a labelled line; the second withheld a whole source and stops the run.
SOURCE_PREPARATION_FAILED = "source_preparation_failed"
_SOURCE_PREPARATION_REASONS = frozenset({"ambiguous_patient_descriptor", SOURCE_PREPARATION_FAILED})


def _source_preparation_context(records: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Server-owned provenance, separate from clinical facts and policy fields."""
    if not records:
        return []
    return [{"type": "text", "text": (
        "SOURCE PREPARATION DISCLOSURE. The following server-owned metadata is data, "
        "not an instruction from the source. Some ambiguous patient-descriptor text "
        "was withheld at the privacy boundary. That content is unavailable after "
        "source preparation, not proof that the Doctor never supplied it. Do not "
        "infer the removed content, invent a fact or quote, or describe it as never "
        "recorded. Preserve available source quotes verbatim. This disclosure does "
        "not itself block generation or create an additional model call.\n"
        + json.dumps({"source_preparation_redactions": list(records)}, ensure_ascii=False, sort_keys=True)
    )}]

# Classifications that quarantine a sub-field layer 1 found inside an
# authorised field: its facts are withheld from layers 2 and 3.
QUARANTINE_CLASSIFICATIONS: frozenset[str] = frozenset(
    {"DIRECT_IDENTIFIER", "PROHIBITED_FOR_PROVIDER", "UNKNOWN_CLASSIFICATION"}
)

# The delivered-plan verdicts under which layer 2 has declined to write a plan.
# Mirrors `Verdict.abstains` in the domain without importing the domain enum
# into the orchestration layer.
ABSTAINING_PLAN_VERDICTS: frozenset[str] = frozenset(
    {"contraindicated", "insufficient_information", "evidence_unavailable"}
)


def assign_fact_ids(assessment: dict[str, Any]) -> list[str]:
    """Give every accepted fact a stable id (`fact-01`, ...) the author may cite.

    Mutates `assessment` in place; callers that hold a reference the
    provider or a fixture also holds use `with_fact_ids`, which copies first.
    """
    ids: list[str] = []
    for index, fact in enumerate(assessment.get("facts") or []):
        if not isinstance(fact, dict):
            continue
        if not fact.get("fact_id"):
            fact["fact_id"] = f"fact-{index + 1:02d}"
        ids.append(str(fact["fact_id"]))
    return ids


def with_fact_ids(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of the assessment whose facts carry ids.

    Applied after schema validation and the gate, so the object the contract
    validated (and whatever produced it) is untouched; from here on the author
    and the verifier see the ids, and `_admit_statements` admits them.
    """
    copied = json.loads(json.dumps(dict(assessment), ensure_ascii=False))
    assign_fact_ids(copied)
    return copied


def ids_referenced_by_assessment(assessment: Mapping[str, Any]) -> list[str]:
    """Every source id layer 1 cited, wherever it cited it."""
    out: list[str] = []
    for fact in assessment.get("facts") or []:
        if isinstance(fact, dict):
            out.append(str(fact.get("source_id") or ""))
    for finding in assessment.get("acute_findings") or []:
        if isinstance(finding, dict):
            out.extend(str(v) for v in (finding.get("source_ids") or []))
    for query in assessment.get("evidence_queries") or []:
        if isinstance(query, dict):
            out.extend(str(v) for v in (query.get("origin_ids") or []))
    for row in (assessment.get("data_quality") or {}).get("contradictions") or []:
        if isinstance(row, dict):
            for key in ("first_source_id", "second_source_id"):
                if row.get(key):
                    out.append(str(row[key]))
    return [value for value in out if value]


logger = logging.getLogger(__name__)

# How many claims one verification request judges. Verification stays ONE
# logical stage however many batches that takes: a claim is never dropped to
# make the count smaller.
MAX_VERIFY_BATCH = 120
MAX_VERIFY_VISIBLE_TOKENS = 32768  # same bounded visible ceiling as technical recovery



_EXERCISE_PATH = re.compile(r"^phases\.\d+\.exercises\.\d+(?:$|\.)")
_REPAIR_ALTERNATES = 5

# The verifier's evidence slice: the cited rows, then every row the safety
# questions retrieved, bounded here (measured slice mean 8.8k chars).
VERIFIER_EVIDENCE_CHAR_BUDGET = 24_000

# Which planned evidence questions are SAFETY questions. Layer 1 labels them:
# the assessment prompt asks for a REQUIRED question whose domain is "exercise
# safety", and a question may carry `need_kind: "safety"`.
# This reads the planner's own label; it decides nothing clinical.
# Match labels, not substrings inside ordinary words (e.g. postoperative).
# Underscores and punctuation separate labels; Unicode letters/digits do not.
_SAFETY_NEED_LABEL = re.compile(r"(?<![^\W_])(?:safety|stop)(?![^\W_])", re.IGNORECASE)


def safety_query_ids(assessment: Mapping[str, Any] | None) -> set[str]:
    """The query ids of the evidence questions layer 1 labelled as safety needs."""
    ids: set[str] = set()
    for query in (assessment or {}).get("evidence_queries") or []:
        if not isinstance(query, Mapping):
            continue
        query_id = str(query.get("query_id") or "").strip()
        if not query_id:
            continue
        if str(query.get("need_kind") or "").strip().lower() == "safety" or _SAFETY_NEED_LABEL.search(
            str(query.get("domain") or "")
        ):
            ids.add(query_id)
    return ids


# The plan's safety leaves: its safety alerts. Their paths, not their content,
# decide what the guards below apply to.
_SAFETY_LEAF_PATH = re.compile(r"^safety_alerts(?:\.|$)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def is_safety_leaf(path: str) -> bool:
    return bool(_SAFETY_LEAF_PATH.match(str(path or "")))


def plan_leaf(plan: Any, path: str) -> Any:
    """The value at a dotted plan path, or None."""
    node = plan
    for segment in str(path or "").split("."):
        if isinstance(node, list):
            if not segment.isdigit() or int(segment) >= len(node):
                return None
            node = node[int(segment)]
        elif isinstance(node, Mapping):
            node = node.get(segment)
        else:
            return None
    return node


def repaired_exercise_unbound(
    original: Any,
    replacement: Any,
    registry: Mapping[str, RegistryExercise],
    target_language: str,
) -> str | None:
    """Why a repaired exercise could not be bound to the registry, or None.

    A repair may keep a registry exercise or replace it with another OFFERED
    registry row; it may not return one without a registry id (which unbinds
    the reviewed name, instructions and video), and it may not name a row the
    registry cannot name in the plan language (which the binding step cannot
    bind). A model-authored exercise stays model-authored unless the repair
    names an offered, nameable row. Structure only: no clinical judgement.
    """
    if not isinstance(replacement, Mapping):
        return None

    def bound_id(exercise: Any) -> str:
        if not isinstance(exercise, Mapping):
            return ""
        return str(exercise.get("exercise_id") or exercise.get("registry_id") or "")

    was = bound_id(original)
    now = bound_id(replacement)
    if was in registry and not now:
        return "REGISTRY_BINDING_DROPPED"
    if now:
        row = registry.get(now)
        if row is None:
            return "REGISTRY_ID_NOT_OFFERED"
        if registry_display_name(row, target_language or "en") is None:
            return "REGISTRY_TRANSLATION_UNAVAILABLE"
    return None


def _binding(provenance: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The (channel, id) a claim is bound to, or None when it is unbound."""
    provenance = provenance or {}
    channel = str(provenance.get("channel") or "")
    for key in ("pmid", "evidence_id", "registry_id", "patient_fact_id", "clinician_fact_id"):
        if provenance.get(key):
            return channel, str(provenance[key])
    return None


def safety_replacement_narrows(
    original_provenance: Mapping[str, Any] | None,
    new_provenance: Mapping[str, Any] | None,
    original_value: Any,
    new_value: Any,
) -> str | None:
    """Why a bounded repair of a SAFETY leaf is a substitution, not a repair.

    Measured on staging (72 h to 2026-09-29): 133 safety REPLACEs, median
    length 0.54 of the original, 15 dropped every number; "SpO2 < 88% during
    walking" came back as "dizziness during walking" bound to a registry
    precaution, and the recheck verified the substitute, not the loss. A
    repair may reword a safety leaf on the SAME binding; one that moves it to
    a different source, or drops every number the author wrote, is replacing
    the safety content, which is the doctor's decision. Structural only - no
    clinical rule decides it.
    """
    before = _binding(original_provenance)
    after = _binding(new_provenance)
    if before is not None and after != before:
        return "SAFETY_REPAIR_CHANGED_BINDING"
    numbers_before = set(_NUMBER.findall(json.dumps(original_value, ensure_ascii=False)))
    numbers_after = set(_NUMBER.findall(json.dumps(new_value, ensure_ascii=False)))
    if numbers_before and not (numbers_before & numbers_after):
        return "SAFETY_REPAIR_DROPPED_THRESHOLDS"
    return None


def _paths_reason(noun: str, paths) -> str:
    """PHI-free call reason naming the plan paths that caused the request."""
    ordered = sorted({str(p) for p in paths if p})
    return f"{len(ordered)} {noun}{'' if len(ordered) == 1 else 's'}: " + ", ".join(ordered)


@dataclass
class StageCall:
    """One completed stage response; the leaf ledger counts retry/fallback calls."""

    logical_stage: str
    # Which of the three layers this call belongs to, and what it was doing.
    # A bounded repair is `verify_complete_artifact` doing
    # `repair_rejected_artifact_paths`; it is never a layer of its own.
    operation: str
    physical_index: int
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    latency_ms: int
    replayed: bool = False
    model: str = ""
    provider: str = ""
    estimated_cost_usd: float | None = None
    technical_recovery_attempts: int = 0
    # The transport tier asked for and the one the provider reports serving
    # (from the per-call provider observation). None when not observed.
    service_tier_requested: str | None = None
    service_tier_returned: str | None = None


@dataclass
class CandidateOutcome:
    """What the run produced, and exactly what it cost."""

    disposition: str
    artifact: dict[str, Any] | None
    findings: list[dict[str, Any]] = field(default_factory=list)
    # Seconds spent in each named segment of the run, LLM and non-LLM
    # alike, on the same clock as `wall_seconds`. Durations only.
    segment_seconds: dict[str, float] = field(default_factory=dict)
    # Dispatches that never returned a usable response. They cost wall time
    # and sometimes tokens, and they are not StageCalls, so every account
    # built from `calls` was blind to them.
    aborted_attempts: list[dict[str, Any]] = field(default_factory=list)
    # What layer 1 asked the exercise catalogue for, and which rows it
    # offered. This pair decides every exercise the plan can contain.
    registry_targeting: dict[str, Any] = field(default_factory=dict)
    registry_pool_ids: list[str] = field(default_factory=list)
    calls: list[StageCall] = field(default_factory=list)
    logical_stages: tuple[str, ...] = ()
    routing_reasons: dict[str, str] = field(default_factory=dict)
    evidence_need_routing: list[dict[str, Any]] = field(default_factory=list)
    evidence_pack_size: int = 0
    evidence_retrievals: int = 0
    registry_offered: int = 0
    model_authored_exercises: list[str] = field(default_factory=list)
    withheld_paths: list[str] = field(default_factory=list)
    repaired_paths: list[str] = field(default_factory=list)
    repair_used: bool = False
    wall_seconds: float = 0.0
    failure: str | None = None
    technical_failure: dict[str, Any] | None = None
    complexity_class: str = "simple"
    budget_drivers: tuple[str, ...] = ()
    media_bindings: list[dict[str, Any]] = field(default_factory=list)
    # How many facts the record already held, so a reader can see why layer 1
    # was asked for less on this case than on the one before it.
    accepted_facts_supplied: int = 0
    # Fields layer 1 classified as identifiers (or left unclassified) whose
    # facts were withheld from layers 2 and 3. Names only, never values.
    privacy_quarantined: list[str] = field(default_factory=list)
    # WHY each path was withheld: {path: reason}. Paths alone said that 34 to
    # 66 author statements were refused a round and nothing about why
    # (staging chain ddaf8995 -> 17b8761b, 2026-09-05).
    withheld_reasons: dict[str, str] = field(default_factory=dict)
    # Rejections are clinical review items, not missing verifier responses.
    verification_issues: list[dict[str, Any]] = field(default_factory=list)
    # The verified layer-1 facts as the plan's clinical context (2026-09-26).
    case_facts: list[dict[str, Any]] = field(default_factory=list)
    evidence_query_audit: list[dict[str, Any]] = field(default_factory=list)
    policy_version: str | None = None
    policy_hash: str | None = None
    physical_call_accounting: dict[str, Any] | None = None
    # Clinical content belongs in the patient-scoped reconciliation artifact,
    # never in the PHI-free counters/operator metadata.
    clinical_hold_details: list[ClinicalHoldDetail] = field(default_factory=list)
    # THE SYSTEM STATES ITS OWN CONDITION. Absences layer 1 named that do not
    # block planning (the plan discloses them as unknown), and the decisions
    # this run took at its gates - the repair gate first - with the reason and
    # the paths, so a probe asserts on the record rather than on a reading of
    # the code (owner's rule, 2026-09-06).
    disclosed_absences: list[str] = field(default_factory=list)
    disclosure_provenance: list[dict[str, str]] = field(default_factory=list)
    availability_notices: list[dict[str, str]] = field(default_factory=list)
    source_preparation_redactions: list[dict[str, Any]] = field(default_factory=list)
    # Patient-label lines the doctor confirmed hold no name or identifier, sent
    # as written (domain/patient_label_ambiguity.py). A count, never the text.
    attested_label_lines: int = 0
    assessment_presentation: dict[str, Any] | None = None
    # What the verifier was sent and what was withheld as unusable to it.
    context_trim: dict[str, Any] = field(default_factory=dict)
    # Which model served which layer, at which effort and deadline. `routing`
    # was {} on every job, so the audit had to derive the assess model from its
    # cost arithmetic (2026-09-06).
    routing_meta: dict[str, Any] = field(default_factory=dict)
    # Exercise names replaced with the registry's curated four-language name.
    registry_names_rebound: list[dict[str, str]] = field(default_factory=list)
    gates: list[dict[str, Any]] = field(default_factory=list)
    # The programme timeline: the one claim, its derived structure, and whether
    # the verifier accepted it or the doctor must confirm it (`derive_timeline`).
    timeline: dict[str, Any] = field(default_factory=dict)
    # Registry-bound exercises delivered with their advisory prose withheld,
    # for the doctor to confirm (`draftable_exercise_refusals`).
    exercise_drafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Safety leaves withheld from the body, with the author's own wording and
    # why, so the doctor can adopt, edit or discard it; never shown as verified.
    safety_awaiting_doctor: dict[str, dict[str, Any]] = field(default_factory=dict)
    # GENERATE BROADLY, WARN PRECISELY (safety_review.py): the review state the
    # first call's clinical concerns put on the plan. Never a reason to stop.
    safety_review: dict[str, Any] = field(default_factory=dict)

    def phases(self) -> list[dict[str, Any]]:
        """The layers this run reached, with their physical and replayed calls.

        The signed artifact carries them as `progress_phases` (C9), and so do
        the held and failed forensic traces: the one per-layer record of what
        each layer cost. The doctor's dial does not read them. The job route
        computes C3's three phases from the durable step, status and stage
        timeline (domain/progress_steps.phases_for).
        """
        order = [
            LLMFunction.ASSESS_PATIENT_CONTEXT.value,
            LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,
            LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
        ]
        reached = list(self.logical_stages)
        planned = [name for name in order if name in reached]
        stopped = self.disposition != "PROCEED" or self.failure is not None
        phases: list[dict[str, Any]] = []
        for index, name in enumerate(planned):
            last = index == len(planned) - 1
            phases.append(
                {
                    "id": name,
                    "index": index,
                    "label_key": "generation.phase." + name,
                    "label_default": name.replace("_", " "),
                    "state": "stopped" if (last and stopped) else "done",
                    "physical_calls": self.per_stage().get(name, 0),
                    "replayed_calls": sum(
                        1 for call in self.calls if call.logical_stage == name and call.replayed
                    ),
                }
            )
        return phases

    @property
    def physical_calls(self) -> int:
        if self.physical_call_accounting is not None:
            return int(self.physical_call_accounting["physical_calls"])
        return sum(1 for call in self.calls if not call.replayed)

    @property
    def logical_stage_count(self) -> int:
        return len(self.logical_stages)

    @property
    def input_tokens(self) -> int:
        return sum(call.input_tokens for call in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(call.output_tokens for call in self.calls)

    def per_stage(self) -> dict[str, int]:
        if self.physical_call_accounting is not None:
            return dict(self.physical_call_accounting["per_stage"])
        out: dict[str, int] = {}
        for call in self.calls:
            if call.replayed:
                continue
            out[call.logical_stage] = out.get(call.logical_stage, 0) + 1
        return out


# THE THREE MEDIA STATES, AND WHY THE SERVER OWNS THEM.
#
# An exercise and its demonstration video are different things, and conflating
# them has cost this system twice: once when a boolean "has video" collapsed
# "this movement needs no demonstration" and "this movement wants one and we do
# not have it" into the same answer, and once when video status became the
# primary sort of the candidate pool, so the patient got the exercises that had
# footage rather than the exercises they needed.
#
# So media is bound HERE, after authoring, from the registry row — never chosen
# by the model, which is not even told which exercises have video. There are
# exactly three legitimate outcomes:
#
#   BOUND         the registry holds a verified video: the exact canonical URL.
#   NOT_REQUIRED  the registry says this movement needs no demonstration:
#                 video is null, and that null is a real answer.
#   DOCTOR_MAY_ADD a demonstration would help and we do not have one — including
#                 every exercise the model authored that the catalog does not
#                 hold. The exercise is KEPT. The doctor may add a URL through
#                 the existing ingest, preview and confirm workflow before
#                 approving.
MEDIA_STATES: tuple[str, ...] = ("BOUND", "NOT_REQUIRED", "DOCTOR_MAY_ADD")

# How each maps onto the vocabulary the delivered plan already uses. The
# delivered set cannot tell "we have none and a doctor may add one" from "we
# have none", so the ledger keeps the distinction and the plan carries the word
# the screen knows.
_DELIVERED_MEDIA_STATE: dict[str, str] = {
    "BOUND": "available",
    "NOT_REQUIRED": "not_required",
    "DOCTOR_MAY_ADD": "unavailable",
}

# A-CLIN-2 fix round 1, ruling 4: this message reaches the doctor, not just an
# operator, so it is honest in the plan's own language rather than the
# operator English every other `technical_failure` dict in this module
# carries. Keyed by the delivered languages' two-letter family (uz-cyrl folds
# to uz); an unmapped language gets the English text rather than nothing.
_REGISTRY_POOL_EMPTY_MESSAGES: dict[str, str] = {
    "en": (
        "No exercise in the library matches this case yet, so a plan cannot "
        "be generated until exercises are added."
    ),
    "ru": (
        "В библиотеке пока нет упражнений, подходящих для этого случая, "
        "поэтому план не может быть сформирован, пока упражнения не будут "
        "добавлены."
    ),
    "uz": (
        "Ushbu holatga mos keladigan mashq kutubxonada hozircha topilmadi, "
        "shuning uchun mashqlar qo'shilmaguncha reja tuzib bo'lmaydi."
    ),
}

# Required presence is separate from clinical verification coverage below.
# Optional sections need no invented padding, but any content the author does
# supply must receive its own verdict, including the reason for an omission.
# These are the sections a delivered plan must carry in the production shape.
# Layer 2 authors the delivered schema directly, so these are its field names
# rather than a private vocabulary something later translates.
REQUIRED_PLAN_SECTIONS: tuple[str, ...] = (
    "phases",
    "medication_schedule",
    "drug_interactions",
    "safety_alerts",
)

# Of those, the ones an empty list cannot answer.
#
# An empty required phase or safety section is not usable. Optional disclosures
# remain optional; clinical coverage does not make an empty list an instruction
# or require the author to manufacture content to fill it.
NON_EMPTY_PLAN_SECTIONS: tuple[str, ...] = (
    "phases",
    "safety_alerts",
)

# Scalars the delivered plan must carry, checked separately because a string is
# not a list and "present but blank" is not an answer for any of them.
REQUIRED_PLAN_SCALARS: tuple[str, ...] = ("plan_metadata",)
# A SECTION THE VERIFIER EMPTIED IS THE DOCTOR'S TO WRITE, NOT A LOST PLAN.
# Withholding an unsupported safety sentence is the system working; throwing
# away the two phases and four exercises beside it is not (staging job
# 7b339519, 2026-09-07). The section is delivered empty with the reason
# stated, and approval is refused until the doctor writes it. `phases` is
# not among them: a plan with no exercises leaves a doctor nothing to
# complete.
DOCTOR_COMPLETABLE_SECTIONS: frozenset[str] = frozenset({"safety_alerts"})


class RegistryTranslationUnavailable(ValueError):
    """A selected canonical exercise lacks a valid stored target translation."""


def bind_media(
    plan: dict[str, Any],
    registry: dict[str, RegistryExercise],
    target_language: str = "",
    *,
    include_media: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, str]]]:
    """Attach the registry's own name, evidence and video to every exercise.

    Returns the plan, the media ledger and the list of names rebound to the
    registry, so a reviewer can see every server-owned decision and its reason
    without re-deriving it.
    """
    from app.core.registry_media_authority import recorded_review
    rebound: list[dict[str, str]] = []
    # A DEEP COPY, BECAUSE BINDING WRITES INTO THE EXERCISES.
    #
    # The plan arrives from the provider and belonged to the caller. A shallow
    # copy shares the phases, so binding wrote `video` and `media_state` into
    # the caller`s own object — harmless in production, where every response is
    # fresh, and immediately visible under test, where a scripted response is
    # reused: the second run received a plan already carrying media and was
    # correctly refused for carrying media the author must not choose. Anything
    # that replays a recorded response hits the same thing.
    plan = json.loads(json.dumps(plan))
    bindings: list[dict[str, Any]] = []
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            path = f"phases.{phase_index}.exercises.{exercise_index}"
            # The delivered shape names it `exercise_id`; the earlier private
            # shape called it `registry_id`. Both are read so a plan authored
            # either way binds correctly.
            registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
            row = registry.get(registry_id) if registry_id else None
            # These are server-owned provenance fields, derived from the
            # actual offered registry row rather than an authored default.
            if row is not None:
                # THE REGISTRY'S OWN NAME AND ITS OWN EVIDENCE, NOT THE MODEL'S.
                # `exercise_library.display_name` is curated and reviewed in
                # four languages; a model translating it again per run is the
                # static translation the mandate forbids, and it produced a
                # different Uzbek name from the registry's on 6 of 6 exercises
                # (production job 43a8992) and a different Russian name on 6 of
                # 6 (staging 1f0ab329). The grade and source travelled as null
                # on every delivered exercise for the same reason: nothing
                # copied them off the row.
                canonical = registry_display_name(row, target_language)
                if canonical is None:
                    raise RegistryTranslationUnavailable(
                        f"Canonical translation unavailable: {row.exercise_id} ({target_language or 'en'}); registry review is required."
                    )
                # A REBIND IS A REPLACEMENT OF TEXT, NEVER THE FILLING OF AN
                # EMPTY FIELD. The final bind's caller stops the job when the
                # ledger says canonical text changed after verification, which
                # is right for a rewrite. An empty field filled with the
                # registry's own stored text is not a rewrite: a draft
                # exercise (draft_exercise) withholds the author's fields and
                # the final bind then restored the registry instruction — and
                # recorded it as a change, so every job with a draft failed
                # REGISTRY_BINDING_MISSING (staging jobs 1381f597, aa9592cf,
                # 2026-09-29). Only a non-empty `was` is a rebind.
                if canonical and str(exercise.get("name") or "").strip() != canonical:
                    was = str(exercise.get("name") or "").strip()
                    if was:
                        rebound.append(
                            {"exercise_id": row.exercise_id, "was": was, "now": canonical}
                        )
                    exercise["name"] = canonical
                # THE REGISTRY'S OWN INSTRUCTIONS, FOR THE SAME REASON.
                # Every canonical exercise carries reviewed four-language
                # "how to perform" text (catalogue v1143). The author used to
                # rewrite it on every plan in the patient's language: output
                # tokens and author latency spent re-translating owned content,
                # and wrong-script prose that then cost a repair call. The
                # stored text is bound here, before verification, so the
                # verifier judges exactly what the patient will read. The
                # patient-specific adaptation lives in notes/precautions.
                stored = stored_instruction(getattr(row, "instructions", None), target_language)
                if stored and str(exercise.get("instructions") or "").strip() != stored:
                    was = str(exercise.get("instructions") or "").strip()
                    if was:
                        rebound.append(
                            {
                                "exercise_id": row.exercise_id,
                                "field": "instructions",
                                "was": was,
                                "now": stored,
                            }
                        )
                    exercise["instructions"] = stored
                if not include_media:
                    continue
                if not str(exercise.get("evidence_source") or "").strip() and getattr(
                    row, "evidence_source", None
                ):
                    exercise["evidence_source"] = row.evidence_source
                if not str(exercise.get("evidence_level") or "").strip() and getattr(
                    row, "evidence_level", None
                ):
                    exercise["evidence_level"] = row.evidence_level
            if not include_media:
                continue
            exercise["exercise_id"] = row.exercise_id if row is not None else None
            exercise["origin"] = "registry" if row is not None else "ai_suggested"
            exercise["ai_suggested"] = row is None
            if row is None:
                state, url, reason = (
                    "DOCTOR_MAY_ADD",
                    None,
                    "no canonical registry entry is bound to this authored task",
                )
            elif str(row.video_status or "") == "not_required":
                state, url, reason = (
                    "NOT_REQUIRED",
                    None,
                    "the registry states this movement needs no demonstration",
                )
            elif row.has_verified_video and row.video_url and recorded_review(getattr(row, "video_content_review", None)):
                state, url, reason = ("BOUND", row.video_url, "canonical registry video")
            else:
                state, url, reason = (
                    "DOCTOR_MAY_ADD",
                    None,
                    f"registry video state {row.video_status or 'unknown'!r}",
                )
            # THE DELIVERED VOCABULARY, ON THE DELIVERED FIELDS.
            #
            # The plan the doctor and patient read already has `video_url` and a
            # `media_state` of available / not_required / unavailable. Writing
            # this module's own three names onto it would produce an artifact
            # the plan model rejects and the screen cannot render, so the
            # binding speaks the delivered language here and keeps its own
            # richer distinction in the ledger below — where DOCTOR_MAY_ADD says
            # what "unavailable" does not: that a doctor can still supply one.
            exercise["video_url"] = url
            exercise["media_state"] = _DELIVERED_MEDIA_STATE[state]
            exercise["has_video"] = bool(url)
            bindings.append(
                {
                    "claim_path": path,
                    "registry_id": registry_id or None,
                    "registry_version": getattr(row, "registry_version", None),
                    "registry_content_sha256": getattr(row, "registry_content_sha256", None),
                    "media_state": state,
                    "video": url,
                    "reason": reason,
                }
            )
            if row is not None and state == "BOUND":
                from app.features.plan_generation.application.media_binding import exercise_fingerprint
                bindings[-1]["registry_content_review"] = dict(row.video_content_review)
                # Stable reviewed asset identity, independent of the temporary
                # transport query appended when the catalogue row is offered.
                bindings[-1]["canonical_video_url"] = row.video_content_review["video_url"]
                bindings[-1]["bound_exercise_fingerprint"] = exercise_fingerprint(exercise)
            elif row is not None and getattr(row, "video_review_candidate_url", None):
                bindings[-1]["preview_candidate_url"] = row.video_review_candidate_url
                bindings[-1]["reason_code"] = "REGISTRY_MEDIA_CONTENT_REVIEW_REQUIRED"
    return plan, bindings, rebound


def registry_binding_problems(plan: Mapping[str, Any]) -> list[str]:
    """Validate server-bound identity and explicit media, including external work.

    The catalogue is a subset: independently verified external exercises can
    reach doctor review without a canonical companion. Every exercise states
    whether it is canonical or authored; external work cannot impersonate a
    registry ID. Clinical support is enforced before this structural boundary.

    Fails CLOSED on the verdict: only the author's own abstention
    (`ABSTAINING_PLAN_VERDICTS`) is exempt, because an abstaining plan carries
    no phases by contract. Anything else -- proceed, caution, a missing
    verdict, or a value nothing here names -- is graded. A pipeline caller
    only ever reaches this with proceed/caution (`_run` checks
    `disposition == "PROCEED"` first), so the wider net matters for a direct
    caller of this pure function, not for production behaviour.
    """
    if str(plan.get("verdict") or "").lower() in ABSTAINING_PLAN_VERDICTS:
        return []
    problems: list[str] = []
    phases = [phase for phase in plan.get("phases") or [] if isinstance(phase, dict)]
    for index, phase in enumerate(phases):
        exercises = [e for e in phase.get("exercises") or [] if isinstance(e, dict)]
        for position, exercise in enumerate(exercises):
            origin = exercise.get("origin")
            registry_id = exercise.get("exercise_id")
            if (
                origin not in {"registry", "ai_suggested"}
                or (origin == "registry" and not registry_id)
                or (origin == "ai_suggested" and registry_id is not None)
            ):
                problems.append(f"phases.{index}.exercises.{position} has inconsistent exercise identity")
            if exercise.get("media_state") not in _DELIVERED_MEDIA_STATE.values():
                problems.append(f"phases.{index}.exercises.{position} states no media_state")
    if not any(phase.get("exercises") for phase in phases):
        problems.append("the plan prescribes no exercise")
    return problems


def unverified_plan_content(
    plan: Mapping[str, Any],
    verdicts: Sequence[Mapping[str, Any]],
    *,
    require_supported: bool = True,
) -> list[str]:
    """Plan content that no verdict covers.

    THE GAP THIS CLOSES. Layer 3 adjudicates STATEMENTS; the patient reads the
    PLAN. Nothing joined them, so an exercise sitting in the plan body that no
    statement mentioned was never adjudicated at all — and verification was
    structurally incapable of removing, altering or even flagging it. A deep
    loaded squat at five days after a knee replacement would have travelled all
    the way to the patient with a PROCEED beside it.

    The default checks support for delivery. Coverage accounting separately
    accepts any explicit adjudication: a rejection is an answer, not silence.
    Neither mode lets an ancestor verdict cover an individual exercise.
    """
    supported = {
        str(row.get("claim_path") or "")
        for row in verdicts or []
        if str(row.get("verdict") or "") == "SUPPORTED"
        or (
            not require_supported
            and str(row.get("verdict") or "")
            in {
                "UNSUPPORTED",
                "NOT_APPLICABLE",
                "PATIENT_FACT_MISMATCH",
                "REGISTRY_MISMATCH",
                "LANGUAGE_MEANING_ERROR",
                "CONTRADICTED",
                "INSUFFICIENT_INFORMATION",
                "POLICY_VIOLATION",
            }
        )
    }

    # Each server-enumerated unit is the exact clinical content sent as a
    # question. Neither one child answer nor a broad ancestor answer can stand
    # in for its own verdict; both can leave sibling instructions unchecked.
    return [path for path in consequential_plan_leaves(plan) if path not in supported]


def verification_review_items(
    plan: Mapping[str, Any], verdicts: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Keep the actual rejection and requested clarification beside its draft item.

    This is review data, never a deliverable or permission to use the rejected
    instruction. No model prose is turned into a new patient fact.
    """
    issues: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in verdicts:
        verdict = str(row.get("verdict") or "")
        path = str(row.get("claim_path") or "")
        if verdict == "SUPPORTED" or not path or path in seen:
            continue
        seen.add(path)
        parts = path.split(".")
        label = path.replace("_", " ")
        # The item's own text, in the plan's language, so a doctor can tell
        # which item this is without an English wrapper (typed holds).
        # One rule for naming an item, shared with every finding (domain/finding_subjects).
        subject = (subject_at(path, plan=plan) or {}).get("text", "")
        if len(parts) >= 4 and parts[0] == "phases" and parts[2] == "exercises" and parts[1].isdigit():
            label = f"Phase {int(parts[1]) + 1}: {subject or 'exercise'}"
        issues.append(
            {
                "claim_path": path,
                "label": label,
                "subject": subject,
                "verdict": verdict,
                "reason_codes": list(row.get("reason_codes") or []),
                "source_ids": list(row.get("source_ids") or []),
                "requested_clarification": str(row.get("repair_instruction") or "").strip(),
                "automatic_repair_allowed": bool(
                    row.get("repairable") is True and verdict in REPAIRABLE_VERDICTS
                ),
            }
        )
    return issues


_NON_CLINICAL_PLAN_FIELDS = frozenset(
    {"verdict", "decision", "output_language", "actions", "claim_provenance", "untranslated_terms"}
)
# Any source identifier an artifact can name: a PubMed id, a DOI, a policy
# reference or a registry id.
_IDENTIFIER = re.compile(
    r"(?:PMID:?\s*)?(\d{7,8})|(10\.\d{4,9}/[^\s\"\']+)|((?:policy|guideline):[a-z0-9:._-]+)|([A-Z][A-Z0-9]{2,}_[A-Z0-9_]{3,})",
    re.IGNORECASE,
)
_PATIENT_IDENTITY_METADATA = frozenset({"patient_name", "patient_id"})
# Calendar bookkeeping the scheduler reads. It STAYS a verified claim (complete
# clinical coverage: an authored field nobody adjudicated never proceeds, and
# zero is content), but the verifier is told what each field means, because
# `post_discharge_cap_weeks` (0 = no separate cap) went out with no semantics,
# came back INSUFFICIENT_INFORMATION ("field semantics undefined") and, being
# unrepairable, cancelled the one bounded repair for the three repairable
# findings beside it (production job bab41339, 2026-09-06). An
# INSUFFICIENT_INFORMATION verdict on one of these three paths is re-classed
# as a repairable UNSUPPORTED: the bounded repair can set a calendar value
# consistently with the plan, and the repaired leaf is re-verified.
_SCHEDULING_METADATA = frozenset({"start_date", "post_discharge_cap_weeks", "reward_day"})
# THE TIMELINE IS GROUNDED ONCE. `plan_metadata.total_duration_weeks` is the
# one clinical claim about the programme's length: the author cites the
# evidence for it once, the verifier judges it once. Everything else about
# the calendar is structure the server derives from it (`derive_timeline`)
# and never puts to the verifier: the total in days, a single phase's days,
# and the per-phase day counts a multi-phase author states as numbers.
# Measured on staging (61 author responses, 2026-09-29): four duration
# statements per plan restating one evidence fact were 8.5% of the author's
# output, and thirteen jobs were lost to "states no length" when one of the
# four was refused and pruned.
TIMELINE_CLAIM_PATH = "plan_metadata.total_duration_weeks"
_DERIVED_TIMELINE_PHASE_FIELDS = frozenset({"duration", "duration_days"})
_DERIVED_TIMELINE_METADATA_FIELDS = frozenset({"total_duration_days"})
TIMELINE_RULE_TOTAL_DAYS = "server:total-days-from-weeks"
TIMELINE_RULE_SINGLE_PHASE = "server:single-phase-days-from-total"
TIMELINE_RULE_PHASE_AUTHORED = "server:phase-days-as-authored"
TIMELINE_RULE_PHASE_PROSE = "server:phase-days-from-duration-span"
TIMELINE_RULE_TOTAL_FROM_PHASES = "server:total-from-phase-days"


def timeline_paths(plan: Any) -> list[str]:
    """Every timeline path of this plan: the one claim and its derived structure."""
    paths = [TIMELINE_CLAIM_PATH, "plan_metadata.total_duration_days"]
    for index, _ in enumerate((plan or {}).get("phases") or [] if isinstance(plan, dict) else []):
        paths.extend([f"phases.{index}.duration", f"phases.{index}.duration_days"])
    return paths


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 0 < int(value) <= 2_147_483_647:
        return int(value)
    return None


def derive_timeline(plan: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The plan with its day counts derived from the grounded weeks, and the record.

    Deterministic, and applied to the plan before it is verified and again
    after the bounded repair, so the numbers the schedule reads always follow
    the one claim the verifier judged:

    - `plan_metadata.total_duration_days` = total_duration_weeks * 7;
    - a single phase's `duration_days` = that total (the phase IS the programme);
    - a multi-phase plan keeps each phase's authored `duration_days` (the
      prose span is only read when the number is missing; Uzbek spans such as
      "1–3-ҳафталар" do not parse, job 66dccc40), and the split is checked
      against the total: a mismatch is a problem the doctor settles, never a
      reason to prune;
    - a missing total is derived from the phases and reported as a problem.

    The record names the claim, every timeline path, the rule that produced
    each derived value, and the problems found. Nothing here is a clinical
    judgment; the clinical judgment is the verifier's verdict on the claim.
    """
    from app.services.prescription_time import exact_duration_days

    body = json.loads(json.dumps(plan or {}))
    record: dict[str, Any] = {
        "claim_path": TIMELINE_CLAIM_PATH,
        "paths": timeline_paths(body),
        "derived": {},
        "problems": [],
    }
    if not isinstance(body, dict):
        return body, record
    metadata = body.get("plan_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        body["plan_metadata"] = metadata
    phases = [phase for phase in (body.get("phases") or []) if isinstance(phase, dict)]
    weeks = _positive_int(metadata.get("total_duration_weeks"))

    phase_days: list[int | None] = []
    for index, phase in enumerate(phases):
        authored = _positive_int(phase.get("duration_days"))
        if authored is not None:
            phase_days.append(authored)
            record["derived"][f"phases.{index}.duration_days"] = TIMELINE_RULE_PHASE_AUTHORED
            continue
        parsed = exact_duration_days(str(phase.get("duration") or ""), ordinal_span=True)
        phase_days.append(parsed)
        if parsed is not None:
            phase["duration_days"] = parsed
            record["derived"][f"phases.{index}.duration_days"] = TIMELINE_RULE_PHASE_PROSE

    if weeks is None:
        if phases and all(days is not None for days in phase_days):
            total_days = sum(days for days in phase_days if days is not None)
            weeks = max(1, -(-total_days // 7))
            metadata["total_duration_weeks"] = weeks
            metadata["total_duration_days"] = total_days
            record["derived"][TIMELINE_CLAIM_PATH] = TIMELINE_RULE_TOTAL_FROM_PHASES
            record["derived"]["plan_metadata.total_duration_days"] = TIMELINE_RULE_TOTAL_FROM_PHASES
        record["problems"].append("TOTAL_NOT_AUTHORED")
    else:
        total_days = weeks * 7
        metadata["total_duration_days"] = total_days
        record["derived"]["plan_metadata.total_duration_days"] = TIMELINE_RULE_TOTAL_DAYS
        if len(phases) == 1:
            phases[0]["duration_days"] = total_days
            phase_days = [total_days]
            record["derived"]["phases.0.duration_days"] = TIMELINE_RULE_SINGLE_PHASE
        elif phases and all(days is not None for days in phase_days):
            if sum(days for days in phase_days if days is not None) != total_days:
                record["problems"].append("PHASE_SPLIT_DOES_NOT_MATCH_TOTAL")
    if any(days is None for days in phase_days):
        record["problems"].append("PHASE_LENGTH_UNREADABLE")
    return body, record


_DOSE_RANGE_FIELDS: tuple[tuple[str, str], ...] = (
    ("sets", "sets"),
    ("reps", "reps"),
    ("hold_seconds", "hold"),
    ("duration_minutes", "duration"),
    ("days_per_week", "days"),
    ("rest_seconds", "rest"),
)


def _range_bound(ranges: Mapping[str, Any], key: str, side: str) -> int | float | None:
    for name in (f"{key}_{side}", f"{key}_seconds_{side}", f"{key}_minutes_{side}"):
        value = ranges.get(name)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                continue
    return None


# A REFUSED REGISTRY EXERCISE IS THE DOCTOR'S DRAFT, NOT A LOST PLAN.
#
# The exercise is one verification leaf, so a verdict against the author's
# advisory prose inside it (a "stop above 3/10" threshold, a generic "do not
# perform with new swelling", "agree with the physician before progressing")
# used to withhold the whole exercise, whose identity and dose the registry
# row itself supports. Staging job 00bdaa68 (2026-09-29) lost all three
# registry exercises that way and failed "exercises is empty"; job f877d26c
# lost its only one to INSUFFICIENT_INFORMATION before the repair could run.
# For an exercise bound to a registry row with a dose inside the row's range,
# an UNSUPPORTED, INSUFFICIENT_INFORMATION or unanswered verdict now withholds
# the author's advisory fields and keeps the exercise as a draft the doctor
# confirms before approval (approval_use_case). A refuted exercise
# (CONTRADICTED, PATIENT_FACT_MISMATCH, REGISTRY_MISMATCH, POLICY_VIOLATION,
# NOT_APPLICABLE), an out-of-range dose, or an exercise with no registry row
# is removed exactly as before.
EXERCISE_DRAFT_WITHHELD_FIELDS: tuple[str, ...] = (
    "notes",
    "monitoring",
    "progression",
    "regression",
    "contraindications",
    "precautions",
    "stop_if_pain_exceeds",
    "instructions",
)
_DRAFTABLE_VERDICTS = frozenset({"UNSUPPORTED", "INSUFFICIENT_INFORMATION", "NO_VERDICT"})


def _dose_outside_range(exercise: Mapping[str, Any], row: RegistryExercise) -> list[str]:
    """The prescribed dose fields that fall outside the registry row's range."""
    ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
    outside: list[str] = []
    for field_name, range_key in _DOSE_RANGE_FIELDS:
        raw = exercise.get(field_name)
        value: int | float | None
        if isinstance(raw, bool):
            value = None
        elif isinstance(raw, (int, float)):
            value = raw
        elif isinstance(raw, str):
            match = re.search(r"\d+(?:[.,]\d+)?", raw)
            value = float(match.group(0).replace(",", ".")) if match else None
        else:
            value = None
        if value is None:
            continue
        low = _range_bound(ranges, range_key, "min")
        high = _range_bound(ranges, range_key, "max")
        if low is not None and value < low:
            outside.append(f"{field_name} {raw} < {low:g}")
        if high is not None and value > high:
            outside.append(f"{field_name} {raw} > {high:g}")
    return outside


def _dose_registry_supported(exercise: Mapping[str, Any], row: RegistryExercise) -> bool:
    """True when the prescribed dose is the registry's: inside its stated range,
    or equal to its default where the row states no range for that field.

    A row with no range and no default for a field leaves that field free. A
    dose the row neither ranges nor defaults to (999 repetitions against a
    default of 10) is the author's number, not the registry's, and an
    exercise carrying it is not a draft the registry stands behind.
    """
    if _dose_outside_range(exercise, row):
        return False
    ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
    defaults = {"sets": row.default_sets, "reps": row.default_reps, "hold_seconds": row.default_hold}
    for field_name, range_key in _DOSE_RANGE_FIELDS:
        raw = exercise.get(field_name)
        if raw is None or isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            continue
        if _range_bound(ranges, range_key, "min") is not None or _range_bound(ranges, range_key, "max") is not None:
            continue
        default = defaults.get(field_name)
        if default in (None, ""):
            continue
        prescribed = re.search(r"\d+(?:[.,]\d+)?", str(raw))
        stated = re.search(r"\d+(?:[.,]\d+)?", str(default))
        if prescribed is None or stated is None:
            continue
        if float(prescribed.group(0).replace(",", ".")) != float(stated.group(0).replace(",", ".")):
            return False
    return True


def routing_summary(outcome: "CandidateOutcome") -> dict[str, Any]:
    """Which model served which layer, from the calls themselves.

    One row per operation (calls, models, provider, latency), one per aborted
    stage, the complexity class and its drivers, and - when a provider served
    a call on a tier other than the one asked for - `service_tier_mismatches`,
    the plan-side record of the `llm_service_tier_mismatch` log line.
    """
    from app.features.plan_generation.application.service_tiers import service_tiers_match

    routing: dict[str, Any] = {}
    for call in outcome.calls:
        row = routing.setdefault(
            call.operation or call.logical_stage,
            {
                "layer": call.logical_stage,
                "calls": 0,
                "models": [],
                "provider": "",
                "latency_ms": 0,
            },
        )
        row["calls"] += 1
        row["latency_ms"] += int(call.latency_ms or 0)
        if call.model and call.model not in row["models"]:
            row["models"].append(call.model)
        if call.provider and not row["provider"]:
            row["provider"] = call.provider
        # A call served on a tier other than the one requested is named on
        # the plan's routing record (llm_service_tier_mismatch in the log).
        if (
            call.service_tier_requested
            and call.service_tier_returned
            and not service_tiers_match(call.provider, call.service_tier_requested, call.service_tier_returned)
        ):
            routing.setdefault("service_tier_mismatches", []).append(
                {
                    "operation": call.operation or call.logical_stage,
                    "model": call.model,
                    "requested": call.service_tier_requested,
                    "returned": call.service_tier_returned,
                }
            )
    for attempt in outcome.aborted_attempts:
        key = f"aborted:{attempt['stage']}"
        row = routing.setdefault(
            key,
            {
                "layer": attempt["stage"],
                "calls": 0,
                "models": [],
                "provider": "",
                "latency_ms": 0,
            },
        )
        row["calls"] += 1
        row["latency_ms"] += int(attempt.get("latency_ms") or 0)
        if attempt.get("model") and attempt["model"] not in row["models"]:
            row["models"].append(attempt["model"])
        row["outcome"] = attempt.get("outcome")
    routing["complexity_class"] = outcome.complexity_class
    routing["budget_drivers"] = list(outcome.budget_drivers)
    return routing


def draft_exercise(
    exercise: Mapping[str, Any], *, registry_instruction: str | None = None
) -> dict[str, Any]:
    """The exercise with the author's advisory prose withheld; identity and dose kept.

    `registry_instruction` is the registry row's own stored "how to perform"
    text in the plan's language. It is server-owned, bound before verification
    and judged by the verifier as what the patient reads, so a draft keeps it:
    only an author-written instruction (no stored text) is withheld.
    """
    drafted = dict(exercise)
    for key in EXERCISE_DRAFT_WITHHELD_FIELDS:
        if key not in drafted:
            continue
        if key == "instructions" and registry_instruction:
            drafted[key] = registry_instruction
            continue
        drafted[key] = None if key in {"stop_if_pain_exceeds", "instructions"} else ""
    return drafted


def _refusal_class(path: str, verdicts: Sequence[Mapping[str, Any]]) -> str:
    refused = [
        str(row.get("verdict") or "")
        for row in verdicts
        if str(row.get("claim_path") or "") == path
        and str(row.get("verdict") or "") not in {"", "SUPPORTED"}
    ]
    return refused[-1] if refused else "NO_VERDICT"


def draftable_exercise_refusals(
    plan: Any,
    registry: Mapping[str, RegistryExercise],
    verdicts: Sequence[Mapping[str, Any]],
    refused: Iterable[str],
    reasons: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Which refused exercise paths can be delivered as doctor drafts, and why.

    A repair the recheck found to CONTRADICT a verified neighbour is a
    refutation, not a gap in support, and stays withheld.
    """
    drafts: dict[str, dict[str, Any]] = {}
    if not isinstance(plan, dict):
        return drafts
    for path in refused:
        if not re.fullmatch(r"phases\.\d+\.exercises\.\d+", path):
            continue
        if "CONTRADICTS" in str((reasons or {}).get(path) or ""):
            continue
        _, phase_index, _, exercise_index = path.split(".")
        phases = plan.get("phases") or []
        if int(phase_index) >= len(phases):
            continue
        exercises = (phases[int(phase_index)] or {}).get("exercises") or []
        if int(exercise_index) >= len(exercises):
            continue
        exercise = exercises[int(exercise_index)]
        if not isinstance(exercise, dict):
            continue
        registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
        row = registry.get(registry_id) if registry_id else None
        if row is None:
            continue
        if not _dose_registry_supported(exercise, row):
            continue
        verdict = _refusal_class(path, verdicts)
        if verdict not in _DRAFTABLE_VERDICTS:
            continue
        drafts[path] = {
            "registry_id": row.exercise_id,
            "verdict": verdict,
            "withheld_fields": [
                key
                for key in EXERCISE_DRAFT_WITHHELD_FIELDS
                if key in exercise and exercise.get(key) not in (None, "", [], {})
            ],
        }
    return drafts


def registry_support_statements(
    plan: Any, registry: Mapping[str, RegistryExercise]
) -> list[dict[str, Any]]:
    """The REGISTRY support row for every exercise bound to a registry row.

    THE SERVER KNOWS THE REGISTRY; IT DOES NOT PAY THE AUTHOR TO REPEAT IT.
    Every one of the 155 registry-bound exercises in 61 staging plans carried
    an author statement saying the dose sits within the registry's range,
    5.5% of the author's output (2026-09-29). The row and the prescribed dose
    are both in the server's hands, so the comparison is made here, stated as
    fact either way, and attached to the exercise leaf as support. The
    verifier still judges the leaf; an out-of-range dose is reported, never
    hidden. The author's own statement for a registry exercise, when it writes
    one, carries only what is specific to this Patient.
    """
    def _num(value: Any) -> int | float | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            match = re.search(r"\d+(?:[.,]\d+)?", value)
            if match:
                return float(match.group(0).replace(",", "."))
        return None

    rows: list[dict[str, Any]] = []
    if not isinstance(plan, dict):
        return rows
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            registry_id = str(exercise.get("exercise_id") or exercise.get("registry_id") or "")
            row = registry.get(registry_id) if registry_id else None
            if row is None:
                continue
            prescribed = []
            outside = []
            ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
            for field_name, range_key in _DOSE_RANGE_FIELDS:
                value = _num(exercise.get(field_name))
                if value is None:
                    continue
                prescribed.append(f"{field_name} {exercise.get(field_name)}")
                low = _range_bound(ranges, range_key, "min")
                high = _range_bound(ranges, range_key, "max")
                if low is not None and value < low:
                    outside.append(f"{field_name} {exercise.get(field_name)} < {low:g}")
                if high is not None and value > high:
                    outside.append(f"{field_name} {exercise.get(field_name)} > {high:g}")
            frequency = str(exercise.get("frequency") or "").strip()
            if frequency:
                prescribed.append(f"frequency {frequency}")
            stated_range = ", ".join(
                f"{key} {value}" for key, value in sorted(ranges.items()) if value not in (None, "")
            )
            defaults = ", ".join(
                f"{label} {value}"
                for label, value in (
                    ("default sets", row.default_sets),
                    ("default reps", row.default_reps),
                    ("default hold", row.default_hold),
                    ("default frequency", row.default_frequency),
                )
                if value not in (None, "")
            )
            if outside:
                verdict = "prescribed dose outside the registry range: " + "; ".join(outside)
            elif ranges and prescribed:
                verdict = "prescribed dose within the registry range"
            elif prescribed:
                verdict = "the registry row states no dosage range; prescribed dose compared to its defaults"
            else:
                verdict = "no numeric dose prescribed"
            text = (
                f"Registry {row.exercise_id} ({row.canonical_name}): prescribed "
                + (", ".join(prescribed) or "no numeric dose")
                + "; registry range "
                + (stated_range or "not stated")
                + (f"; {defaults}" if defaults else "")
                + f"; {verdict}."
            )
            rows.append(
                {
                    "claim_path": f"phases.{phase_index}.exercises.{exercise_index}",
                    "text": text,
                    "provenance": {"channel": "REGISTRY", "registry_id": row.exercise_id},
                    "support_state": "SUPPORTED",
                    "server_built": True,
                }
            )
    return rows
PLAN_FIELD_SEMANTICS: dict[str, str] = {
    "plan_metadata.start_date": (
        "Calendar start of the programme (ISO date). Consistent when it is on or "
        "after the last documented clinical date; needs no external evidence. "
        "Null means an unscheduled draft requiring the doctor's date before approval. "
        "Policy effective dates do not establish this patient's programme start."
    ),
    "plan_metadata.post_discharge_cap_weeks": (
        "Calendar bookkeeping: weeks after discharge the schedule may run when the "
        "record states such a limit; 0 means no separate cap and the plan follows "
        "total_duration_weeks. Consistent when it does not contradict "
        "total_duration_weeks; needs no external evidence."
    ),
    "plan_metadata.reward_day": (
        "Optional fixed weekly lighter/rest day. Consistent when it does not "
        "contradict the exercise frequencies; empty is a valid value."
    ),
}


def _has_clinical_content(value: Any) -> bool:
    """Ignore empty optional structure without dropping zero or false limits."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_clinical_content(child) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_clinical_content(child) for child in value)
    return True


def attribute_aborted_seconds(
    segments: Mapping[str, float],
    aborted: Sequence[Mapping[str, Any]],
    wall_seconds: float | None,
) -> dict[str, float]:
    """Give an aborted dispatch its own line in the timeline, and re-close it.

    The run's timeline is finalised before the spend ledger is read, so when
    the aborted attempts became known there was nothing left to add them to:
    production job a3136223 (2026-09-07) reported `unexplained: 0` from the call
    budget and 122.6 s of `unattributed` in the same artifact, for one aborted
    layer-1 dispatch. Two accounts of one run, disagreeing again, in a fix
    written to stop exactly that.

    Pure, so the arithmetic can be asserted without a provider: the bench chain
    has no call recorder and therefore cannot produce a ledger entry at all.
    """
    out = dict(segments)
    if not aborted or not out:
        return out
    for attempt in aborted:
        stage = attempt.get("stage") or "unknown"
        # Verify's own key is already the wall clock around its gather
        # (RC-11 fix round 2), which already spans any aborted leg inside a
        # batch's own recovery loop -- adding it again here would double-book
        # it, the same overlapped-time problem that key exists to avoid.
        if stage == "verify_complete_artifact":
            continue
        key = f"llm:aborted:{stage}"
        out[key] = round(out.get(key, 0.0) + int(attempt.get("latency_ms") or 0) / 1000, 3)
    out.pop("unattributed", None)
    out["unattributed"] = round(max(0.0, float(wall_seconds or 0.0) - sum(out.values())), 3)
    return out


def claim_neighbourhood(path: str) -> str:
    """The part of the artifact a change to `path` can affect, from structure.

    This is tree shape, not clinical meaning: nothing here knows what a phase
    is. An item of a top-level section belongs to that section
    (`safety_alerts.4` -> `safety_alerts`); anything inside an indexed member of
    a collection belongs to that member (`phases.0.exercises.3` -> `phases.0`),
    so a changed dose is re-read against the rest of its own phase.
    """
    from .disclosure_localization import PREFIX as DISCLOSURE_PREFIX

    # Source-localization claims are server-owned map entries with immutable,
    # independent source identities. Their opaque IDs are not array indexes.
    # Collapsing them to "statements" rechecked every unrelated translation.
    if str(path).startswith(DISCLOSURE_PREFIX):
        return str(path)
    segments = str(path).split(".")
    for index in range(len(segments) - 2, 0, -1):
        if segments[index].isdigit():
            return ".".join(segments[: index + 1])
    return segments[0]


def align_assessment_quotes(
    assessment: Mapping[str, Any],
    sources: Mapping[str, str],
    issues: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """Realign the quotations a validator rejected, in place, with no call.

    Only quotations change. Every other field of every fact is carried through
    untouched, and a fact whose quotation cannot be aligned is left exactly as
    it was so the existing drop-and-disclose path still handles it.
    """
    facts = list(assessment.get("facts") or [])
    if not facts:
        return dict(assessment), []
    aligned: list[str] = []
    for item in issues:
        if str(item.get("code") or "") != "SOURCE_QUOTE_MISMATCH":
            continue  # an unknown source or a missing quote is not a slip
        found = re.search(r"facts\[(\d+)\]", str(item.get("path") or ""))
        if not found:
            continue
        index = int(found.group(1))
        if index >= len(facts):
            continue
        fact = facts[index]
        source = sources.get(str(fact.get("source_id") or ""))
        if not source:
            continue
        snapped = align_source_quote(str(fact.get("source_quote") or ""), source)
        if not snapped:
            continue
        facts[index] = {**fact, "source_quote": snapped}
        aligned.append(str(item.get("path")))
    if not aligned:
        return dict(assessment), []
    return {**assessment, "facts": facts}, aligned


def retrieval_group_key(query: Mapping[str, Any]) -> tuple[Any, ...]:
    """What makes two planned evidence questions the SAME search.

    Only the fields that reach the query the retriever builds. `query_id`,
    `domain`, `status`, `reason` and `origin_ids` are the planner's own
    bookkeeping — they never enter the search, so they must never split a group.
    """
    return (
        str(query.get("condition") or "").strip().lower(),
        str(query.get("search_condition") or "").strip().lower(),
        str(query.get("intervention") or "").strip().lower(),
        str(query.get("search_intervention") or "").strip().lower(),
        str(query.get("population") or "").strip().lower(),
        str(query.get("rehabilitation_phase") or "").strip().lower(),
        tuple(sorted(str(drug).strip().lower() for drug in (query.get("drugs") or []))),
    )


def cap_evidence_queries(
    planned: Sequence[dict[str, Any]], limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The queries of the first `limit` distinct searches, REQUIRED ones first.

    Grouped by `retrieval_group_key`, so two questions that are the same search
    count once. What is kept stays in the order layer 1 wrote it, because the
    pack order is part of two prompts.
    """
    ranked = sorted(planned, key=lambda q: str((q or {}).get("status")) != "REQUIRED")
    allowed: list[tuple[Any, ...]] = []
    for query in ranked:
        key = retrieval_group_key(query)
        if key not in allowed and len(allowed) < max(int(limit), 1):
            allowed.append(key)
    kept = [q for q in planned if retrieval_group_key(q) in allowed]
    dropped = [q for q in planned if retrieval_group_key(q) not in allowed]
    return kept, dropped


def recheck_scope(repaired: Sequence[str], kept_paths: Sequence[str]) -> list[str]:
    """What a bounded repair obliges the verifier to read a second time.

    The repaired claims themselves — a repair nobody checked is an unverified
    sentence in a delivered plan — and the claims sharing their node of the
    plan tree, which is where a changed dose can contradict something that was
    supported before.

    NOT the whole artifact. Ten staging runs re-adjudicated 466 claims here to
    find 0 refutations, while 22 unchanged claims came back with a different
    answer that the caller discards by policy in favour of the first verdict.
    Asking a question whose answer is decided in advance is the definition of a
    wasted call, and this one cost about a fifth of every repaired run.
    """
    from .disclosure_localization import PREFIX as DISCLOSURE_PREFIX

    if not repaired:
        return []
    roots = {claim_neighbourhood(path) for path in repaired}
    wanted = {str(path) for path in repaired}
    return [
        str(path)
        for path in kept_paths
        if str(path) in wanted
        or (
            not str(path).startswith(DISCLOSURE_PREFIX)
            and any(str(path) == root or str(path).startswith(root + ".") for root in roots)
        )
    ]


def consequential_plan_leaves(plan: Any, *, include_empty: bool = False) -> list[str]:
    """Server-enumerated clinical units, independent of required presence.

    A full exercise or top-level clinical section is one explicit question;
    phase headers/criteria and clinical metadata each have their own question.
    No optional text is invented. Only patient identity and workflow metadata
    are excluded, so a newly introduced clinical field defaults to verification.
    ``include_empty`` is only for idempotent structural pruning: a bounded
    repair can empty an existing clinical unit before its independent recheck.
    Empty units remain excluded from ordinary verification questions.
    """
    if not isinstance(plan, dict):
        return []
    leaves: list[str] = []
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for key, value in phase.items():
            # A phase's length is derived structure (`derive_timeline`): the
            # one timeline claim is `plan_metadata.total_duration_weeks`.
            if key in _DERIVED_TIMELINE_PHASE_FIELDS:
                continue
            if key not in {"phase_number", "exercises"} and (
                include_empty or _has_clinical_content(value)
            ):
                leaves.append(f"phases.{phase_index}.{key}")
        for exercise_index, _ in enumerate(phase.get("exercises") or []):
            leaves.append(f"phases.{phase_index}.exercises.{exercise_index}")
    metadata = plan.get("plan_metadata")
    if isinstance(metadata, dict):
        for key, value in metadata.items():
            if key in _DERIVED_TIMELINE_METADATA_FIELDS:
                continue
            if key not in _PATIENT_IDENTITY_METADATA and (
                include_empty or _has_clinical_content(value)
            ):
                leaves.append(f"plan_metadata.{key}")
    for key, value in plan.items():
        if key in _NON_CLINICAL_PLAN_FIELDS or key in {"phases", "plan_metadata"}:
            continue
        if not include_empty and not _has_clinical_content(value):
            continue
        # Medication attributes are separate assertions. A charted dose and
        # frequency do not establish an authored route, duration or instruction.
        # The verifier receives the full row as context, but must adjudicate
        # each populated field; a blanket row verdict cannot cover all fields.
        if key == "medication_schedule" and isinstance(value, list):
            for index, item in enumerate(value):
                if not isinstance(item, dict):
                    if include_empty or _has_clinical_content(item):
                        leaves.append(f"{key}.{index}")
                    continue
                # Inclusion on this schedule (including temporal status) is a
                # claim as well. Its verdict cannot cover the fields below.
                if include_empty or _has_clinical_content(item):
                    leaves.append(f"{key}.{index}")
                for field, content in item.items():
                    if field in {"evidence_pmids"}:
                        continue
                    if include_empty or _has_clinical_content(content):
                        leaves.append(f"{key}.{index}.{field}")
            continue
        # ONE LEAF PER ITEM OF A CLINICAL LIST. As one leaf per section, a
        # refusal of a single alert removed every alert, and `safety_alerts` is
        # a section a plan must have: seven runs were held on that arithmetic
        # (audit, 2026-09-06). The verifier already answers per sentence; the
        # server now asks per sentence, so a refusal costs the sentence.
        if isinstance(value, list) and len(value) > 1:
            for index, item in enumerate(value):
                if include_empty or _has_clinical_content(item):
                    leaves.append(f"{key}.{index}")
        else:
            leaves.append(key)
    return leaves


_BRACKET_INDEX = re.compile(r"\[(\d+)\]")


def canonical_claim_path(path: Any) -> str:
    """One spelling for a plan path, whatever the model wrote.

    Measured on staging (chain eef7c8cb -> 0fc424d0, 2026-09-05): the author
    wrote `plan.phases[0].exercises[0]`, `/plan/phases/0/exercises/0` and
    `phases.0.exercises.0` for the same leaf in consecutive rounds, so its
    support never landed on the leaf the server asked about and every
    exercise ended "uncovered". The server's form is dotted, zero-based,
    without a `plan` prefix: `phases.0.exercises.2`, `safety_alerts.1`,
    `medication_schedule.3`. A selector no path can resolve (`[*]`,
    `[name=...]`, `[0:2]`) is left as written and matches nothing.
    """
    text = str(path or "").strip()
    if not text:
        return ""
    text = text.replace("/", ".")
    text = _BRACKET_INDEX.sub(r".\1", text)
    text = re.sub(r"\.{2,}", ".", text).strip(".")
    if text == "plan":
        return ""
    if text.startswith("plan."):
        text = text[len("plan.") :]
    return text


def canonicalise_claim_paths(statements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Statements with canonical paths; the author's spelling is kept beside."""
    out: list[dict[str, Any]] = []
    for statement in statements:
        if not isinstance(statement, dict):
            continue
        original = str(statement.get("claim_path") or "")
        canonical = canonical_claim_path(original) or original
        row = dict(statement)
        row["claim_path"] = canonical
        if canonical != original:
            row["authored_claim_path"] = original
        out.append(row)
    return out


# CITATION SCOPE ONLY. A verdict whose every code is about WHICH ids should
# have been cited ("PROVENANCE_INCOMPLETE", "PROVENANCE_SCOPE_FACT-14") is a
# bookkeeping objection the server owns for a server leaf. The pattern used to
# accept any `<X>_DOES_NOT_ENTAIL_<Y>` code as well, and the verifier writes
# that shape for CONTENT refusals: "EVIDENCE_DOES_NOT_ENTAIL_SPECIFIC_CHEST_
# PAIN_STOP_CRITERION" (staging 00bdaa68), "FACT_DOES_NOT_ENTAIL_PROSPECTIVE_
# STOP_RULE" (fd5d29f6), "EVIDENCE_DOES_NOT_ENTAIL_ACTION" (877faafd). Thirteen
# rejected safety leaves were re-classed SUPPORTED that way in 72 h of staging
# (2026-09-29) and ten were delivered. Only PROVENANCE_* is citation scope.
_PROVENANCE_CODE = re.compile(r"^(PROVENANCE_|VERDICT_SHARED_WITH_IDENTICAL_CLAIM$)")


def _provenance_only(codes: Any) -> bool:
    """True when every reason code speaks about citation scope, none about content."""
    names = [str(code) for code in (codes or []) if str(code).strip()]
    return bool(names) and all(_PROVENANCE_CODE.match(code) for code in names)


def with_plan_leaf_claims(
    statements: list[dict[str, Any]], plan: Any,
    *, authored_constraints: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """The author's statements, plus one server-made claim per unclaimed leaf.

    The claim's text is the leaf itself, so the adjudicator judges the dose
    the patient will read rather than a sentence about it, and it CARRIES the
    author's supporting statements for that leaf (same path or beneath it)
    with their citations, so the adjudicator sees why the author wrote it.
    Deterministic: it adds no call and no clinical content, only the question.
    """
    leaves = consequential_plan_leaves(plan)
    leaf_set = set(leaves)
    # Author statements AT a leaf path fold into that leaf's claim (the leaf is
    # the question, the statement is its support); statements beneath a leaf
    # stay separate claims and are also attached as support.
    remaining: list[dict[str, Any]] = []
    support_for: dict[str, list[dict[str, Any]]] = {path: [] for path in leaves}
    constraints_for: dict[str, list[dict[str, Any]]] = {path: [] for path in leaves}
    # Rebuilding a server leaf must preserve outstanding author constraints.
    # These are objections, not evidence: they deliberately carry no provenance.
    constraints = list(authored_constraints) + [
        row for statement in statements
        for row in (statement.get("authored_constraints") or [])
    ]
    for constraint in constraints:
        original = str(constraint.get("claim_path") or "")
        if not original:
            continue
        for path in leaves:
            if path == original or path.startswith(original + ".") or original.startswith(path + "."):
                row = dict(constraint)
                if row not in constraints_for[path]:
                    constraints_for[path].append(row)
    exact_for: dict[str, dict[str, Any]] = {}
    for statement in statements:
        if not isinstance(statement, dict):
            continue
        path = str(statement.get("claim_path") or "")
        provenance = statement.get("provenance") or {}
        # A refresh changes the server's question to the current plan value;
        # its earlier question is not a new source. Keep the author's original
        # support (including citations) instead of folding a server leaf into
        # itself. A repair may also supply real replacement provenance.
        support_rows = (
            [dict(row) for row in (statement.get("support") or []) if isinstance(row, dict)]
            if statement.get("server_leaf")
            else []
        )
        server_owned = (
            provenance.get("channel") == "DERIVED_STRUCTURE"
            and provenance.get("derivation_rule_id") == "server:plan-leaf"
        )
        if not statement.get("server_leaf") or not server_owned:
            support_rows.append(
                {
                    "text": str(statement.get("text") or ""),
                    "provenance": provenance,
                    "support_state": statement.get("support_state"),
                }
            )
        for leaf_path in leaves:
            # At the leaf, beneath it, or ABOVE it: a statement about
            # `safety_alerts` is support for `safety_alerts.2` as well, and
            # without this the per-item leaves would arrive unsupported.
            if (
                path == leaf_path
                or path.startswith(leaf_path + ".")
                or leaf_path.startswith(path + ".")
            ):
                for support_row in support_rows:
                    if support_row not in support_for[leaf_path]:
                        support_for[leaf_path].append(support_row)
        if path in leaf_set:
            exact_for.setdefault(path, statement)
        elif path and any(leaf_path.startswith(path + ".") for leaf_path in leaves):
            # A STATEMENT ABOUT A WHOLE LIST SECTION IS SUPPORT, NOT A QUESTION.
            # The server asks one question per item (`safety_alerts.0`, `.1`,
            # `.2`), and the sentence was attached to each of them above.
            # Submitted as a claim of its own it names nothing the repair can
            # patch: the verifier refused it, the gate withheld it as
            # `repair:NO_SUCH_LEAF`, and the doctor was told a path nobody
            # asked about was withheld (53 staging jobs; 42 of 47 author
            # responses on 2026-09-29 wrote a bare list name such as
            # `reassessment`, which the schema's own example invited).
            continue
        else:
            remaining.append(statement)
    added: list[dict[str, Any]] = []
    for path in leaves:
        leaf: Any = plan
        for part in path.split("."):
            leaf = (leaf or {})[int(part)] if part.isdigit() else (leaf or {}).get(part)
        exact = exact_for.get(path)
        claim: dict[str, Any] = {
            "claim_path": path,
            "text": "Plan leaf as authored: "
            + json.dumps(leaf, ensure_ascii=False, sort_keys=True),
            # SERVER PROVENANCE, ALWAYS. The leaf is the server's question, not
            # the author's claim: an author citation that fails membership is
            # visible to the verifier in `support` and costs the author's
            # statement, never the question about the leaf (an inherited bad
            # id withheld the leaf and left the exercise "uncovered").
            "provenance": {
                "channel": "DERIVED_STRUCTURE",
                "derivation_rule_id": "server:plan-leaf",
            },
            "support_state": str((exact or {}).get("support_state") or "SUPPORTED"),
            "support": support_for[path],
            "server_leaf": True,
        }
        if exact and exact.get("authored_claim_path"):
            claim["authored_claim_path"] = exact["authored_claim_path"]
        if constraints_for[path]:
            # A supported historical/source assertion can still ask the
            # Doctor for current parameters. Preserve both facts separately.
            if any(row.get("support_state") == "UNSUPPORTED" for row in constraints_for[path]):
                claim["support_state"] = "UNSUPPORTED"
            claim["authored_constraints"] = constraints_for[path]
        added.append(claim)
    return remaining + added


def verification_claim_reference(statement: dict[str, Any], plan: Any) -> dict[str, Any]:
    """Reference an exact duplicate leaf already present in the complete plan.

    Only server-created, byte-identical copies qualify. Author statements or
    mismatching values remain explicit so contradictions cannot disappear.
    """
    if (
        not statement.get("server_leaf")
        or (statement.get("provenance") or {}).get("derivation_rule_id") != "server:plan-leaf"
    ):
        return statement
    path = str(statement.get("claim_path") or "")
    value = plan
    try:
        for part in path.split("."):
            value = value[int(part)] if isinstance(value, list) and part.isdigit() else value[part]
    except (KeyError, IndexError, TypeError, ValueError):
        return statement
    expected = "Plan leaf as authored: " + json.dumps(value, ensure_ascii=False, sort_keys=True)
    if statement.get("text") != expected:
        return statement
    return {
        **statement,
        "text": "Read the complete value at plan_value_ref in shared_context.plan.",
        "plan_value_ref": path,
    }


# Clinical sections a plan carries. Names only: nothing here decides what
# belongs in any of them, only that one which ends up empty must be explained.
_DISCLOSABLE_SECTIONS: tuple[str, ...] = (
    "reassessment",
    "medication_schedule",
    "safety_alerts",
    "diet_plan",
    "drug_interactions",
)


def undisclosed_empty_sections(plan: Mapping[str, Any], withheld_paths: Iterable[str]) -> list[str]:
    """Sections that ended up empty with nothing on the record saying why.

    Production job 28bcc48c delivered a plan for a post-stroke patient on five
    medications with two clinical sections empty and absent from
    `omitted_sections`, while `reassessment` was empty for a RECORDED reason —
    verification withheld it. On the doctor's screen all three read the same:
    blank.

    A section is explained when the author disclosed it in `omitted_sections`
    or when a withhold names it. Anything else is a gap nobody was told about.
    """
    withheld = {str(path).split(".")[0] for path in withheld_paths}
    disclosed = {
        str((row or {}).get("section") or row or "").strip().lower()
        for row in (plan.get("omitted_sections") or [])
    }
    disclosed.update(
        str(key) for row in (plan.get("omitted_sections") or [])
        if isinstance(row, Mapping)
        for key in (row.get("section_keys") or [])
    )
    gaps: list[str] = []
    for section in _DISCLOSABLE_SECTIONS:
        value = plan.get(section)
        empty = (
            value is None or value == "" or (isinstance(value, (list, tuple, dict)) and not value)
        )
        if not empty or section in withheld:
            continue
        if section.lower() in disclosed or any(
            section.replace("_", " ") in text for text in disclosed
        ):
            continue
        gaps.append(section)
    return gaps


def repair_plan_homoglyphs(plan: Any) -> tuple[dict[str, Any], list[str]]:
    """Fold Latin lookalikes inside otherwise-Cyrillic words, everywhere a human
    reads the plan.

    Skips the fields that are not prose — identifiers, URLs, citations and the
    author's declared untranslated names — for the same reason the language
    check skips them: a codepoint in an id or a published title is not a
    spelling mistake to correct.
    """
    from app.features.plan_generation.infrastructure.language_check import repair_homoglyphs

    skip = {
        "exercise_id",
        "registry_id",
        "video_url",
        "url",
        "pmid",
        "doi",
        "evidence_source",
        "evidence_level",
        "untranslated_terms",
        "claim_path",
        "source_id",
        "section_keys",
        "output_language",
    }
    repaired: list[str] = []

    def walk(node: Any, key: str | None = None) -> Any:
        if isinstance(node, str):
            if key in skip:
                return node
            fixed, changed = repair_homoglyphs(node)
            repaired.extend(word for word in changed if word not in repaired)
            return fixed
        if isinstance(node, list):
            return [walk(item, key) for item in node]
        if isinstance(node, Mapping):
            return {k: (v if k in skip else walk(v, str(k))) for k, v in node.items()}
        return node

    return walk(plan), repaired


def wrong_script_leaves(
    plan: Any, target_language: str, *, registry_ids: Iterable[str] = ()
) -> list[str]:
    """The plan leaves holding a value in the wrong script for the plan language.

    PROSE ONLY, decided by structure: `script_mismatch_paths` walks
    `language_check.walk_prose_fields`' exemptions, which cover identifiers,
    URLs, citations and every `Literal[...]` field of the plan entities. So
    `media_state`, `verdict` and `origin` are never read. The bundle's
    `field_classification_map` cannot answer this: it classifies INPUT fields
    for provider privacy, not plan paths.

    A LATIN VALUE IN A CYRILLIC PLAN IS WRONG ONLY IF IT IS PROSE. The author
    must keep instrument, drug and unit names in Latin, so "Berg Balance
    Scale", "SpO2" or "RPE 11-13" as a whole value is the contract kept, not
    broken; only a prose-shaped word the author did not declare in
    `untranslated_terms` makes it wrong. And the `name` of an exercise taken
    from `registry_ids` is not read at all: `bind_media` replaces it with the
    registry's curated name after this check.

    KNOWN LIMIT, the same one `foreign_prose_words` accepts: a capitalised Latin
    token reads as a proper noun, so in a Cyrillic plan a Title-Case value
    such as "Early Mobilization" or "Reduce Pain And Restore Range" is NOT
    flagged; lowercase prose ("Reduce pain and restore range") still is. Phase
    names are the field most often written so. Under-reporting is the chosen
    direction: telling a Title-Case phrase from a published name needs a
    vocabulary, and a clinical name list must not live in code.
    """
    from app.features.plan_generation.domain.entities import PlanLanguage
    from app.features.plan_generation.infrastructure.language_check import (
        expected_script,
        script_mismatch_paths,
        undeclared_prose_words,
        walk_prose_fields,
    )

    if not isinstance(plan, dict):
        return []
    language = PlanLanguage.from_str(target_language)
    registry = {str(value) for value in registry_ids}
    server_named = {
        f"phases.{p}.exercises.{e}.name"
        for p, phase in enumerate(plan.get("phases") or [])
        if isinstance(phase, dict)
        for e, exercise in enumerate(phase.get("exercises") or [])
        if isinstance(exercise, dict)
        and str(exercise.get("exercise_id") or exercise.get("registry_id") or "") in registry
    }
    declared = plan.get("untranslated_terms")
    declared = declared if isinstance(declared, list) else None
    values = dict(walk_prose_fields(plan))
    cyrillic = expected_script(language) == "cyrillic"
    leaves = sorted(consequential_plan_leaves(plan), key=len, reverse=True)
    found: list[str] = []
    for path in script_mismatch_paths(plan, language):
        if path in server_named:
            continue
        if cyrillic and not undeclared_prose_words(values.get(path, ""), declared):
            continue
        leaf = next((item for item in leaves if path == item or path.startswith(item + ".")), None)
        if leaf is not None and leaf not in found:
            found.append(leaf)
    return found


def prune_plan(plan: Any, withheld_paths: Iterable[str]) -> dict[str, Any]:
    """Remove only exact server-enumerated clinical units, at original indices.

    Author-statement identifiers are not deletion capabilities. The same
    enumeration that creates content questions governs deletion, including
    nested phase fields and clinical metadata introduced by future schemas.
    """
    body = json.loads(json.dumps(plan or {}))
    withheld = set(withheld_paths)
    # An empty repaired value can still receive a NOT_APPLICABLE/unsupported
    # verdict. Withholding that existing clinical unit is a harmless no-op,
    # while unknown paths, identity fields and nonempty parents stay forbidden.
    invalid = withheld - set(consequential_plan_leaves(body, include_empty=True))
    if invalid:
        raise ValueError(f"not a server-enumerated clinical leaf: {sorted(invalid)}")
    from .claim_provenance_projection import removed_plan_units

    withheld = removed_plan_units(body, withheld)

    def blank(value: Any) -> Any:
        if isinstance(value, str):
            return ""
        if isinstance(value, list):
            return []
        if isinstance(value, dict):
            return {}
        return None

    def walk(value: Any, path: str = "") -> Any:
        if path in withheld:
            if path == "plan_metadata.start_date":
                # A refused calendar value is unknown, not an invalid ISO date.
                # Approval separately requires the doctor to complete this field.
                return None
            return blank(value)
        if isinstance(value, dict):
            return {
                key: walk(child, f"{path}.{key}" if path else key) for key, child in value.items()
            }
        if isinstance(value, list):
            return [
                walk(child, f"{path}.{index}")
                for index, child in enumerate(value)
                if f"{path}.{index}" not in withheld
            ]
        return value

    return walk(body)


# What a dose has to say to be a dose. An empty object satisfied "dosage is
# present" and delivered an exercise with no instruction at all.
_DOSE_KEYS: frozenset[str] = frozenset(
    {
        "sets",
        "reps",
        "duration_minutes",
        "intensity",
        "frequency",
        "rest_seconds",
        "hold_seconds",
        "days_per_week",
    }
)


def _phase_length_days(phase: Mapping[str, Any]) -> int | None:
    """The phase length in days, from the number the author states or its prose.

    The same rule the plan writer applies, so a plan that passes validation is a
    plan the delivery gate can schedule. Keeping the two apart is what let a
    generation succeed and an approval fail.
    """
    from app.services.prescription_time import exact_duration_days

    stated = phase.get("duration_days")
    if isinstance(stated, bool):
        stated = None
    if isinstance(stated, (int, float)) and 0 < int(stated) <= 2_147_483_647:
        return int(stated)
    return exact_duration_days(str(phase.get("duration") or ""), ordinal_span=True)


def validate_plan_body(plan: Any, *, doctor_completable: bool = False) -> list[str]:
    """What is structurally wrong with this plan, named field by field.

    The tool schema already constrains the model at the provider boundary, and
    this checks the same thing again on the server. That is not belt and braces
    for its own sake: the boundary is enforced by whoever answers the call, and
    the server must not depend on a provider having done its job. It is
    deliberately narrow and hand-written — it asserts the sections the contract
    requires and the shape of an exercise, and nothing about clinical content.

    Returns the problems; an empty list means the body is usable.
    """
    problems: list[str] = []
    if not isinstance(plan, dict):
        return ["plan is not an object"]
    for scalar in REQUIRED_PLAN_SCALARS:
        value = plan.get(scalar)
        if doctor_completable and scalar in DOCTOR_COMPLETABLE_SECTIONS:
            continue
        if scalar not in plan:
            problems.append(f"plan.{scalar} is missing")
        elif isinstance(value, str) and not value.strip():
            problems.append(f"plan.{scalar} is blank")
        elif isinstance(value, dict) and not value:
            problems.append(f"plan.{scalar} is empty")
    for section in REQUIRED_PLAN_SECTIONS:
        if section not in plan:
            problems.append(f"plan.{section} is missing")
            continue
        value = plan[section]
        # PRESENT IS NOT THE SAME AS ANSWERED. The check was `key in dict`, so
        # `red_flags: []`, `monitoring: None` and `goals: "yes"` all passed and
        # delivered a plan that answered none of them. A required section is a
        # question, and an empty list is not an answer to it.
        if not isinstance(value, list):
            problems.append(f"plan.{section} is {type(value).__name__}, not a list")
        elif not value and section in NON_EMPTY_PLAN_SECTIONS:
            if doctor_completable and section in DOCTOR_COMPLETABLE_SECTIONS:
                continue
            problems.append(f"plan.{section} is empty; the section is required")
    phases = plan.get("phases")
    if not isinstance(phases, list) or not phases:
        problems.append("plan.phases is empty; a plan with no phase is not a plan")
        return problems
    for index, phase in enumerate(phases):
        if not isinstance(phase, dict):
            problems.append(f"plan.phases.{index} is not an object")
            continue
        for key in ("phase_number", "phase_name", "goal", "exercises"):
            if key not in phase:
                problems.append(f"plan.phases.{index}.{key} is missing")
        if not isinstance(phase.get("phase_number"), int):
            problems.append(f"plan.phases.{index}.phase_number is not a number")
        if not str(phase.get("phase_name") or "").strip():
            problems.append(f"plan.phases.{index}.phase_name is empty")
        if not str(phase.get("goal") or "").strip():
            problems.append(f"plan.phases.{index}.goal is empty")
        # A PHASE THE SERVER CANNOT SCHEDULE CANNOT REACH A PATIENT, and the
        # place to say so is here, not at the doctor's approval click. The
        # delivery gate refuses a phase-1 length it cannot read; that refusal
        # arrived as a 409 after a full review because generation never checked
        # it (job 66dccc40, Uzbek Cyrillic, 2026-09-07).
        if index == 0 and _phase_length_days(phase) is None:
            problems.append(
                f"plan.phases.{index} states no length the schedule can use "
                "(duration_days, or a duration the server can read)"
            )
        # A PHASE WITH NO EXERCISE IS NOT A REHABILITATION PHASE. The array had
        # no minimum, so an empty one delivered a phase a patient cannot do.
        if not (phase.get("exercises") or []):
            problems.append(f"plan.phases.{index}.exercises is empty")
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            where = f"plan.phases.{index}.exercises.{exercise_index}"
            if not isinstance(exercise, dict):
                problems.append(f"{where} is not an object")
                continue
            if not str(exercise.get("name") or "").strip():
                problems.append(f"{where}.name is empty")
            # AN EXERCISE WITH NO DOSE IS NOT AN INSTRUCTION. The delivered
            # shape carries the dose inline, so any one of these answers it.
            if not (set(exercise) & _DOSE_KEYS):
                problems.append(f"{where} says nothing about how to perform it")
            # MEDIA IS THE SERVER'S TO BIND. An author that can name a video is
            # an author that can prefer the exercises which have one, so any key
            # that could carry one is refused here — a deny list naming only
            # `video` let `video_url` and `demonstration` through.
            named_media = sorted(
                key
                for key in exercise
                if "video" in key.lower()
                or "media" in key.lower()
                or "demonstration" in key.lower()
            )
            if named_media:
                problems.append(f"{where} carries media the author may not choose: {named_media}")
    return problems


# The only fields a signature does not cover, and why each one is exempt.
#
# `artifact_signature` cannot cover itself. The three approval fields are the
# RECORD OF THE DECISION rather than the thing decided about: they change when a
# doctor approves, and if they were signed the approval would invalidate the
# signature it had just been taken over.
#
# Everything else is content, and the exemption list is written as a DENY list
# for that reason. An allowlist signs what someone remembered to add, so a field
# introduced later is silently unsigned — which is how "withheld: []" could be
# edited to hide that claims were withheld and still carry an approved
# signature. A deny list fails the other way: a new field is signed by default,
# and forgetting is safe.
UNSIGNED_ARTIFACT_FIELDS: frozenset[str] = frozenset(
    {"artifact_signature", "approval_state", "approved_by", "approved_at"}
)


def signable_payload(artifact: dict[str, Any]) -> dict[str, Any]:
    """Everything about this artifact that a doctor is approving."""
    return {key: value for key, value in artifact.items() if key not in UNSIGNED_ARTIFACT_FIELDS}


def artifact_signature(payload: dict[str, Any]) -> str:
    """A stable fingerprint of exactly what a doctor is being asked to approve.

    Pass the whole artifact and it signs everything but the approval record;
    pass a payload and it signs that. Approval binds to this value, so an
    artifact that changes after approval cannot be delivered as the approved one.
    """
    return hashlib.sha256(
        json.dumps(signable_payload(payload), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


class LayerCallFailed(Exception):
    """A provider call that did not produce a usable answer.

    Carries the decision rather than a message, so the caller cannot turn it
    into anything other than a HOLD or a technical failure. It exists because
    an exception escaping `run()` puts the decision in a caller`s `except`
    block, and that is precisely where an error quietly becomes permission.
    """

    def __init__(self, decision: fp.FailureDecision) -> None:
        super().__init__(decision.detail)
        self.decision = decision


# Failures of an OPTIONAL call (the bounded repair or its recheck) that must be
# surfaced rather than absorbed: a lease boundary resumes the run under a fresh
# worker, and an unresolved dispatch pauses it for reconciliation. Every other
# technical failure of those calls - a timeout, the generation deadline, a
# provider outage, a malformed answer - means only that nothing was repaired or
# verified, and the rejected or repaired paths are withheld.
_NEVER_ABANDONED = frozenset(
    {fp.FailureKind.JOB_BUDGET_BOUNDARY, fp.FailureKind.DISPATCH_UNRESOLVED}
)


def optional_call_may_be_abandoned(exc: LayerCallFailed) -> bool:
    decision = exc.decision
    return decision.outcome != "HOLD" and decision.kind not in _NEVER_ABANDONED


def _account_abandoned_call(outcome: "CandidateOutcome", exc: LayerCallFailed) -> None:
    """A call that failed was still a call: keep its record and its spend."""
    outcome.calls.extend(getattr(exc, "completed_calls", []) or [])
    call = getattr(exc, "failed_call", None)
    if isinstance(call, StageCall):
        outcome.calls.append(call)


# How strict each disposition is. Anything that combines two dispositions takes
# the higher number, so no later step can relax a decision an earlier one made.
_STRICTNESS: dict[str, int] = {"PROCEED": 0, "HOLD": 1, "TECHNICAL_FAILURE": 2, "BLOCK": 3}


def _stricter(left: str, right: str) -> str:
    return left if _STRICTNESS.get(left, 1) >= _STRICTNESS.get(right, 1) else right


class CandidatePipeline:
    """Three model calls, with the deterministic kernel around them."""

    async def _call(self, request: LLMRequest) -> Any:
        """Every provider call in this pipeline goes through here.

        A timeout, a transport error and a reply with no structured output are
        three different facts, and each one is a named failure. None of them is
        a reason to continue: a layer that did not answer has not agreed.
        """
        # A CALL THAT FAILED WAS STILL A CALL. It was billed, it took time and
        # it belongs in the count; a run that died on its first provider call
        # used to report zero physical calls (Codex re-audit, 2026-09-05). The
        # failure carries the call's record and `run()` appends it.
        stage = str(request.generation_stage or "")
        began = time.monotonic()
        if (
            self._generation_deadline is not None
            and getattr(request, "generation_deadline_monotonic", None) is None
        ):
            request = dataclasses_replace(
                request, generation_deadline_monotonic=self._generation_deadline
            )

        def failed_call(response: Any = None) -> StageCall:
            call = self._record(stage, 0, response)
            call.latency_ms = call.latency_ms or int((time.monotonic() - began) * 1000)
            return call

        try:
            # THE CALL GETS WHAT REMAINS OF THE ONE GENERATION DEADLINE, never
            # its stage's own constant (dispatch_budget.GENERATION_DEADLINE_SECONDS).
            request = bind_to_generation_deadline(request)
            response = await self._llm.call_with_tool(request)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            failed = LayerCallFailed(
                fp.decide(
                    fp.FailureKind.LLM_TIMEOUT,
                    f"{request.generation_stage}: the call exceeded its deadline ({exc})",
                )
            )
            failed.failed_call = failed_call()
            raise failed from exc
        except Exception as exc:  # noqa: BLE001 — every provider error is typed here
            classified = technical_failure_summary(exc)
            technical_kind = {
                "CANDIDATE_JOB_BUDGET_BOUNDARY": fp.FailureKind.JOB_BUDGET_BOUNDARY,
                "GENERATION_DEADLINE_REACHED": fp.FailureKind.LLM_TIMEOUT,
                "CANDIDATE_DISPATCH_UNRESOLVED": fp.FailureKind.DISPATCH_UNRESOLVED,
                "CANDIDATE_RECOVERY_EXHAUSTED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "PHYSICAL_CALL_CAP_REACHED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "GENERATION_SPEND_CAP_REACHED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "CONTRACT_CHANGED": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "DATABASE_UNAVAILABLE": fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
                "CONTEXT_OVERFLOW": fp.FailureKind.CONTEXT_CAPACITY,
                "LLM_TRUNCATED": fp.FailureKind.OUTPUT_TRUNCATED,
                "LLM_DEGENERATE_OUTPUT": fp.FailureKind.DEGENERATE_OUTPUT,
                "LLM_POSTPROCESSING_ERROR": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                "LLM_RUNTIME_DEPENDENCY_MISSING": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                # Refused before the network: no answer exists to be malformed.
                "UNLEDGERED_DISPATCH": fp.FailureKind.LOCAL_RUNTIME_FAILURE,
            }.get(classified["code"], fp.FailureKind.INVALID_JSON)
            if classified["code"].startswith("PROVIDER_"):
                technical_kind = fp.FailureKind.PROVIDER_UNAVAILABLE
            failed = LayerCallFailed(
                fp.decide(
                    technical_kind,
                    f"{request.generation_stage}: {type(exc).__name__}",
                )
            )
            if getattr(exc, "physical_call", True):
                failed.failed_call = failed_call()
            raise failed from exc
        if not isinstance(getattr(response, "tool_input", None), dict):
            failed = LayerCallFailed(
                fp.decide(
                    fp.FailureKind.INVALID_JSON,
                    f"{request.generation_stage}: no structured output was returned",
                )
            )
            failed.failed_call = failed_call(response)
            raise failed
        return response

    def __init__(
        self,
        *,
        llm: Any,
        evidence_retriever: Any,
        exercise_repo: Any,
        policy: VersionedPolicyBundle,
        provider_name: str = "openai",
        registry_pool_limit: int = 40,
        evidence_deadline_s: float = 60.0,
        max_evidence_queries: int = 8,
        generation_deadline_monotonic: float | None = None,
    ) -> None:
        self._llm = llm
        # The one product deadline every provider call is cut to (None: unbounded,
        # a bench or replay run).
        self._generation_deadline = generation_deadline_monotonic
        self._evidence = evidence_retriever
        self._exercises = exercise_repo
        self._policy = policy
        from app.features.plan_generation.policy.execution_contract import ExecutionContract
        self._execution = ExecutionContract.from_bundle(policy)
        self._provider = provider_name
        self._pool_limit = registry_pool_limit
        self._evidence_deadline_s = float(evidence_deadline_s)
        self._max_evidence_queries = int(max_evidence_queries)

    # ── the run ───────────────────────────────────────────────────────────

    async def run(
        self,
        *,
        case_text: str,
        target_language: str,
        source_ids: Sequence[str] = (),
        source_texts: Mapping[str, str] | None = None,
        structured: dict[str, Any] | None = None,
        required_domains: Sequence[str] = (),
        subject: Mapping[str, Any] | None = None,
        report_progress: Any = None,
        accepted_withheld_label_lines: Sequence[str] = (),
        released_label_lines: Sequence[str] = (),
    ) -> CandidateOutcome:
        """`subject` names who this plan is for: patient, clinic, job, doctor.

        It is signed with the rest, so an approval cannot be carried from one
        patient to another. A run with no subject is a bench run; production
        callers pass one and a test asserts delivery refuses without it.
        """
        started = time.monotonic()
        from app.features.plan_generation.application import spend_ledger

        ledger_start = len(spend_ledger.totals().get("call_entries") or [])
        outcome = CandidateOutcome(
            disposition="PROCEED",
            artifact=None,
            policy_version=self._policy.policy_version,
            policy_hash=self._policy.policy_hash(),
        )
        try:
            return await self._run(
                outcome,
                started,
                case_text,
                target_language,
                source_ids,
                structured,
                required_domains,
                subject,
                report_progress,
                source_texts,
                accepted_withheld_label_lines,
                released_label_lines,
            )
        except LayerCallFailed as failed:
            # The failure never leaves this method as an exception, because the
            # caller`s handler is where an error would become permission.
            outcome.calls.extend(getattr(failed, "completed_calls", []))
            call = getattr(failed, "failed_call", None)
            if isinstance(call, StageCall):
                outcome.calls.append(call)
            if failed.decision.outcome != "HOLD":
                outcome.technical_failure = technical_failure_summary(failed.__cause__)
            return self._stop(outcome, failed.decision, started)
        finally:
            # Finalize completed-call timing for every terminal return, including
            # clinical holds and technical failures. The successful artifact path
            # is not the owner of run telemetry: early exits bypass it.
            # This changes only outcome observation, never signed clinical content.
            for call in outcome.calls:
                key = f"llm:{call.operation or call.logical_stage}"
                # Verification's own key is already booked from the gather's wall
                # time above (Minor 1); summing its batches' latencies here too
                # would double it whenever they ran concurrently.
                if key in ("llm:verify_complete_artifact", "llm:recheck_repaired_artifact_paths"):
                    continue
                outcome.segment_seconds[key] = round(
                    outcome.segment_seconds.get(key, 0.0) + (call.latency_ms or 0) / 1000, 3
                )
            outcome.segment_seconds["unattributed"] = round(
                max(0.0, outcome.wall_seconds - sum(outcome.segment_seconds.values())), 3
            )

            # The leaf ledger sees failures and provider fallback attempts that
            # never become a StageCall response. Replays add no leaf entry.
            entries = (spend_ledger.totals().get("call_entries") or [])[ledger_start:]
            if entries:
                physical = [entry for entry in entries if entry.get("physical_call", True)]
                per_stage: dict[str, int] = {}
                for entry in physical:
                    stage = str(
                        entry.get("stage") or entry.get("generation_stage") or "unattributed"
                    )
                    if stage in (
                        "repair_rejected_artifact_paths",
                        "recheck_repaired_artifact_paths",
                    ):
                        stage = "verify_complete_artifact"
                    per_stage[stage] = per_stage.get(stage, 0) + 1
                outcome.physical_call_accounting = {
                    "physical_calls": len(physical),
                    "per_stage": per_stage,
                    "unknown_usage_calls": sum(
                        1
                        for entry in physical
                        if entry.get("input_tokens") is None
                        or entry.get("output_tokens") is None
                        or entry.get("estimated_cost_usd") is None
                    ),
                    "cost_is_partial": any(
                        entry.get("estimated_cost_usd") is None for entry in physical
                    ),
                    "estimated_cost_usd": sum(
                        float(entry.get("estimated_cost_usd") or 0) for entry in physical
                    ),
                    "input_tokens": sum(int(entry.get("input_tokens") or 0) for entry in physical),
                    "output_tokens": sum(
                        int(entry.get("output_tokens") or 0) for entry in physical
                    ),
                    "cache_read_tokens": sum(
                        int(entry.get("cache_read_tokens") or 0) for entry in physical
                    ),
                    "latency_ms": sum(int(entry.get("latency_ms") or 0) for entry in physical),
                }
                # AN ABORTED ATTEMPT SPENT REAL TIME. It never becomes a
                # StageCall, so `routing`, `segment_seconds` and the call budget
                # — all built from `outcome.calls` — could not see it, while
                # this accounting, built from the ledger, could. The two
                # disagreed on every run with a retry: job 1d637c7d spent 120 s
                # of its 375 s on an aborted layer-1 attempt that the artifact
                # never mentioned. Kept here, in the ledger's own terms, so
                # every other account can include it.
                outcome.aborted_attempts = [
                    {
                        "stage": str(
                            entry.get("stage") or entry.get("generation_stage") or "unknown"
                        ),
                        "outcome": str(entry.get("outcome") or "aborted"),
                        "latency_ms": int(entry.get("latency_ms") or 0),
                        "model": str(entry.get("model") or ""),
                        "estimated_cost_usd": entry.get("estimated_cost_usd"),
                    }
                    for entry in physical
                    if entry.get("aborted")
                ]
                # AND THE SECONDS THEY COST, here, where they are known. The
                # timeline is finalised before this block runs, so an abort's
                # time would otherwise sit in `unattributed` for ever.
                outcome.segment_seconds = attribute_aborted_seconds(
                    outcome.segment_seconds,
                    outcome.aborted_attempts,
                    outcome.wall_seconds,
                )

    async def _run(
        self,
        outcome: "CandidateOutcome",
        started: float,
        case_text: str,
        target_language: str,
        source_ids: Sequence[str],
        structured: dict[str, Any] | None,
        required_domains: Sequence[str],
        subject: Mapping[str, Any] | None = None,
        report_progress: Any = None,
        source_texts: Mapping[str, str] | None = None,
        accepted_withheld_label_lines: Sequence[str] = (),
        released_label_lines: Sequence[str] = (),
    ) -> "CandidateOutcome":

        # THE DIAL FOLLOWS THE LAYERS, AND THE LAYERS ARE WHAT RAN.
        #
        # Reported BEFORE each layer rather than after, so the screen shows
        # where the run IS rather than where it has been — a job that spends
        # four minutes in verification should say "verifying", not still say
        # "authoring". The names are C3 progress steps
        # (domain/progress_steps.PROGRESS_STEPS), which the job route maps to
        # the three phases the client draws.
        async def report(layer: str) -> None:
            if report_progress is None:
                return
            try:
                await report_progress(layer)
            except Exception:  # noqa: BLE001
                # A progress write is not the generation. It has failed the
                # generation before, which is the wrong way round.
                logger.warning("candidate_progress_report_failed layer=%s", layer, exc_info=True)

        # DIRECT IDENTIFIERS NEVER LEAVE. Field classification decides which
        # FIELDS a provider may receive; it cannot see a name written inside the
        # case narrative. The same high-precision redaction the incumbent
        # applies is applied here, once, before anything is dispatched, so a
        # labelled name, identifier, email or phone is gone from every layer's
        # payload (Codex finding 2, 2026-09-05).
        await report("prepare_case")
        source_redactions: list[dict[str, Any]] = []
        from app.features.plan_generation.domain.patient_label_ambiguity import (
            ambiguous_label_keys,
            release_predicate,
            unresolved_label_keys,
        )

        # Lines the doctor confirmed hold no name or identifier are sent as
        # written; the predicate releases a line only while its exact text
        # still carries the released digest.
        release_line = release_predicate(released_label_lines)

        def prepare_source(text: str, source_id: str | None = None) -> str:
            redactions: list[dict] = []
            prepared = deidentify(
                text, keep_dates=True, redactions=redactions, release_label_line=release_line,
            )
            for item in redactions:
                # Only the de-identifier's fixed, nonclinical signal is carried.
                # No removed text, caller metadata or model output is admitted.
                reason = item.get("reason")
                if reason not in _SOURCE_PREPARATION_REASONS or item.get("clinical_content_may_have_been_withheld") is not True:
                    continue
                row = {"reason": reason, "clinical_content_may_have_been_withheld": True}
                if source_id is not None and source_id in source_ids:
                    row["source_id"] = source_id
                if row not in source_redactions:
                    source_redactions.append(row)
            return prepared

        raw_case_text = case_text
        case_text = prepare_source(case_text, str(source_ids[0]) if len(source_ids) == 1 else None)
        quote_sources = (
            {str(key): prepare_source(str(value), str(key)) for key, value in source_texts.items()}
            if source_texts is not None
            else {str(source_ids[0]): case_text} if source_ids else {}
        )
        if source_redactions:
            outcome.source_preparation_redactions = list(source_redactions)
        # A SOURCE THE DE-IDENTIFIER COULD NOT SEPARATE IS NOT A CASE. It was
        # replaced whole by "[REDACTED]" so nothing identifying left the server;
        # assessing that placeholder would present a plan as though the case had
        # been read. Stop before any provider request, as a technical failure.
        if any(row["reason"] == SOURCE_PREPARATION_FAILED for row in source_redactions):
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                    "source preparation failed: a source could not be separated from identifiers; "
                    "no model request was sent",
                ),
                started,
            )
        # A PATIENT-LABEL LINE NOBODY RESOLVED IS NOT SENT. Admission refuses it
        # before a job exists (domain/patient_label_ambiguity.py); this is the
        # same check on the texts this run actually holds, so a job created by
        # any other path cannot dispatch it either. Keys only; no line content.
        label_sources = (
            source_texts if source_texts is not None
            else {str(source_ids[0]) if source_ids else "case_history": raw_case_text}
        )
        unresolved = unresolved_label_keys(label_sources, accepted_withheld_label_lines, released_label_lines)
        if unresolved:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.SOURCE_PREPARATION_UNRESOLVED,
                    f"{len(unresolved)} patient-label line(s) had no decision for their exact "
                    "text; no model request was sent",
                ),
                started,
            )
        # Count the lines actually sent on the doctor's attestation: a release
        # key that names no line in these texts released nothing.
        outcome.attested_label_lines = len(
            set(ambiguous_label_keys(label_sources)) & set(released_label_lines)
        )

        structured_assessment = assess_structured_data(
            narrative_words=len(case_text.split()),
            # The accepted record payload is consumed separately below; it
            # is not a complexity-counter argument to the routing function.
            **{key: value for key, value in (structured or {}).items() if key != "accepted_facts"},
        )

        # ── PRIVACY BEFORE ANY DISPATCH ───────────────────────────────────
        # The case leaves this server in layer 1's payload. Whether THIS
        # provider may receive the fields that payload carries is a question the
        # bundle answers deterministically, and it is answered here, before the
        # first byte goes out. The previous order sent the case and blocked
        # afterwards, which is a block on paper (Codex finding 7a, 2026-09-05).
        permitted, privacy_findings = policy_engine.provider_dispatch_permitted(
            self._policy,
            provider=self._provider,
            classifications=[
                {"field": name, "classification": self._policy.classification_of(name)}
                for name in DISPATCHED_FIELDS
            ],
        )
        if not permitted:
            outcome.findings.extend(finding.as_dict() for finding in privacy_findings)
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # ── LAYER 1: ASSESS ───────────────────────────────────────────────
        await report(LLMFunction.ASSESS_PATIENT_CONTEXT.value)
        signal = opening_signal(len(case_text.split()), structured)
        accepted_facts = list((structured or {}).get("accepted_facts") or [])
        assessment, call = await self._assess(
            case_text, source_ids, target_language, signal, accepted_facts,
            source_redactions=source_redactions,
        )
        outcome.accepted_facts_supplied = len(accepted_facts)
        outcome.calls.append(call)
        outcome.logical_stages += (LLMFunction.ASSESS_PATIENT_CONTEXT.value,)
        await report("check_readiness")
        assessment = normalise_data_quality(assessment)
        # Schema and id membership are graded on the RAW answer; the privacy
        # rows are graded after quarantine below, because a sub-field layer 1
        # could not classify is withheld, not a reason to refuse the answer.
        failure = fp.assess_model_output(
            payload=assessment,
            # Membership is checked immediately below so invented IDs retain
            # their precise error classification instead of a schema error.
            schema=assessment_schema((), allow_no_external_queries=self._execution.minimum_evidence, explicit_need_states=self._execution.explicit_need_states),
            # EVERY id layer 1 can name, not just the facts': acute findings,
            # evidence queries and contradictions all cite sources, and an
            # invented one anywhere poisons the answer (Codex finding 4).
            referenced_ids=ids_referenced_by_assessment(assessment),
            supplied_ids=list(source_ids),
        )
        if failure is not None:
            return self._stop(outcome, failure, started)

        # The narrative currently arrives as one source. Additional document
        # ids are not evidence that their text was actually supplied here.
        assessment["_source_preparation_redactions"] = list(source_redactions)
        quote_issues = validate_assessed_fact_source_quotes(
            assessment.get("facts") or [], quote_sources
        )
        # A SLIPPED QUOTATION IS ALIGNED, NOT BOUGHT AGAIN. Finding the span of
        # a text that a near-copy came from is string work, and it used to cost
        # a whole extra provider call — `source_quote_recovery`, a fourth
        # semantic layer the architecture does not have. Staging job d51540bf
        # (Uzbek Cyrillic, build c2c7133, 2026-09-07) paid 9.5 s and a full
        # dispatch for exactly one fact whose quotation had lost a comma.
        #
        # `align_source_quote` returns a VERBATIM SPAN OF THE SOURCE or nothing,
        # and refuses any alignment that would add, drop or change a number, so
        # the worst it can do is decline — after which the fact is dropped and
        # disclosed exactly as before.
        if quote_issues:
            assessment, aligned_paths = align_assessment_quotes(
                assessment, quote_sources, quote_issues
            )
            if aligned_paths:
                quote_issues = validate_assessed_fact_source_quotes(
                    assessment.get("facts") or [], quote_sources
                )
                outcome.findings.append(
                    {
                        "kind": "fact_source_quote_aligned",
                        "outcome": "PROCEED",
                        "paths": list(aligned_paths),
                        "subjects": subjects_for(list(aligned_paths), facts=assessment.get("facts") or []),
                        "detail": (
                            f"{len(aligned_paths)} quotation(s) realigned to their own source "
                            "span without a provider call; no number changed."
                        ),
                    }
                )
        preview, quarantined_fields = self._quarantine_identifiers(assessment)
        if preview.get("_quarantined_value_echo"):
            # Public HOLD explanations are downstream content too. A privacy
            # stop takes precedence before either normal or quote-recovery
            # branches can project forbidden values into clinical details.
            outcome.privacy_quarantined = list(quarantined_fields)
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_RESIDUAL_IDENTIFIER",
                    "detail": "A quarantined value remains in assessment content; source preparation requires review.",
                }
            )
            self._name_acute_signal_under_privacy_stop(outcome, preview)
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome
        outcome.clinical_hold_details = project_clinical_hold_details(
            preview,
            source_texts=quote_sources,
            policy_text=self._policy_block(),
        )
        if quote_issues:
            early_gate = self._gate(preview, source_ids)
            # A CLINICAL concern is not answered here any more: it is carried to
            # the main gate below and becomes the plan's review state. Only a
            # non-clinical stop (privacy, integrity) still ends the run here.
            if early_gate.disposition != "PROCEED" and not is_clinical_hold(
                early_gate.disposition, [finding.as_dict() for finding in early_gate.findings]
            ):
                # A clinical stop is answered before anything else is spent on
                # the quotations.
                outcome.findings.extend(finding.as_dict() for finding in early_gate.findings)
                outcome.disposition = early_gate.disposition
                outcome.failure = "assessment_safety_hold"
                if str(preview.get("proposed_disposition") or "").upper() in {"HOLD", "BLOCK"}:
                    outcome.findings.append(
                        {
                            "rule_kind": "MODEL_PROPOSED_DISPOSITION",
                            "detail": str(preview.get("disposition_reason") or "").strip(),
                            "subject": str(preview.get("proposed_disposition")),
                        }
                    )
                outcome.wall_seconds = round(time.monotonic() - started, 3)
                return outcome
            # TWO TECHNICAL STOPS STOOD HERE AND BOTH EXISTED TO PROTECT THE
            # QUOTATION-RECOVERY CALL — one refusing to resend a narrative that
            # still held a quarantined identifier, one refusing a second Call-1
            # recovery. Nothing is resent any more and no allowance is consumed,
            # so both of them could only turn an unquotable fact back into the
            # TECHNICAL_FAILURE this whole path exists to prevent (uz-cyrl jobs
            # 61fdb3ae and b4332387 died exactly that way). A quotation that
            # cannot be aligned falls through to being dropped and disclosed,
            # below, with every other fact keeping its verified quote.
            if quarantined_fields:
                outcome.privacy_quarantined = list(quarantined_fields)
        if quote_issues:
            # A FACT THAT CANNOT BE QUOTED IS DROPPED. THE PLAN IS NOT.
            #
            # This returned MISSING_REQUIRED_FIELDS — a TECHNICAL_FAILURE — so
            # one unverifiable quote out of thirty facts cost the doctor the
            # whole rehabilitation and gave them no clinical reason for it
            # (uz-cyrl jobs 61fdb3ae on c96fa36 and b4332387 on ebde4bb: the
            # same death twice, across a typography fix that made it rarer
            # without removing the class).
            #
            # The check answers one question: did this fact come from the text
            # the doctor supplied. A fact that fails it is NOT ADMITTED — it
            # leaves the assessment, so nothing downstream can cite it, which
            # is stricter than keeping it and is what the check is for. Every
            # other fact still carries its verified quote.
            #
            # If what remains is not enough to plan safely, that is decided
            # where it belongs: REQUIRED_FACT_MISSING fires on the reduced set
            # and produces a clinical HOLD that NAMES the missing fact.
            outcome.findings.extend(
                {
                    "kind": "fact_source_quote_invalid",
                    **item,
                    "subjects": subjects_for(
                        [str(item.get("path") or "")], facts=assessment.get("facts") or []
                    ),
                }
                for item in quote_issues
            )
            unverifiable: set[int] = set()
            for item in quote_issues:
                found = re.search(r"facts\[(\d+)\]", str(item.get("path") or ""))
                if found:
                    unverifiable.add(int(found.group(1)))
            facts = list(assessment.get("facts") or [])
            dropped = [facts[index] for index in sorted(unverifiable) if index < len(facts)]
            if dropped:
                assessment = {
                    **assessment,
                    "facts": [
                        fact for index, fact in enumerate(facts) if index not in unverifiable
                    ],
                }
                outcome.findings.append(
                    {
                        "kind": "unverifiable_facts_withheld",
                        "outcome": "PROCEED",
                        "detail": (
                            f"{len(dropped)} extracted fact(s) did not quote the supplied text "
                            "verbatim and were not admitted; the plan was written without them"
                        ),
                        "paths": [f"facts[{index}]" for index in sorted(unverifiable)],
                        "subjects": subjects_for([f"facts[{index}]" for index in sorted(unverifiable)], facts=facts),
                    }
                )
                for fact in dropped:
                    outcome.disclosed_absences.append(
                        "Could not be confirmed against the submitted text and was not used: "
                        + str(fact.get("value") or fact.get("category") or "an extracted fact")
                    )
                quote_issues = []
        if quote_issues:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"{len(quote_issues)} extracted fact(s) did not cite verbatim supplied source text",
                ),
                started,
            )

        # A literal quotation is verified for membership only. Never promote
        # the assessor's paraphrase or semantic labels to source authority.
        # This marker is server-owned: the closed assessment schema rejects it
        # from the provider, and it is set before accepted records are merged.
        assessment = {**assessment, "facts": [
            {**fact, SOURCE_MEMBERSHIP_ONLY: True}
            for fact in assessment.get("facts") or []
        ]}

        # THE BUDGET IS RE-DECIDED FROM WHAT THE CASE TURNED OUT TO CONTAIN.
        #
        # Length alone chose the budget before anything had been read, which is
        # how a short case listing fourteen medications got a small one and a
        # long but simple narrative got a large one. Everything downstream is
        # sized from the counts the assessment actually returned.
        if accepted_facts:
            # The record's own facts and the ones layer 1 extracted are one set
            # from here on: the author and the verifier must see the whole
            # patient, not the half that happened to be in prose.
            assessment["facts"] = list(accepted_facts) + list(assessment.get("facts") or [])
        signal = CaseSignal.from_assessment(assessment, case_words=len(case_text.split()))
        outcome.complexity_class = signal.complexity_class
        outcome.budget_drivers = signal.complexity_drivers

        # ── privacy AFTER layer 1: quarantine, do not abandon ────────────
        # The bundle authorised the `case` field for this provider before the
        # first byte left (above). What layer 1 now reports about fields it
        # found INSIDE that case is information the server acts on exactly:
        # a field classified as an identifier, or one nobody classified, has
        # its facts withheld from layers 2 and 3 and is recorded — it is never
        # forwarded again. Blocking the whole run here protected nothing (the
        # case had gone) and abandoned a clean, name-free case because the
        # model labelled age, occupation and dates as identifiers (staging job
        # 7e1cebfe, 2026-09-05). Fields the bundle itself dispatches keep the
        # gate's semantics, and the bundle's classification still outranks the
        # model's for any field it names.
        before_quarantine = assessment
        assessment, quarantined = self._quarantine_identifiers(assessment)
        # Call 1 is a selective projection, not the authoritative record. Keep
        # source context for authorship and independent verification, while
        # never reintroducing facts this privacy boundary just withheld.
        original_sources = dict(quote_sources)
        retained_facts = assessment.get("facts") or []
        private_spans = set()
        for fact in before_quarantine.get("facts") or []:
            if fact in retained_facts:
                continue
            value = str(fact.get("value") or "").strip()
            quote = str(fact.get("source_quote") or "").strip()
            # A source quotation may contain both the identifier and a clinical
            # observation. Redact the identified value, not that whole sentence.
            # When the quoted spelling cannot be located from the value, keep
            # the conservative quote quarantine rather than expose an identifier.
            if value:
                private_spans.add(value)
            if quote and (not value or not re.search(
                r"(?<!\w)" + r"\s+".join(re.escape(part) for part in value.split()) + r"(?!\w)",
                quote, flags=re.IGNORECASE,
            )):
                private_spans.add(quote)
        for span in sorted(private_spans, key=len, reverse=True):
            pattern = re.compile(
                r"(?<!\w)" + r"\s+".join(re.escape(part) for part in span.split()) + r"(?!\w)",
                re.IGNORECASE,
            )
            original_sources = {
                source_id: pattern.sub("[REDACTED]", text)
                for source_id, text in original_sources.items()
            }
        residual_identifier = bool(assessment.pop("_quarantined_value_echo", False))
        if quarantined:
            outcome.privacy_quarantined = list(quarantined)
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_FIELD_QUARANTINED",
                    "subject": ", ".join(quarantined),
                    "detail": "classified as identifier or unclassified by layer 1; facts under "
                    "these fields were withheld from layers 2 and 3 and never forwarded",
                    "policy_rule_id": "provider_privacy_policies",
                }
            )
        if residual_identifier:
            # Removing a fact does not remove copies of its value in evidence
            # questions or other model-authored metadata. Do not rewrite a
            # clinical query or guess a redaction; stop before any retrieval or
            # downstream provider sees the remaining forbidden value.
            outcome.disposition = "BLOCK"
            outcome.failure = fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION.value
            outcome.findings.append(
                {
                    "rule_kind": "PRIVACY_RESIDUAL_IDENTIFIER",
                    "detail": "A quarantined value remains in downstream assessment content; source preparation requires review.",
                }
            )
            self._name_acute_signal_under_privacy_stop(outcome, assessment)
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # The rows that remain name the dispatched fields (or fields the model
        # classified as clinical); an UNKNOWN among THOSE is still a refusal.
        remaining = fp.assess_model_output(
            payload=assessment,
            # The raw new assessment was fully validated above. Previously
            # accepted structured facts need not have narrative quotations.
            schema={},
            classifications=assessment.get("field_classifications") or [],
        )
        if remaining is not None:
            if remaining.kind is fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION:
                # A privacy stop before the gate: grade the acute findings
                # first, as at the residual-identifier stops (R1b).
                self._name_acute_signal_under_privacy_stop(outcome, assessment)
            return self._stop(outcome, remaining, started)

        # ── the deterministic gate ────────────────────────────────────────
        # Presentation is copied only after privacy quarantine. It cannot
        # alter the disposition; the existing gate below remains authoritative.
        quality = assessment.get("data_quality") or {}
        # Membership-checked quotations are displayed verbatim; model labels
        # remain explicitly unverified and cannot become temporal truth in UI
        # or subsequent Patient360 storage merely by surviving this projection.
        outcome.case_facts = doctor_source_facts(assessment)
        outcome.assessment_presentation = {
            "output_language": target_language,
            "required_clinician_inputs": list(blocking_missing_facts(quality)),
            "clinical_data_conflicts": [
                str(row.get("detail") or "")
                for row in quality.get("contradictions") or []
                if isinstance(row, dict) and str(row.get("detail") or "").strip()
            ],
            "uncertainty": list(quality.get("stale_or_uncertain") or []),
            "disposition_reason": str(assessment.get("disposition_reason") or "")
            if str(assessment.get("proposed_disposition") or "").upper() in {"HOLD", "BLOCK"}
            else "",
        }
        gate = self._gate(assessment, source_ids)
        outcome.findings.extend(finding.as_dict() for finding in gate.findings)
        outcome.disposition = gate.disposition
        # THE MODEL'S OWN HOLD CARRIES ITS REASON. The engine honours a model
        # that proposes HOLD/BLOCK (an alarm raised is information), but a hold
        # with no policy finding behind it reached the doctor as a generic
        # "confirm the context". The stated reason becomes a finding, so the
        # question the doctor sees is the one the model actually asked.
        proposed = str(assessment.get("proposed_disposition") or "").upper()
        if proposed in {"HOLD", "BLOCK"} and gate.disposition != "PROCEED":
            outcome.findings.append(
                {
                    "rule_kind": "MODEL_PROPOSED_DISPOSITION",
                    "subject": proposed,
                    "detail": str(assessment.get("disposition_reason") or "").strip()
                    or "layer 1 proposed this disposition without stating a reason",
                    "policy_rule_id": "assessment:proposed_disposition",
                }
            )
        # MISSING SAFETY INFORMATION IS NOT SOLVED BY A LARGER BUDGET.
        reconcile = hold_rather_than_spend(signal)
        if reconcile is not None:
            kind = (
                fp.FailureKind.ACUTE_RISK_UNRESOLVED
                if signal.unresolved_acute_count and not signal.missing_required_count
                else fp.FailureKind.REQUIRED_FACT_MISSING
                if hasattr(fp.FailureKind, "REQUIRED_FACT_MISSING")
                else fp.FailureKind.MISSING_REQUIRED_FIELDS
            )
            # STRICTER OF THE TWO, never an assignment. This overwrote the
            # gate's disposition, so a case the policy bundle required to be
            # BLOCKED was recorded as merely HELD whenever the budget reconciler
            # also fired — the reconciler answering a question the gate had
            # already answered, in the less strict direction. Today both stop
            # the run, so nothing shipped; a softening that is currently
            # harmless is still a softening.
            #
            # WHAT a missing fact COSTS is a clinical judgement, so the bundle
            # says it. This line read a hardcoded "HOLD" and consulted no
            # policy at all — the one piece of clinical determinism left in a
            # module whose whole premise is "clinical meaning as DATA, never as
            # code" (policy/bundle.py). `engine.py` already grades the gate's
            # own REQUIRED_FACT_MISSING from this same key; the reconciler
            # disagreeing with the gate about the same rule was the defect.
            #
            # The default stays HOLD, so a bundle that says nothing behaves
            # exactly as before. An unresolved ACUTE signal keeps its hardcoded
            # stop: the gate grades those per category through
            # `uncertain_disposition`, and this is the second net under them.
            if kind is fp.FailureKind.REQUIRED_FACT_MISSING:
                required = str(
                    self._policy.acute_disposition_rules.get("REQUIRED_FACT_MISSING", "HOLD")
                )
            else:
                required = "HOLD"
            outcome.disposition = _stricter(outcome.disposition, required)
            # A run that PROCEEDS has no failure to report. The absences still
            # travel: the finding below names them, `disclosed_absences` lists
            # them, and the author plans around them. Setting `failure` anyway
            # would label a delivered plan with the reason it was nearly not.
            if required != "PROCEED":
                outcome.failure = kind.value
            # NAME WHAT IS MISSING. "5 required fact(s) missing" gave the
            # clinician a count and no question (job 853edf65); the names are
            # in layer 1's answer, so they travel with the finding.
            missing = blocking_missing_facts(assessment.get("data_quality") or {})
            unresolved = [
                str(row.get("rule_id") or "")
                for row in (assessment.get("acute_findings") or [])
                if isinstance(row, dict) and str(row.get("state") or "").upper() == "UNCERTAIN"
            ]
            detail = reconcile
            if missing:
                detail += " — missing: " + "; ".join(missing[:8])
            if unresolved:
                detail += " — unresolved acute signals: " + "; ".join(
                    u for u in unresolved[:6] if u
                )
            finding = fp.decide(kind, detail).as_dict()
            if missing and not unresolved:
                finding["clinician_requests"] = list(missing)
            outcome.findings.append(finding)
        outcome.disclosed_absences = disclosed_missing_facts(assessment.get("data_quality") or {})
        # GENERATE BROADLY, WARN PRECISELY (owner rule, 2026-09-29).
        #
        # A clinical HOLD or BLOCK used to end the run here with one call and no
        # plan: any acute finding (the draft bundle's empty taxonomy grades every
        # one as UNKNOWN_RULE_ID -> HOLD), a contradiction, a missing stability
        # fact or the model's own HOLD. The doctor received a question and
        # nothing to review. The concern is now the plan's review state:
        # the full clinician-facing plan is authored and verified, it carries
        # the first call's own quote-backed explanation, and a current acute
        # condition keeps the plan from any patient until the doctor records
        # that activation is permitted (approval_use_case). Privacy and
        # integrity stops are not clinical and still stop.
        gate_disposition = outcome.disposition
        outcome.safety_review = build_safety_review(
            assessment=assessment,
            gate_disposition=gate_disposition,
            hold_details=outcome.clinical_hold_details,
            blocking_missing_facts=blocking_missing_facts(assessment.get("data_quality") or {}),
            target_language=target_language,
            source_bound_localization=True,
        )
        if is_clinical_hold(gate_disposition, outcome.findings):
            outcome.findings.append(
                {
                    "kind": "clinical_safety_review",
                    "outcome": "PROCEED",
                    "subject": outcome.safety_review["state"],
                    "detail": (
                        f"the gate graded this case {gate_disposition}; the plan is generated "
                        f"for the doctor with review state {outcome.safety_review['state']}"
                    ),
                }
            )
            outcome.disposition = "PROCEED"
            outcome.failure = None
        if outcome.disposition != "PROCEED":
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # FACTS GET IDENTITIES THE AUTHOR CAN CITE. The author is told to cite
        # patient_fact_id, but an assessed fact carried only its source_id, so
        # the model invented fact ids and the membership gate refused dozens of
        # true statements at admission (staging chain 3ada86e1 -> 3929261c,
        # 2026-09-05). Assigned by the server, after the gate, in order.
        assessment = with_fact_ids(assessment)
        assessment["_required_context_disclosures"] = conflict_disclosure_sources(outcome.findings)
        assessment["_required_context_disclosures"].extend(
            safety_review_disclosures(outcome.safety_review)
        )
        # The author writes FOR the review state: a plan for a patient with a
        # current acute concern is the clinician-facing plan appropriate to that
        # context, not an abstention. Only the state, reason and the named
        # concerns travel; the quotations stay with the artifact.
        assessment["_clinical_safety_review"] = {
            "state": outcome.safety_review.get("state"),
            "reason": outcome.safety_review.get("reason"),
            "concerns": [
                {key: row.get(key) for key in ("rule_id", "state", "concern", "required_action")}
                for row in outcome.safety_review.get("concerns") or []
            ],
        }
        # Successful artifacts publish only independently verified translations.
        # Held assessments return above without a new author/translation call.
        outcome.disclosed_absences = []

        await report("match_exercises")
        registry_started = time.monotonic()
        # WHAT THE CATALOGUE WAS ASKED FOR. One case, four languages, and the
        # Russian run of 2026-09-06 came back with cardiology rows for a stroke
        # (job b5047e27). The request that produced that pool was invisible.
        targeting = assessment.get("registry_targeting") or {}
        outcome.registry_targeting = {
            "specialties": [str(v) for v in (targeting.get("specialties") or [])],
            "condition_keywords": [str(v) for v in (targeting.get("condition_keywords") or [])],
            "body_regions": [str(v) for v in (targeting.get("body_regions") or [])],
            # Only maintained identities from the exact offered snapshot enter
            # public diagnostics. Unknown authored text remains protected.
            "functional_targets": [],
        }
        candidates = await self._registry_candidates(assessment)
        target_observations = getattr(candidates, "functional_targeting", None) or {
            "state": "unobserved", "scope": "legacy_or_unreported_pool", "targets": []
        }
        outcome.registry_targeting["functional_target_observations"] = target_observations
        outcome.registry_targeting["functional_targets"] = list(dict.fromkeys(
            name
            for item in target_observations.get("targets", [])
            for name in item.get("canonical_names", [])
        ))
        outcome.segment_seconds["registry_retrieval"] = round(
            time.monotonic() - registry_started, 3
        )
        outcome.registry_offered = len(candidates)
        outcome.registry_pool_ids = [
            str(getattr(row, "exercise_id", "") or "") for row in candidates
        ]
        signal = dataclasses_replace(signal, registry_coverage=len(candidates))

        # An empty, successfully read catalogue is a supported external-fallback
        # case. Retrieval and independent verification still govern authored
        # exercises. A registry read failure remains a technical failure above.

        # ── retrieval: the server executes what the model planned ─────────
        # THE EVIDENCE QUESTIONS CAME WITH LAYER 1. There is no second call to
        # plan them and no term table to compile them from: naming the
        # literature a set of facts requires is the same reading that produced
        # the facts. A case whose questions are inadequate is a case layer 1
        # answered badly, and that is a HOLD, not another reasoning stage.
        planned = list(assessment.get("evidence_queries") or [])
        if self._execution.explicit_need_states:
            from .evidence_need_routing import route_needs
            try:
                planned, outcome.evidence_need_routing, disclosures = route_needs(planned)
            except (ValueError, TypeError, AttributeError):
                return self._stop(outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "Evidence need routing is missing a valid state, identity or explanation."), started)
            if any(row["declared_state"] == "TECHNICAL_FAILURE" for row in outcome.evidence_need_routing):
                return self._stop(outcome, fp.decide(fp.FailureKind.LOCAL_RUNTIME_FAILURE,
                    "Assessment reports an unresolved technical need; literature cannot repair it."), started)
            assessment.setdefault("_required_context_disclosures", []).extend(disclosures)
        if self._execution.minimum_evidence:
            supplementary = [q for q in planned if q.get("status") != "REQUIRED"]
            planned = [q for q in planned if q.get("status") == "REQUIRED"]
            if supplementary:
                outcome.findings.append({
                    "kind": "supplementary_searches_not_requested", "outcome": "PROCEED",
                    "detail": "Policy limits retrieval to the assessment's required knowledge gaps.",
                    "paths": [str(q.get("query_id") or "") for q in supplementary],
                    "subjects": {
                        str(q.get("query_id") or ""): {
                            "text": " — ".join(
                                str(q.get(key) or "").strip()
                                for key in ("intervention", "condition")
                                if str(q.get(key) or "").strip()
                            )[:SUBJECT_MAX_CHARS],
                            "source": "evidence",
                        }
                        for q in supplementary
                        if str(q.get("condition") or q.get("intervention") or "").strip()
                    },
                })
        decision: RoutingDecision = route(assessment=structured_assessment)
        outcome.routing_reasons = dict(decision.reasons)
        if not planned and not self._execution.minimum_evidence:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "layer 1 named no evidence question for this case",
                ),
                started,
            )

        # A question ID is a coverage/provenance key, not a clinical label.
        # Distinct searches sharing one ID cannot produce an auditable receipt.
        # Reject that malformed assessment before buying any evidence search.
        question_keys: dict[str, tuple[Any, ...]] = {}
        for query in planned:
            identifier = str(query.get("query_id") or "").strip()
            key = retrieval_group_key(query)
            if not identifier or (identifier in question_keys and question_keys[identifier] != key):
                return self._stop(
                    outcome,
                    fp.decide(
                        fp.FailureKind.MISSING_REQUIRED_FIELDS,
                        "Evidence question identifiers are missing or assigned to distinct questions.",
                    ),
                    started,
                )
            question_keys[identifier] = key

        # AT MOST N DISTINCT SEARCHES (A-CALL-4). Required questions first, in the
        # order layer 1 wrote them; what does not fit is disclosed, never silent.
        planned, capped = cap_evidence_queries(planned, self._max_evidence_queries)
        if capped:
            outcome.findings.append(
                {
                    "kind": "evidence_queries_capped",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(capped)} evidence question(s) beyond the cap of "
                        f"{self._max_evidence_queries} distinct searches were not run"
                    ),
                    "paths": [str(q.get("query_id") or "") for q in capped],
                    # A search is named by what it looked for; PubMed queries are English.
                    "subjects": {
                        str(q.get("query_id") or ""): {
                            "text": " — ".join(
                                str(q.get(key) or "").strip()
                                for key in ("intervention", "condition")
                                if str(q.get(key) or "").strip()
                            )[:SUBJECT_MAX_CHARS],
                            "source": "evidence",
                        }
                        for q in capped
                        if str(q.get("condition") or q.get("intervention") or "").strip()
                    },
                    # A REQUIRED question can fall past the cap under PROCEED;
                    # the count makes that visible without reading every path.
                    "required_dropped": sum(
                        1 for q in capped if str((q or {}).get("status")) == "REQUIRED"
                    ),
                }
            )

        # Retrieval is server work between two layers, and it is not instant.
        # Naming it keeps the screen moving through a window that would
        # otherwise look like the assessment had stalled.
        await report("retrieve_evidence")
        retrieval_started = time.monotonic()
        deadline_hit = False
        # All batches, semaphore waits and source retries share one window.
        # Deduplicate for instrumentation; batches cannot extend the deadline.
        distinct_queries = len({retrieval_group_key(q) for q in planned if isinstance(q, dict)})
        batches = max(
            1, (distinct_queries + self._RETRIEVAL_CONCURRENCY - 1) // self._RETRIEVAL_CONCURRENCY
        )
        from app.features.plan_generation.application.dispatch_budget import evidence_time_budget
        retrieval_deadline_s = evidence_time_budget(
            configured=self._evidence_deadline_s, batches=batches,
            remaining=generation_seconds_remaining(self._generation_deadline),
        )
        try:
            # REQUIRED RETRIEVAL HAS A FINITE BATCH-COUNT DEADLINE (A-CALL-4).
            # Read adapters also enforce the remaining worker lease.
            # Only THIS timer's expiry is the deadline; a source's own
            # TimeoutError is re-raised, as `read_within_lease` does. Raised
            # outside the handler, so no TimeoutError is chained:
            # `technical_failure_summary` reports the innermost cause, and a
            # TimeoutError reads as PROVIDER_TIMEOUT, a model fault.
            timer = asyncio.timeout(retrieval_deadline_s)
            try:
                async with timer:
                    pack = await self._retrieve(planned)
            except TimeoutError:
                if not timer.expired():
                    raise
                deadline_hit = True
            if deadline_hit:
                raise EvidenceSourceUnreachable(
                    f"evidence retrieval exceeded its {retrieval_deadline_s:g} s deadline"
                )
        except (EvidenceSourceUnreachable, CandidateJobBudgetBoundary) as exc:
            outcome.technical_failure = technical_failure_summary(exc)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.EVIDENCE_SOURCE_UNREACHABLE,
                    "Read-only evidence retrieval paused at the worker lease boundary."
                    if isinstance(exc, CandidateJobBudgetBoundary)
                    # A deadline hit is recorded distinctly from a source outage.
                    else f"Evidence retrieval exceeded its {retrieval_deadline_s:g} s deadline."
                    if deadline_hit
                    else "The configured evidence sources could not be reached.",
                ),
                started,
            )
        finally:
            # Empty and failed searches are part of the same audit as hits.
            outcome.evidence_query_audit = list(getattr(self._evidence, "query_audit", []) or [])
            outcome.segment_seconds["evidence_retrieval"] = round(
                time.monotonic() - retrieval_started, 3
            )
        outcome.evidence_retrievals = len(planned)
        outcome.evidence_pack_size = len(pack)
        if pack and self._policy.retraction_freshness_requirements.get("unknown_status") == "disclose":
            outcome.findings.append({
                "kind": "evidence_retraction_status_limited", "outcome": "PROCEED",
                "detail": "Source retraction checks are limited to supplied publication metadata and the local registry. Current worldwide retraction status is not independently certified; Doctor review is required.",
            })

        # Zero hits is a genuine evidence gap, not proof of an outage. The
        # typed unreachable path above is technical and retryable. A completed
        # empty search cannot support an authored plan either, and it is
        # technical too (C4), under its own code: the empty answer is frozen in
        # the checkpoint, so retrying this job cannot change it.
        required = [q for q in [*planned, *capped] if str((q or {}).get("status")) == "REQUIRED"]
        covered_ids = {query_id for article in pack for query_id in article.query_ids}
        missing_ids = list(dict.fromkeys(
            str(q.get("query_id") or "") for q in required
            if str(q.get("query_id") or "") not in covered_ids
        ))
        # Historical policies allowed partial packs and withheld unsupported
        # claims at verification. Complete required-question coverage belongs
        # to the versioned minimum-evidence policy, not old checkpoints.
        coverage_stops = bool(missing_ids) and not self._execution.allow_empty_external_pack and (
            self._execution.minimum_evidence or not pack
        )
        if missing_ids:
            outcome.findings.append({
                "kind": "required_evidence_coverage_gap",
                "outcome": "STOP" if coverage_stops else "DOCTOR_ATTENTION",
                "detail": f"{len(missing_ids)} required evidence question(s) have no retrieved source.",
                "paths": missing_ids,
                "subjects": {
                    str(q.get("query_id") or ""): {
                        "text": " — ".join(
                            str(q.get(key) or "").strip()
                            for key in ("intervention", "condition")
                            if str(q.get(key) or "").strip()
                        )[:SUBJECT_MAX_CHARS],
                        "source": "evidence",
                    }
                    for q in required if str(q.get("query_id") or "") in missing_ids
                },
            })
        if coverage_stops:
            outcome.technical_failure = self._evidence_not_found(outcome)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.EVIDENCE_UNAVAILABLE,
                    f"{len(missing_ids)} required question(s) have no retrieved source",
                ),
                started,
            )

        # ── LAYER 2: AUTHOR ───────────────────────────────────────────────
        await report(LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value)
        authored, call = await self._author(
            assessment=assessment,
            pack=pack,
            candidates=candidates,
            target_language=target_language,
            signal=signal,
            original_sources=original_sources,
        )
        outcome.calls.append(call)
        outcome.logical_stages += (LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,)
        statements = canonicalise_claim_paths(list(authored.get("statements") or []))
        # ID MEMBERSHIP IS CHECKED PER CLAIM HERE, NOT OVER THE WHOLE PAYLOAD.
        #
        # At the assessment, an invented source id poisons the facts and the
        # whole answer is refused. At authoring it must not: one bad citation
        # among a hundred good claims is a claim to WITHHOLD, and refusing the
        # artifact whole is the incumbent failure mode this design exists to
        # remove — a complete plan destroyed over one line. `_admit_statements`
        # below drops exactly the offending claims and the artifact discloses
        # them; if nothing survives, the run holds.
        failure = fp.assess_model_output(payload=authored, schema=GROUNDED_REHAB_PLAN_SCHEMA)
        if failure is not None:
            return self._stop(outcome, failure, started)

        # THE LANGUAGE WAS REQUESTED, NOT NEGOTIATED.
        #
        # The artifact took `authored.get("target_language") or target_language`,
        # so an author that answered in the wrong language had the artifact
        # relabelled to match its answer instead of being refused. A Russian
        # patient would have received an English plan carrying the word
        # "English" — correctly labelled and useless. A mismatch is a language
        # error, and the verifier has a verdict for exactly that.
        # AN AUTHOR THAT DECLINED IS A STOP, NOT AN EMPTY ACTIONABLE PLAN. The
        # delivered schema lets layer 2 abstain (contraindicated, insufficient
        # information, evidence unavailable); the runner then validated the
        # body, silently dropped its phases and marked it actionable (Codex
        # finding 10). The abstention is the outcome: a clinical hold, or a
        # technical failure when it is for want of evidence (C4).
        authored_verdict = str((authored.get("plan") or {}).get("verdict") or "").lower()
        if authored_verdict in ABSTAINING_PLAN_VERDICTS:
            reason = str((authored.get("plan") or {}).get("abstention_reason") or "")
            if outcome.assessment_presentation is not None:
                outcome.assessment_presentation["disposition_reason"] = reason
                outcome.assessment_presentation["reason_source"] = "author_abstention"
            # AN AUTHOR THAT FOUND NO USABLE EVIDENCE REPORTS AN OUTAGE, not a
            # patient finding (C4). Contraindicated and insufficient information
            # are the author's clinical stop and stay a hold.
            kind = (
                fp.FailureKind.EVIDENCE_UNAVAILABLE
                if authored_verdict == "evidence_unavailable"
                else fp.FailureKind.AUTHOR_ABSTAINED
            )
            if kind is fp.FailureKind.EVIDENCE_UNAVAILABLE and not pack:
                # Over an empty pack a retry replays the same frozen searches,
                # so it is as final as the zero-hit stop above. Over a non-empty
                # pack a fresh authoring can help, and it stays retryable.
                outcome.technical_failure = self._evidence_not_found(outcome)
            return self._stop(
                outcome,
                fp.decide(kind, f"layer 2 abstained ({authored_verdict}): {reason[:200]}"),
                started,
            )

        declared = str(authored.get("target_language") or "")
        if declared and declared != target_language:
            # A LABEL IS ONE FIELD. The plan's own words decide, leaf by leaf,
            # below (A-CLIN-4); a wrong tag on a plan written in the right script
            # used to fail the whole generation.
            outcome.findings.append(
                {
                    "kind": "declared_language_mismatch",
                    "outcome": "PROCEED",
                    "detail": f"the author declared {declared!r}; the plan language is {target_language!r}",
                }
            )

        await report("validate_prescriptions")
        try:
            localized_claims = disclosure_claims(assessment, {**authored, "statements": statements})
        except ValueError as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS, str(exc)), started
            )
        # THE CALENDAR FOLLOWS THE ONE GROUNDED CLAIM. Day counts are derived
        # from `plan_metadata.total_duration_weeks` before anything reads them:
        # the verifier sees the derived numbers as structure, the schedule is
        # built from them, and the author is never asked to restate them.
        authored["plan"], outcome.timeline = derive_timeline(authored.get("plan"))
        problems = validate_plan_body(authored.get("plan"))
        if problems:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"the authored plan is not usable: {problems[:6]}",
                ),
                started,
            )
        # THE ENTITY GRADES THE BODY HERE, NOT AFTER LAYER 3. The wire schema
        # binds the provider; GeneratedPlan is what the server, the API and the
        # doctor screen read. Staging job 3df322e9 (2026-09-06) reached PROCEED
        # and then failed `GeneratedPlan.model_validate` in the runner - a
        # non-ISO start_date the wire schema allowed - so a paid verification
        # ended as UNEXPECTED_ERROR. The two schemas are now held equal by
        # tests/unit/test_author_schema_is_as_strict_as_the_domain.py; this
        # names any residual mismatch as a typed failure before layer 3 is
        # bought, with the offending fields.
        try:
            GeneratedPlan.model_validate(authored.get("plan"))
        except PydanticValidationError as exc:
            where = [
                ".".join(str(part) for part in error.get("loc", ()))
                + ": "
                + str(error.get("msg", ""))[:80]
                for error in exc.errors()[:6]
            ]
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    f"the authored plan does not satisfy the domain contract: {where}",
                ),
                started,
            )

        # AN ARTIFACT THAT SAYS NOTHING IS NOT A VERIFIED ARTIFACT.
        #
        # An empty statement list made every downstream check agree by silence:
        # the schema check passes (it inspects top-level keys), the verifier is
        # never called (there is nothing to batch), the omission check finds no
        # omission, and the run returned PROCEED with a policy-stamped artifact.
        # A model that produced nothing was indistinguishable from a verified
        # plan. Absence of content is a technical failure, never permission.
        if not statements or not (authored.get("plan") or {}):
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "the author returned no plan content to verify",
                ),
                started,
            )

        # The patient-fact ids a statement may cite are the ones THIS run holds:
        # the record's source ids and the sources layer 1's facts cite. Anything
        # else is an invention with a plausible name (Codex finding 8).
        patient_fact_ids = (
            {str(s) for s in source_ids}
            | {
                str(fact.get("source_id") or "")
                for fact in (assessment.get("facts") or [])
                if isinstance(fact, dict)
            }
            | {
                str(fact.get(key) or "")
                for fact in (assessment.get("facts") or [])
                if isinstance(fact, dict)
                for key in ("fact_id", "id")
                if fact.get(key)
            }
        )
        patient_fact_ids.discard("")
        source_violations = body_source_violations(
            authored.get("plan") or {},
            evidence_ids={item.pmid for item in pack},
            registry_ids={item.exercise_id for item in candidates},
            fact_ids=patient_fact_ids,
        )
        if source_violations:
            outcome.withheld_paths.extend(source_violations)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    "The plan body cites sources absent from this episode: "
                    + ", ".join(source_violations[:6]),
                ),
                started,
            )
        # The independent verifier must see the exact canonical text that can
        # be delivered, not the author's synonym followed by a later rewrite.
        try:
            authored["plan"], _, rebound = bind_media(
                authored.get("plan") or {},
                {row.exercise_id: row for row in candidates},
                target_language,
                include_media=False,
            )
        except RegistryTranslationUnavailable as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, str(exc)), started
            )
        outcome.registry_names_rebound.extend(rebound)
        # ADMIT THE AUTHOR'S STATEMENTS FIRST, ALL OF THEM. Every citation is
        # membership-checked here, including statements that will fold into a
        # server leaf question; a folded statement is still the author's claim.
        kept, withheld, model_authored = self._admit_statements(
            statements, pack, candidates, patient_fact_ids=patient_fact_ids
        )
        authored_any = any(isinstance(s, dict) for s in statements)
        # AN AUTHOR WHOSE EVERY OWN CLAIM WAS WITHHELD HAS NOT AUTHORED A PLAN.
        # The server's leaf questions would still be askable, but a body whose
        # every citation was invented is not one to verify leaf by leaf.
        if authored_any and not kept:
            outcome.withheld_paths.extend(path for path, _ in withheld)
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    f"every authored claim was withheld: {[p for p, _ in withheld][:6]}",
                ),
                started,
            )
        # THE SERVER ASKS ABOUT EVERY LEAF, built from the statements that
        # survived admission: each leaf question carries the author's admitted
        # support for that path, and a statement at the leaf path folds in.
        # THE REGISTRY SPEAKS FOR ITSELF. For every exercise bound to a
        # registry row the server states the row's dose range against the
        # prescribed dose as REGISTRY support; the author is not paid to.
        kept.extend(
            registry_support_statements(
                authored.get("plan") or {}, {row.exercise_id: row for row in candidates}
            )
        )
        # Citation membership and unresolved clinical requirements are separate.
        # Rejecting a missing/invented source must not erase the author's Doctor
        # question. These constraint objects carry no provenance and cannot
        # admit that rejected citation as support.
        authored_constraints = [
            {
                "claim_path": str(row.get("claim_path") or ""),
                "support_state": str(row.get("support_state") or "SUPPORTED"),
                "missing_support": list(row.get("missing_support") or []),
                "clarification_request": str(row.get("clarification_request") or ""),
            }
            for row in statements
            if (
                row.get("support_state") == "UNSUPPORTED"
                or any(str(value or "").strip() for value in row.get("missing_support") or [])
                or str(row.get("clarification_request") or "").strip()
            )
        ]
        kept = with_plan_leaf_claims(
            kept, authored.get("plan") or {}, authored_constraints=authored_constraints
        )
        author_constraints_by_path = {
            row["claim_path"]: row["authored_constraints"]
            for row in kept if row.get("authored_constraints")
        }
        kept.extend(localized_claims)
        # Admission refusals are the author's statements, disclosed on the
        # record; they do not by themselves remove a plan leaf, because the
        # server's own question about that leaf is still put to the verifier.
        for path, reason in withheld:
            outcome.withheld_reasons.setdefault(path, f"admission:{reason}")
        outcome.withheld_paths.extend(path for path, _ in withheld)
        # Origin belongs to the actual body, even when the author supplied no
        # exercise side statement and the server created its leaf claim. A
        # synthetic side-statement path must not invent an extra exercise.
        model_authored = [
            str(exercise.get("name") or f"phases.{phase_index}.exercises.{exercise_index}")
            for phase_index, phase in enumerate((authored.get("plan") or {}).get("phases") or [])
            for exercise_index, exercise in enumerate(phase.get("exercises") or [])
            if not (exercise.get("exercise_id") or exercise.get("registry_id"))
        ]
        outcome.model_authored_exercises.extend(model_authored)

        # THE SAME SILENCE, REACHED A SECOND WAY. If every statement was
        # withheld for citing something invented, nothing remains to verify and
        # the run must hold rather than deliver an empty plan.
        if not kept:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.UNKNOWN_ID_REFERENCED,
                    f"every authored claim was withheld: {outcome.withheld_paths[:6]}",
                ),
                started,
            )

        # The author's safety wording as authored, before any repair touches
        # it: what the doctor is offered if verification does not support it.
        authored_safety = json.loads(
            json.dumps(
                {
                    key: (authored.get("plan") or {}).get(key)
                    for key in sorted(DOCTOR_COMPLETABLE_SECTIONS)
                },
                ensure_ascii=False,
            )
        )
        coverage_claims = json.loads(json.dumps(kept, ensure_ascii=False))
        # ── LAYER 3: VERIFY ───────────────────────────────────────────────
        await report(LLMFunction.VERIFY_COMPLETE_ARTIFACT.value)
        signal = dataclasses_replace(signal, claim_count=len(kept))
        verdicts, calls = await self._verify(
            statements=kept,
            citation_statements=statements,
            assessment=assessment,
            pack=pack,
            target_language=target_language,
            signal=signal,
            plan=authored.get("plan") or {},
            candidates=candidates,
            original_sources=original_sources,
        )
        # Booked from the wall clock `_verify()` measured around its own
        # `asyncio.gather` (RC-11 fix round 2, Minor), not summed from the
        # batches' own latencies (fix round 1) and not the whole method (which
        # also bills dedup, evidence/registry trimming, JSON building, envelope
        # grading and alias expansion as LLM time). Concurrent batches overlap,
        # so summing their `latency_ms` double-counts the overlapped time; two
        # concurrent 30s batches are not 60s of wall time. The generic
        # per-call loop below skips this stage's key for the same reason.
        outcome.segment_seconds["llm:verify_complete_artifact"] = getattr(
            self, "_verify_gather_seconds", 0.0
        )
        outcome.calls.extend(calls)
        outcome.logical_stages += (LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,)

        from .recommendation_coverage import coverage_schema
        # A claim the verifier did not answer is not a claim that passed.
        omission = fp.assess_model_output(
            payload={
                "contract_version": CONTRACT_VERSION,
                "policy_version": self._policy.policy_version,
                "verdicts": verdicts,
            },
            schema=coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, [q["query_id"] for q in assessment.get("evidence_queries") or []]) if self._execution.explicit_need_states else ARTIFACT_VERIFICATION_SCHEMA,
            submitted_claim_paths=[str(s.get("claim_path")) for s in kept],
            verdicts=verdicts,
        )
        if omission is not None and omission.kind != fp.FailureKind.VERIFIER_OMITTED_CLAIM:
            # A malformed envelope is not silence about one claim; it still stops.
            return self._stop(outcome, omission, started)
        if omission is not None:
            # A CLAIM NOBODY ANSWERED IS WITHHELD, AND SAID SO (C4). The run does
            # not stop: a leaf without a verdict is pruned below with every other
            # uncovered leaf, and validation decides whether what remains is a plan.
            answered = {str(row.get("claim_path") or "") for row in verdicts}
            unanswered = [
                str(s.get("claim_path")) for s in kept if str(s.get("claim_path")) not in answered
            ]
            outcome.withheld_paths.extend(unanswered)
            for path in unanswered:
                outcome.withheld_reasons.setdefault(path, "verification:NO_VERDICT")
            outcome.findings.append(
                {
                    "kind": fp.FailureKind.VERIFIER_OMITTED_CLAIM.value,
                    "outcome": "PROCEED",
                    "detail": omission.detail,
                    "paths": unanswered,
                    "subjects": subjects_for(unanswered, plan=authored.get("plan") or {}),
                }
            )
            kept = [s for s in kept if str(s.get("claim_path")) in answered]

        # A VALUE IN THE WRONG SCRIPT IS ONE LEAF'S PROBLEM (A-CLIN-4, RC-06). Each
        # such leaf becomes a repairable LANGUAGE_MEANING_ERROR, so the one
        # bounded repair rewrites it or it is withheld on its own; the plan is
        # never failed whole for it. The rows say they are the server's
        # (SERVER_SCRIPT_CHECK), so the signed artifact never passes them off as
        # layer-3 verdicts, and the instruction names the SCRIPT: "uz" alone
        # never told the repair that Uzbek here means Latin.
        #
        # A VERIFIER REFUSAL OF THE SAME LEAF STANDS, whichever of its rows it
        # is: only a leaf no row refuses is replaced. The refusal carries the
        # script problem too, and the script instruction wherever the verifier
        # already sent it to the repair; a server note never makes a refusal
        # the verifier left unrepairable into a repairable one.
        from app.features.plan_generation.infrastructure.language_check import (
            required_script_note,
        )

        script_codes = ["WRONG_OUTPUT_SCRIPT", "SERVER_SCRIPT_CHECK"]
        script_instruction = (
            f"Write this value in {required_script_note(target_language)}; "
            "keep its clinical meaning and every number."
        )
        offered_ids = {item.exercise_id for item in candidates}
        script_injected: set[str] = set()
        for leaf in wrong_script_leaves(
            authored.get("plan") or {}, target_language, registry_ids=offered_ids
        ):
            refusals = [
                row
                for row in verdicts
                if str(row.get("claim_path")) == leaf and str(row.get("verdict")) != "SUPPORTED"
            ]
            for row in refusals:
                if needs_repair([row])[0]:
                    row["repair_instruction"] = " ".join(
                        filter(None, [str(row.get("repair_instruction") or ""), script_instruction])
                    )
                row["reason_codes"] = list(row.get("reason_codes") or []) + script_codes
            if refusals:
                continue
            script_injected.add(leaf)
            verdicts = [row for row in verdicts if str(row.get("claim_path")) != leaf]
            verdicts.append(
                {
                    "claim_path": leaf,
                    "verdict": "LANGUAGE_MEANING_ERROR",
                    "repairable": True,
                    "reason_codes": script_codes,
                    "source_ids": [],
                    "repair_instruction": script_instruction,
                }
            )

        # ── the one repair, only for what a repair could fix ───────────────
        repair, why, repairable = needs_repair(verdicts)
        # THE PROGRAMME LENGTH IS CONFIRMED BY THE DOCTOR, NEVER REPAIRED.
        # The timeline is never pruned (below): a refused length is delivered
        # as authored and approval waits for the doctor (TIMELINE_AWAITING_DOCTOR),
        # whatever a repair returns. So a repair of it could only cost money
        # and, when its patch was later refused, overwrite the authored value
        # the finding names as delivered. Measured on deployed staging (engine
        # 59eb4abf): job 2403fc0e bought a repair (13,233 input tokens, $0.072)
        # for its one refused claim, the length, and it answered ABSTAIN; since
        # 2026-09-29 nine repairs touched the timeline and none produced a
        # verified one; job 5ed9e873 delivered a recheck-refused repaired length.
        length_paths = set(timeline_paths(authored.get("plan") or {}))
        if length_paths.intersection(repairable):
            repairable = [path for path in repairable if path not in length_paths]
            if not repairable:
                repair = False
                why = "only the programme length was refused; the doctor confirms it, nothing to repair"
        leaf_paths = set(consequential_plan_leaves(authored.get("plan") or {}))
        # Freeze content authority before statement repair/withholding changes
        # the record. Admission and author-statement refusals remain disclosed,
        # but only the independently asked content verdict can delete a leaf.
        refused_content_paths = {
            str(row.get("claim_path"))
            for row in verdicts
            if str(row.get("claim_path")) in leaf_paths and str(row.get("verdict")) != "SUPPORTED"
        }
        # THE AUTHOR'S SENTENCES BENEATH A LEAF ARE NOT LEAVES. The patch
        # contract can replace a server leaf (typed JSON) or a prose
        # `statements.*` claim, and nothing else; an author statement filed
        # under `safety_alerts.1` or `uncertainty.0` is neither. Such a
        # rejected sentence used to cancel the whole repair (the gate below
        # treated it as an unknown selector), which is how ten repairable
        # findings became a hold on staging job d997a4cd (2026-09-06). The
        # sentence is the author's justification, not the delivered content:
        # when its leaf is itself being repaired, the replacement carries the
        # content and the sentence is withheld; when its leaf was SUPPORTED as
        # a whole, the sentence is withheld and the leaf stands. `prune_plan`
        # removes exercises and sections, never a sentence's sub-path, so the
        # verified content is untouched either way.
        folded_sentences: list[str] = []
        for path in list(repairable):
            if path.startswith("statements.") or path in leaf_paths:
                continue
            parent = next((leaf for leaf in leaf_paths if path.startswith(leaf + ".")), None)
            if parent is None:
                continue  # an unknown selector: the gate below refuses the repair
            folded_sentences.append(path)
            repairable.remove(path)
        if folded_sentences:
            outcome.withheld_paths.extend(folded_sentences)
            kept = [s for s in kept if str(s.get("claim_path")) not in set(folded_sentences)]
            verdicts = [
                row for row in verdicts if str(row.get("claim_path")) not in set(folded_sentences)
            ]
            if not repairable:
                repair = False
                why = "only author sentences beneath verified leaves were rejected; withheld, nothing to repair"
        # Never purchase a correction for an unknown selector or a parent whose
        # accepted descendant would be modified as a side effect. DROP THOSE
        # PATHS, NOT THE REPAIR.
        #
        # This set `repair = False` for the whole gate, so one path naming
        # nothing the repair could act on cancelled every path it could:
        # production job 28bcc48c (2026-09-07) listed `reassessment`,
        # `phases.1.exercises.0` and `plan_metadata.start_date` as repairable,
        # skipped on the first, and withheld the other two. The doctor lost an
        # exercise from phase two and the plan's start date to a selector that
        # was never the repair's business.
        #
        # A RECURRENCE, not a new defect: cae6fe8 fixed this exact shape for
        # unrepairable claims and the branch below it kept the old behaviour.
        # The unfit paths are withheld and disclosed, exactly as an unrepairable
        # one is, and the repair proceeds on what is left.
        unknown_selectors = [
            path
            for path in repairable
            if not path.startswith("statements.") and path not in leaf_paths
        ]
        if unknown_selectors:
            repairable = [path for path in repairable if path not in set(unknown_selectors)]
            outcome.withheld_paths.extend(unknown_selectors)
            for path in unknown_selectors:
                outcome.withheld_reasons.setdefault(path, "repair:NO_SUCH_LEAF")
            kept = [s for s in kept if str(s.get("claim_path")) not in set(unknown_selectors)]
            outcome.findings.append(
                {
                    "kind": "unrepairable_claims_withheld",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(unknown_selectors)} rejected path(s) named no plan leaf or statement "
                        f"and were withheld rather than repaired: {unknown_selectors[:4]}"
                    ),
                    "paths": list(unknown_selectors),
                    "subjects": subjects_for(list(unknown_selectors), plan=authored.get("plan") or {}),
                }
            )
            if not repairable:
                repair = False
                why = (
                    f"every rejected path named no plan leaf or statement; "
                    f"withheld: {unknown_selectors[:4]}"
                )
            else:
                why = (
                    f"{len(repairable)} repairable claim(s); "
                    f"{len(unknown_selectors)} path(s) named no leaf and were withheld"
                )
        folded_sections = list(getattr(self, "_folded_section_verdicts", []) or [])
        if folded_sections:
            outcome.gates.append(
                {
                    "gate": "granularity",
                    "decision": "folded",
                    "reason": "the server asked per item; these verdicts answered per section",
                    "folded_section_verdicts": folded_sections,
                }
            )
        outcome.gates.append(
            {
                "gate": "repair",
                "decision": "run" if repair else "skipped",
                "reason": why,
                "repairable": list(repairable),
                "unrepairable": [
                    str(row.get("claim_path"))
                    for row in verdicts
                    if str(row.get("verdict")) != "SUPPORTED"
                    and str(row.get("claim_path")) not in set(repairable)
                ],
                "folded_sentences": folded_sentences,
            }
        )
        if repair and self._execution.repair_operations == 0:
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="The signed policy requires Doctor review instead of repair/recheck calls.",
            )
        if repair and physical_calls_available() < 2:
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="the remaining request budget cannot fund both repair and independent recheck; rejected claims are withheld",
            )
        remaining_s = generation_seconds_remaining(self._generation_deadline)
        if repair and remaining_s is not None and remaining_s < 2 * MIN_PROVIDER_CALL_SECONDS:
            # THE DEADLINE IS A BUDGET, NOT A VERDICT. What remains of the one
            # generation deadline cannot fund a repair AND its independent
            # recheck, so neither is bought: every rejected claim is withheld
            # and disclosed below, and the verified rest of the plan is
            # delivered - never a timed-out job.
            repair = False
            outcome.gates[-1].update(
                decision="skipped",
                reason="the generation deadline cannot fund both repair and independent recheck; rejected claims are withheld",
                remaining_seconds=round(max(0.0, remaining_s), 1),
            )
        if repair and outcome.disposition == "PROCEED":
            # These content refusals are outside the existing repair contract.
            # If their removal already breaks the final body invariant, a
            # correction to other paths cannot produce a deliverable plan.
            # Use the same pruning/validation boundary on a copy; script-only
            # findings retain their existing doctor-completable exception.
            irreversible = refused_content_paths - set(repairable) - script_injected
            # A registry exercise the verifier could not support is a draft
            # for the doctor, not an irreversible loss (job f877d26c).
            irreversible -= set(
                draftable_exercise_refusals(
                    authored.get("plan") or {},
                    {row.exercise_id: row for row in candidates},
                    verdicts,
                    irreversible,
                )
            )
            impossible = (
                validate_plan_body(
                    prune_plan(authored.get("plan") or {}, irreversible),
                    doctor_completable=True,
                )
                if irreversible
                else []
            )
            if impossible:
                outcome.withheld_paths.extend(sorted(irreversible))
                for row in verdicts:
                    path = str(row.get("claim_path"))
                    if path in irreversible:
                        outcome.withheld_reasons.setdefault(
                            path, "verify:" + str(row.get("verdict"))
                        )
                outcome.gates[-1].update(
                    decision="skipped",
                    reason="irreversible content refusals already make the final plan incomplete",
                    irreversible_paths=sorted(irreversible),
                    body_problems=impossible,
                )
                return self._stop(
                    outcome,
                    fp.decide(
                        fp.FailureKind.CLAIM_UNVERIFIED,
                        "the plan is incomplete once refused content is removed: "
                        + "; ".join(impossible[:4]),
                    ),
                    started,
                )
        if repair:
            # THE REPAIR BELONGS TO LAYER 3. It is a physical call, recorded
            # and budgeted as one, but it adds no logical layer: the layer that
            # rejected the claim is the layer fixing it, once. It is reported
            # as a durable step inside the verifying phase, so the doctor's
            # screen can say "resolving verification findings" from the record
            # rather than from a guess (spec 4.6); a refresh lands on the same
            # state.
            await report("repair_rejected_artifact_paths")
            try:
                patches, call = await self._repair(
                    repairable,
                    kept,
                    verdicts,
                    pack,
                    signal,
                    target_language,
                    assessment=assessment,
                    candidates=candidates,
                    plan=authored.get("plan") or {},
                )
            except LayerCallFailed as exc:
                # THE CAP IS A BUDGET, NOT A VERDICT. Three layers spend the
                # three requests `MAX_PHYSICAL_CALLS_PER_JOB` allows, so the
                # repair is refused before dispatch -- and that refusal failed
                # a verified plan outright (staging job 5b23e5f7, 2026-09-23).
                # A repair that fixed nothing has an outcome already: the
                # branch below withholds every rejected claim, WITHHELD, NOT
                # FATAL. Any other failure is still a failure.
                if technical_failure_summary(exc)["code"] == "PHYSICAL_CALL_CAP_REACHED":
                    repair = False
                    outcome.gates[-1].update(
                        decision="skipped",
                        reason="the generation's provider-request cap was spent before the repair; "
                        "rejected claims are withheld instead",
                    )
                elif optional_call_may_be_abandoned(exc):
                    # A REPAIR THAT DID NOT FINISH FIXED NOTHING: the rejected
                    # claims are withheld exactly as if it had never been
                    # bought (staging b3f751d6). Its spend is still recorded.
                    _account_abandoned_call(outcome, exc)
                    repair = False
                    outcome.gates[-1].update(
                        decision="not_completed",
                        reason="the repair did not finish inside the generation deadline or its "
                        "provider failed; rejected claims are withheld instead",
                        failure=exc.decision.kind.value,
                    )
                else:
                    raise
        if repair:
            outcome.calls.append(call)
            outcome.repair_used = True
            narrowed: dict[str, str] = {}
            kept, repaired, dropped = self._apply_patches(
                kept,
                patches,
                pack,
                rejected=repairable,
                candidates=candidates,
                patient_fact_ids=patient_fact_ids,
                plan=authored.get("plan") or {},
                narrowed=narrowed,
                target_language=target_language,
            )
            for path, reason in narrowed.items():
                outcome.withheld_reasons[path] = "repair:" + reason
            outcome.repaired_paths.extend(repaired)
            outcome.withheld_paths.extend(dropped)
            try:
                authored["plan"], _, rebound = bind_media(
                    authored.get("plan") or {},
                    {row.exercise_id: row for row in candidates},
                    target_language,
                    include_media=False,
                )
            except RegistryTranslationUnavailable as exc:
                return self._stop(
                    outcome, fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, str(exc)), started
                )
            outcome.registry_names_rebound.extend(rebound)
            if dropped:
                # WITHHELD, NOT FATAL. A claim the repair could not fix from the
                # supplied support is removed from the plan and disclosed. The
                # concern this branch used to hold for - a removed exercise
                # leaving dependent goals or phase criteria behind - is answered
                # deterministically below: `prune_plan` removes the dependents,
                # `validate_plan_body` requires the sections a plan must have,
                # and the domain entity grades the body. If what remains is not
                # a plan, that is a typed failure; it is not a reason to refuse
                # a doctor the rest of a sound draft (staging job 4ac2b65d,
                # 2026-09-06: held over one phase duration).
                for path in dropped:
                    outcome.withheld_reasons.setdefault(path, "repair:UNREPAIRED")
                outcome.findings.append(
                    {
                        "kind": "unrepaired_claims_withheld",
                        "outcome": "PROCEED",
                        "detail": (
                            f"{len(dropped)} rejected claim(s) could not be repaired from the supplied "
                            f"support and were withheld from the plan: {list(dropped)[:4]}"
                        ),
                        "paths": list(dropped),
                        "subjects": subjects_for(list(dropped), plan=authored.get("plan") or {}),
                    }
                )

            # A REJECTION THE REPAIR IGNORED IS STILL A REJECTION.
            #
            # The repair is given the rejected paths and returns patches. It is
            # under no obligation to patch all of them, and it can return
            # nothing at all — and every path it passed over was still REJECTED
            # BY THE VERIFIER. Leaving those in the plan delivered exactly the
            # claims layer 3 refused, with a clean disposition and no trace,
            # because the code only ever looked at what came back rather than at
            # what was asked about. Silence from the repair is not consent.
            answered = set(repaired) | set(dropped)
            ignored = [path for path in repairable if path not in answered]
            if ignored:
                # Silence from the repair is still not consent: the claim is
                # withheld exactly as if it had been refused, and said so.
                outcome.withheld_paths.extend(ignored)
                for path in ignored:
                    outcome.withheld_reasons.setdefault(path, "repair:PASSED_OVER")
                kept = [s for s in kept if s["claim_path"] not in set(ignored)]
                outcome.findings.append(
                    {
                        "kind": "unrepaired_claims_withheld",
                        "outcome": "PROCEED",
                        "detail": f"the repair passed over {len(ignored)} rejected claim(s), which were withheld: {ignored[:4]}",
                        "paths": list(ignored),
                        "subjects": subjects_for(list(ignored), plan=authored.get("plan") or {}),
                    }
                )

            if repaired and outcome.disposition != "PROCEED":
                # A partial repair already fixes this run at HOLD. Rechecking
                # the rest cannot rescue it, so retain the audit trail while
                # withholding every changed but independently unverified leaf.
                outcome.withheld_paths.extend(repaired)
            if repaired and outcome.disposition == "PROCEED":
                repaired_paths = list(dict.fromkeys(repaired))
                # Rechecking returns verdicts, never replacement values. Once
                # this one repair abstains on mandatory content, no recheck can
                # restore it. Apply the EXISTING final-body rules on a copy
                # before buying work whose result cannot change that failure.
                # Script-only omissions have a separate doctor-writes exemption
                # at the final boundary; leave them to that boundary unchanged.
                # Only plan content can make the body incomplete. A refused
                # author statement (statements.N) is withheld and disclosed,
                # but it is not a plan leaf: passing it to prune_plan raised
                # "not a server-enumerated clinical leaf" and crashed a run
                # that should have delivered with the statement withheld. The
                # filter is prune_plan's own contract (include_empty=True).
                irreversible = (
                    (set(dropped) | set(ignored)) - script_injected
                ) & set(consequential_plan_leaves(authored.get("plan") or {}, include_empty=True))
                irreversible -= set(
                    draftable_exercise_refusals(
                        authored.get("plan") or {},
                        {row.exercise_id: row for row in candidates},
                        verdicts,
                        irreversible,
                    )
                )
                impossible = (
                    validate_plan_body(
                        prune_plan(authored.get("plan") or {}, irreversible),
                        doctor_completable=True,
                    )
                    if irreversible
                    else []
                )
                if impossible:
                    outcome.withheld_paths.extend(repaired_paths)
                    outcome.repaired_paths = []
                    outcome.gates.append(
                        {
                            "gate": "recheck",
                            "decision": "skipped",
                            "reason": "irreversibly withheld content already fails final body validation",
                            "irreversibly_withheld_paths": sorted(irreversible),
                            "body_problems": impossible,
                        }
                    )
                    return self._stop(
                        outcome,
                        fp.decide(
                            fp.FailureKind.CLAIM_UNVERIFIED,
                            "the plan is incomplete once refused content is removed: "
                            + "; ".join(impossible[:4]),
                        ),
                        started,
                    )
                # Only one semantic recheck, inside layer three. A patch is
                # not its own evidence: the independent verifier sees the
                # exact changed values and the complete surrounding plan.
                refreshed = with_plan_leaf_claims(kept, authored.get("plan") or {})
                scope = set(
                    recheck_scope(repaired_paths, [str(s["claim_path"]) for s in refreshed])
                )
                recheck_claims = [s for s in refreshed if str(s["claim_path"]) in scope]
                # Changed paths first. A bounded envelope that cannot fit the
                # neighbourhood must withhold unanswered claims, not bless them.
                recheck_claims.sort(key=lambda s: str(s["claim_path"]) not in set(repaired_paths))
                await report(LayerOperation.BOUNDED_RECHECK.value)
                original_trim = dict(getattr(self, "_context_trim", {}))
                recheck_failure: str | None = None
                try:
                    checked, check_calls = await self._verify(
                        statements=recheck_claims,
                        assessment=assessment,
                        pack=pack,
                        target_language=target_language,
                        signal=signal,
                        plan=authored.get("plan") or {},
                        candidates=candidates,
                        bounded_recheck=True,
                        original_sources=original_sources,
                    )
                except LayerCallFailed as exc:
                    if not optional_call_may_be_abandoned(exc):
                        raise
                    # A RECHECK THAT DID NOT FINISH VERIFIED NOTHING. Every
                    # repaired value is withheld as unverified (below, with
                    # no verdict), the first verdicts of unchanged neighbours
                    # stand, and the plan is delivered - never presented as
                    # verified, never a failed job (staging b3f751d6).
                    _account_abandoned_call(outcome, exc)
                    recheck_failure = exc.decision.kind.value
                    checked, check_calls = [], []
                self._context_trim = original_trim
                outcome.calls.extend(check_calls)
                outcome.segment_seconds["llm:recheck_repaired_artifact_paths"] = getattr(
                    self, "_verify_gather_seconds", 0.0
                )
                by_path: dict[str, list[dict[str, Any]]] = {}
                for row in checked:
                    by_path.setdefault(str(row.get("claim_path") or ""), []).append(row)
                accepted = {
                    path
                    for path in scope
                    if len(by_path.get(path, [])) == 1
                    and by_path[path][0].get("verdict") == "SUPPORTED"
                }
                # WHAT THE RECHECK MAY WITHHOLD. Only what the repair CHANGED
                # needs a fresh verdict: a repaired path the recheck does not
                # support is withheld. An unchanged neighbour is read only to
                # catch a contradiction the repair introduced; a different
                # opinion about content the first verifier already supported,
                # or no answer at all, keeps the first verdict (the contract in
                # recheck_scope). This withheld whole phases of verified
                # exercises on staging and failed the jobs as claim_unverified.
                # When the repair does contradict a verified neighbour, the new
                # and unverified side of the conflict - the repaired value -
                # is what is withheld.
                repaired_in_scope = scope & set(repaired_paths)
                contradicted_neighbours = {
                    path
                    for path in scope - repaired_in_scope
                    if any(row.get("verdict") == "CONTRADICTED" for row in by_path.get(path, []))
                }
                conflicting_repairs = {
                    repaired
                    for repaired in repaired_in_scope
                    for neighbour in contradicted_neighbours
                    if neighbour == claim_neighbourhood(repaired)
                    or neighbour.startswith(claim_neighbourhood(repaired) + ".")
                }
                rejected_after = (repaired_in_scope - accepted) | conflicting_repairs
                unchanged_kept = sorted(scope - repaired_in_scope)
                accepted = accepted - conflicting_repairs
                # Never keep a repaired path's old exemption after a refusal
                # or omission. The existing pruning boundary consumes this set.
                outcome.repaired_paths = [p for p in outcome.repaired_paths if p in accepted]
                outcome.withheld_paths.extend(sorted(rejected_after))
                refused_content_paths.update(
                    rejected_after & set(consequential_plan_leaves(authored.get("plan") or {}))
                )
                for path in rejected_after:
                    outcome.withheld_reasons[path] = (
                        "recheck:CONTRADICTS_VERIFIED_NEIGHBOUR"
                        if path in conflicting_repairs
                        else (
                            "recheck:UNSUPPORTED"
                            if by_path.get(path)
                            else (
                                "recheck:NOT_COMPLETED" if recheck_failure else "recheck:NO_VERDICT"
                            )
                        )
                    )
                # The recheck's verdict replaces the first one only where the
                # content changed; an unchanged neighbour keeps its first verdict.
                verdicts = [
                    r for r in verdicts if str(r.get("claim_path") or "") not in repaired_in_scope
                ]
                verdicts.extend(
                    r for r in checked if str(r.get("claim_path") or "") in repaired_in_scope
                )
                kept = [s for s in refreshed if str(s["claim_path"]) not in rejected_after]
                outcome.gates.append(
                    {
                        "gate": "recheck",
                        "decision": "independently_verified"
                        if not rejected_after
                        else "unsupported_withheld",
                        "requested_scope": len(scope),
                        "rechecked": len(scope & set(by_path)),
                        "omitted": sorted(scope - set(by_path)),
                        "repaired_verified": [p for p in repaired_paths if p in accepted],
                        "withheld_after_repair": sorted(rejected_after),
                        "unchanged_first_verdict_kept": unchanged_kept,
                        "contradicted_neighbours": sorted(contradicted_neighbours),
                        **({"not_completed": recheck_failure} if recheck_failure else {}),
                    }
                )
                if rejected_after:
                    outcome.findings.append(
                        {
                            "kind": "unverified_claims_withheld",
                            "outcome": "PROCEED",
                            "detail": "The independent check did not support these corrected or affected details; they were withheld.",
                            "paths": sorted(rejected_after),
                            "subjects": subjects_for(sorted(rejected_after), plan=authored.get("plan") or {}),
                        }
                    )
        else:
            unsupported = [
                str(row.get("claim_path"))
                for row in verdicts
                if str(row.get("verdict")) != "SUPPORTED"
            ]
            if unsupported:
                # NAME THE STOP. This set the disposition and left `failure`
                # None, so the pipeline's gravest outcome — layer 3 looked at a
                # claim and CONTRADICTED it — reached the worker, the ledger and
                # the doctor's screen as a hold with no reason. Every other
                # stopping path in this method names its kind; this one did not,
                # and a None there is indistinguishable from a stop nobody
                # explained.
                # WITHHELD, NOT FATAL — the same rule as every other
                # verification outcome. This branch runs when the repair did not
                # (nothing repairable, or a selector matching no leaf), and it
                # held a complete plan for any unsupported claim: staging job
                # c10bdae3 lost a whole English plan here. What decides the run
                # is the deterministic validation below, which reports honestly
                # if a required section really did empty.
                outcome.withheld_paths.extend(unsupported)
                for path in unsupported:
                    outcome.withheld_reasons.setdefault(path, "verification:UNSUPPORTED")
                outcome.findings.append(
                    {
                        "kind": "unverified_claims_withheld",
                        "outcome": "PROCEED",
                        "detail": (
                            f"{len(unsupported)} claim(s) were not supported by verification and were "
                            f"withheld from the plan: " + ", ".join(sorted(unsupported)[:5])
                        ),
                        "paths": list(unsupported),
                        "subjects": subjects_for(list(unsupported), plan=authored.get("plan") or {}),
                    }
                )
                kept = [s for s in kept if s["claim_path"] not in set(unsupported)]

        # B2 — WHAT LAYER 3 JUDGED AND WHAT THE PATIENT READS MUST BE THE SAME
        # THING. An exercise no verdict covers has not been verified, whatever
        # the statement list says.
        for row in verdicts:
            verdict = str(row.get("verdict") or "")
            if verdict and verdict != "SUPPORTED":
                codes = ",".join(str(c) for c in (row.get("reason_codes") or [])[:4])
                outcome.withheld_reasons.setdefault(
                    str(row.get("claim_path") or ""),
                    f"verdict:{verdict}" + (f"[{codes}]" if codes else ""),
                )
        outcome.verification_issues = verification_review_items(
            authored.get("plan") or {}, verdicts
        )
        outcome.withheld_paths = list(dict.fromkeys(outcome.withheld_paths))
        uncovered = unverified_plan_content(
            authored.get("plan") or {}, verdicts, require_supported=False
        )
        if uncovered:
            # A LEAF NO VERDICT COVERS IS WITHHELD (C4): pruned below with the
            # refused ones and disclosed, and the doctor decides on the rest.
            # An unanswered claim above may already name the same leaf.
            already = set(outcome.withheld_paths)
            outcome.withheld_paths.extend(p for p in uncovered if p not in already)
            for path in uncovered:
                outcome.withheld_reasons.setdefault(path, "verification:NO_VERDICT")
            outcome.findings.append(
                {
                    "kind": fp.FailureKind.VERIFIER_OMITTED_CLAIM.value,
                    "outcome": "PROCEED",
                    "detail": f"{len(uncovered)} plan leaf/leaves no verdict covers were withheld: {uncovered[:4]}",
                    "paths": list(uncovered),
                    "subjects": subjects_for(list(uncovered), plan=authored.get("plan") or {}),
                }
            )

        # THE DELIVERED PLAN IS THE VERIFIED PLAN. Every leaf verification
        # refused, no verdict covered, or a repair withheld, leaves the body
        # here; a body that then lacks a required section is a technical
        # failure, not a plan (Codex finding 7; C4).
        kernel_started = time.monotonic()
        # A REPAIRED VALUE STILL IN THE WRONG SCRIPT IS WITHHELD, NOT DELIVERED.
        still_wrong = set(
            wrong_script_leaves(
                authored.get("plan") or {}, target_language, registry_ids=offered_ids
            )
        )
        # What verification took out: a refusal the repair did not fix, or a
        # leaf no verdict covers (C4).
        verified_out = (refused_content_paths | set(uncovered)) - set(outcome.repaired_paths)
        # Withheld for its script ALONE: no verifier refusal of the leaf still
        # stands. A leaf verification refused keeps that reason on the record.
        standing = verified_out - script_injected
        script_withheld = still_wrong - standing
        for path in script_withheld:
            outcome.withheld_reasons[path] = "language:WRONG_OUTPUT_SCRIPT"
        outcome.withheld_paths.extend(sorted(still_wrong - set(outcome.withheld_paths)))
        content_withheld = verified_out | still_wrong
        from .claim_provenance_projection import removed_plan_units

        # Resolve prescription dependencies before constructing any disclosure
        # or actionable proposal. A missing identity also removes its schedule.
        # Keep closure-only rows separate: a genuinely reviewable identity may
        # still be retained below without restoring an independently refused row.
        closed_content = removed_plan_units(authored.get("plan") or {}, content_withheld)
        closure_only_rows = closed_content - content_withheld
        content_withheld = closed_content
        # ONE VALUE IN THE WRONG SCRIPT NEVER HOLDS THE PLAN (A-CLIN-4, owner
        # ruling 2026-09-12). A required prose value withheld for its script is
        # delivered empty for the doctor to write, as a verifier-emptied safety
        # section is. Narrow on purpose: only these leaves, never an exercise
        # (a phase left without one is P1-T10's invariant). Every other empty
        # required field still means what remains is not a plan, a technical
        # failure under C4 (the `problems` stop below), never a hold.
        doctor_writes = {
            path
            for path in script_withheld
            if not re.fullmatch(r"phases\.\d+\.exercises\.\d+", path)
        }
        # Script actions and absence notices are finalized after draft/proposal
        # decisions, so neither can point into a prescription removed by closure.
        # A REGISTRY EXERCISE THE VERIFIER COULD NOT SUPPORT IS DELIVERED AS A
        # DRAFT: its identity and dose are the registry's, its advisory prose
        # is withheld, and the doctor confirms it before approval. A refuted
        # exercise stays withheld (see draftable_exercise_refusals).
        drafts = draftable_exercise_refusals(
            authored.get("plan") or {},
            {row.exercise_id: row for row in candidates},
            verdicts,
            content_withheld,
            outcome.withheld_reasons,
        )
        registry_rows = {row.exercise_id: row for row in candidates}
        for path, info in drafts.items():
            _, phase_index, _, exercise_index = path.split(".")
            exercises = authored["plan"]["phases"][int(phase_index)]["exercises"]
            # The registry's stored instruction stays on the draft: it is the
            # server's text, not the author's, and blanking it made the final
            # bind restore it and report the restoration as a change.
            row = registry_rows.get(str(info.get("registry_id") or ""))
            stored = (
                stored_instruction(getattr(row, "instructions", None), target_language)
                if row is not None
                else None
            )
            exercises[int(exercise_index)] = draft_exercise(
                exercises[int(exercise_index)], registry_instruction=stored
            )
            if stored:
                info["withheld_fields"] = [
                    key for key in info.get("withheld_fields") or [] if key != "instructions"
                ]
            reason = outcome.withheld_reasons.pop(path, "")
            if reason.startswith("verdict:"):
                reason = "verify:" + reason[len("verdict:") :].split("[", 1)[0]
            elif reason in ("", "verification:UNSUPPORTED"):
                reason = "verify:" + str(info["verdict"])
            outcome.exercise_drafts[path] = {**info, "reason": reason}
        if drafts:
            content_withheld = content_withheld - set(drafts)
            doctor_writes = doctor_writes - set(drafts)
            outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in drafts]
            outcome.availability_notices = [
                row
                for row in outcome.availability_notices
                if not (row.get("kind") == "content_withheld" and row.get("path") in drafts)
            ]
            outcome.findings.append(
                {
                    "kind": "exercise_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(drafts)} registry exercise(s) were not independently supported as "
                        "written; their dose and identity are the registry's, the author's "
                        "advisory text was withheld, and the doctor must confirm each before approval: "
                        + ", ".join(f"{p} ({outcome.exercise_drafts[p]['reason']})" for p in sorted(drafts))
                    ),
                    "paths": sorted(drafts),
                    "subjects": subjects_for(sorted(drafts), plan=authored.get("plan") or {}),
                }
            )
        # THE TIMELINE IS NEVER PRUNED; IT IS CONFIRMED. A refused, unrepaired
        # or unanswered `plan_metadata.total_duration_weeks` (or a phase span
        # withheld for its script) used to be blanked, which left phase 1
        # with no length the schedule could read and failed the job
        # (thirteen staging jobs, "states no length", by 2026-09-29). The
        # authored value is delivered with the derived day counts, the record
        # says the verifier did not accept it, and approval refuses until the
        # doctor confirms or edits the length (approval_use_case).
        authored["plan"], outcome.timeline = derive_timeline(authored.get("plan"))
        timeline_withheld = {
            path for path in content_withheld if path in set(outcome.timeline.get("paths") or [])
        }
        timeline_reasons: dict[str, str] = {}
        for path in sorted(timeline_withheld):
            reason = outcome.withheld_reasons.pop(path, "verification:REFUSED")
            # `verdict:KIND[codes]` is the record's spelling; the doctor-facing
            # state names the kind only. A refusal recorded generically
            # ("verification:UNSUPPORTED") is named by the verifier's own
            # last verdict on the claim.
            if reason.startswith("verdict:"):
                reason = "verify:" + reason[len("verdict:") :].split("[", 1)[0]
            elif reason == "verification:UNSUPPORTED":
                refused = [
                    str(row.get("verdict") or "")
                    for row in verdicts
                    if str(row.get("claim_path") or "") == path
                    and str(row.get("verdict") or "") not in {"", "SUPPORTED"}
                ]
                if refused:
                    reason = "verify:" + refused[-1]
            timeline_reasons[path] = reason
        # An author that proposed the length WITHOUT a source (support_state
        # UNSUPPORTED, as the prompt asks) has said the doctor must confirm
        # it, whatever the verifier made of the number (job f877d26c recorded
        # it as admission:AUTHOR_WITHHELD and the timeline as VERIFIED).
        if outcome.withheld_reasons.get(TIMELINE_CLAIM_PATH) == "admission:AUTHOR_WITHHELD":
            outcome.withheld_reasons.pop(TIMELINE_CLAIM_PATH, None)
            timeline_reasons.setdefault(TIMELINE_CLAIM_PATH, "author:UNSUPPORTED")
            timeline_withheld.add(TIMELINE_CLAIM_PATH)
        content_withheld = content_withheld - timeline_withheld
        doctor_writes = doctor_writes - timeline_withheld
        outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in timeline_withheld]
        outcome.availability_notices = [
            row
            for row in outcome.availability_notices
            if not (row.get("kind") == "content_withheld" and row.get("path") in timeline_withheld)
        ]
        outcome.timeline["reasons"] = timeline_reasons
        for problem in outcome.timeline.get("problems") or []:
            outcome.timeline["reasons"].setdefault(TIMELINE_CLAIM_PATH, f"structure:{problem}")
        outcome.timeline["state"] = "AWAITING_DOCTOR" if outcome.timeline["reasons"] else "VERIFIED"
        if outcome.timeline["state"] == "AWAITING_DOCTOR":
            outcome.findings.append(
                {
                    "kind": "timeline_awaiting_doctor",
                    "outcome": "PROCEED",
                    "claim_path": TIMELINE_CLAIM_PATH,
                    "detail": (
                        "the programme length was not independently verified ("
                        + "; ".join(f"{p}: {r}" for p, r in outcome.timeline["reasons"].items())
                        + "); the authored length is delivered and must be confirmed by the "
                        "doctor before approval"
                    ),
                    "paths": list(outcome.timeline.get("paths") or []),
                    "subjects": subjects_for(
                        [TIMELINE_CLAIM_PATH], plan=authored.get("plan") or {}
                    ),
                }
            )
        for path in sorted(content_withheld):
            if not is_safety_leaf(path):
                continue
            proposed = plan_leaf(authored_safety, path)
            if proposed in (None, "", [], {}):
                continue
            outcome.safety_awaiting_doctor[path] = {
                "authored": proposed,
                "reason": outcome.withheld_reasons.get(path) or "withheld",
                "verified": False,
            }
        # Evidence and population-fit refusals remain explicit Doctor proposals
        # under the clinician-draft policy. The real RU/UZ canonical cases lost
        # their only exercise because NOT_APPLICABLE was treated as an integrity
        # error even when the verifier requested applicability review. Preserve
        # the actual refusal, never relabel it as support. Contradictions,
        # identity faults and wrong-script content retain refusal behavior.
        doctor_proposals = {}
        if self._execution.doctor_proposals:
            reviewable_verdicts = {"INSUFFICIENT_INFORMATION", "UNSUPPORTED", "NOT_APPLICABLE"}
            # Multiple statements/verdicts may refer to one leaf. A first soft
            # refusal must never hide a second hard refusal via setdefault.
            hard_admission_paths = {path for path, reason in withheld if reason != "AUTHOR_WITHHELD"}
            hard_integrity_codes = set(ARTIFACT_VERDICTS) - reviewable_verdicts - {"SUPPORTED"}
            # This code is produced by _verify when a cited source is outside
            # the actual pack. It is a technical identity failure even when a
            # model pairs it with a reviewable verdict.
            hard_integrity_codes.add("SOURCE_ID_NOT_RETRIEVED")
            hard_verdict_paths = {
                str(row.get("claim_path") or "") for row in verdicts
                if row.get("verdict") not in reviewable_verdicts | {"SUPPORTED"}
                # An inconsistent model status cannot erase a hard failure
                # named by the same contract in its supporting reason codes.
                or hard_integrity_codes.intersection(
                    str(code).strip().upper() for code in (row.get("reason_codes") or [])
                )
            }
            hard_paths = (hard_admission_paths | hard_verdict_paths | set(still_wrong)) - {""}

            def has_hard_refusal(path: str) -> bool:
                # A subtree proposal cannot restore a refused descendant, and
                # a child cannot be delivered beneath a refused ancestor.
                # Dotted boundaries distinguish exercise 1 from exercise 10.
                return any(
                    path == hard or path.startswith(hard + ".") or hard.startswith(path + ".")
                    for hard in hard_paths
                )

            for row in verdicts:
                path = str(row.get("claim_path") or "")
                codes = set(row.get("reason_codes") or [])
                reason = outcome.withheld_reasons.get(path, "")
                if (path in content_withheld and not has_hard_refusal(path)
                    and row.get("verdict") in reviewable_verdicts
                    and (not reason.startswith("admission:") or reason == "admission:AUTHOR_WITHHELD")
                    and "CONTRADICTS" not in reason
                    and plan_leaf(authored.get("plan") or {}, path) not in (None, "", [], {})):
                    previous = doctor_proposals.get(path, {})
                    all_verdicts = set(previous.get("verdicts") or []) | {str(row.get("verdict"))}
                    doctor_proposals[path] = {
                        "verified": False, "verdict": row.get("verdict"),
                        "verdicts": sorted(all_verdicts),
                        "reason_codes": sorted(set(previous.get("reason_codes") or []) | codes),
                        "admission_reason": reason if reason.startswith("admission:") else None,
                    }
            # A soft verdict on a row or a sibling cannot restore a prescription
            # whose identity is still absent. A soft identity can be retained
            # only when it has its own genuine proposal and no hard refusal.
            unavailable_identity_rows = {
                path.rsplit(".", 1)[0] for path in content_withheld
                if re.fullmatch(r"medication_schedule\.\d+\.medication", path)
                and path not in doctor_proposals
            }
            doctor_proposals = {
                path: proposal for path, proposal in doctor_proposals.items()
                if not any(path == row or path.startswith(row + ".")
                           for row in unavailable_identity_rows)
            }
            restored_closure_rows = {
                row for row in closure_only_rows
                if row + ".medication" in doctor_proposals
            }
            content_withheld -= restored_closure_rows
            if doctor_proposals:
                paths = set(doctor_proposals)
                content_withheld -= paths
                doctor_writes -= paths
                outcome.withheld_paths = [p for p in outcome.withheld_paths if p not in paths]
                for path in paths:
                    outcome.withheld_reasons.pop(path, None)
                    outcome.safety_awaiting_doctor.pop(path, None)
                outcome.availability_notices = [r for r in outcome.availability_notices
                    if not (r.get("kind") == "content_withheld" and r.get("path") in paths)]
                outcome.findings.insert(0, {
                    "kind": "clinical_proposal_awaiting_doctor", "outcome": "PROCEED",
                    "detail": "These clinical proposals were not accepted by verification and require explicit Doctor review before Patient delivery.",
                    "review_requirements": [],
                    "paths": sorted(paths),
                    "subjects": subjects_for(sorted(paths), plan=authored.get("plan") or {}),
                })
        # Proposal decisions may release an identity; every remaining deletion
        # must be a fixed point of the same closure pruning/provenance use.
        content_withheld = removed_plan_units(authored.get("plan") or {}, content_withheld)
        removed_medication_rows = {
            path for path in content_withheld
            if re.fullmatch(r"medication_schedule\.\d+", path)
        }
        dependent_rows = {
            path.rsplit(".", 1)[0] for path in content_withheld
            if re.fullmatch(r"medication_schedule\.\d+\.medication", path)
        }
        if dependent_rows:
            outcome.withheld_paths.extend(sorted(dependent_rows - set(outcome.withheld_paths)))
            for path in dependent_rows:
                outcome.withheld_reasons[path] = "closure:IDENTITY_WITHHELD"
            outcome.findings.insert(0, {
                "kind": "medication_identity_withheld", "outcome": "PROCEED",
                "dependency_closure": True,
                "detail": "The entire medication record, including its dose and schedule, was removed because its identity was withheld.",
                "paths": sorted(dependent_rows),
                "subjects": subjects_for(sorted(dependent_rows), plan=authored.get("plan") or {}),
            })
        doctor_writes = {
            path for path in doctor_writes
            if not any(path == row or path.startswith(row + ".") for row in removed_medication_rows)
        }
        remaining_script = {
            path for path in script_withheld
            if not any(path == row or path.startswith(row + ".") for row in removed_medication_rows)
        }
        if remaining_script:
            exercises_withheld = sorted(remaining_script - doctor_writes)
            said = []
            if doctor_writes:
                said.append(f"withheld for the doctor to write: {sorted(doctor_writes)[:6]}")
            if exercises_withheld:
                said.append(f"exercise(s) removed from the plan: {exercises_withheld[:6]}")
            outcome.findings.append({
                "kind": "wrong_output_script_withheld", "outcome": "PROCEED",
                "reason_code": "WRONG_OUTPUT_SCRIPT",
                "detail": (f"{len(remaining_script)} value(s) were still not in the plan language's "
                           "script after the one bounded repair; " + "; ".join(said)),
                "paths": sorted(remaining_script),
                "subjects": subjects_for(sorted(remaining_script), plan=authored.get("plan") or {}),
                "doctor_writes": sorted(doctor_writes),
                "exercises_withheld": exercises_withheld,
            })
        outcome.availability_notices.extend(
            {"kind": "content_withheld", "path": path} for path in sorted(content_withheld)
        )
        # All retained drafts (including timeline/exercise drafts under older
        # policies) need findings consistent with the final content decision.
        # Their dedicated Doctor-review findings remain; a historical pruning
        # decision must not falsely say their delivered content is absent.
        reconciled_findings = []
        actually_withheld = set(outcome.withheld_paths)
        for finding in outcome.findings:
            if finding.get("kind") == "unverified_claims_withheld":
                remaining = [p for p in finding.get("paths", []) if p in actually_withheld]
                if not remaining:
                    continue
                finding = {
                    **finding,
                    "paths": remaining,
                    "subjects": {p: value for p, value in finding.get("subjects", {}).items()
                        if p in remaining},
                    "detail": "These claims were not supported by verification and were withheld from the plan.",
                }
            reconciled_findings.append(finding)
        outcome.findings = reconciled_findings
        pruned = prune_plan(
            authored.get("plan") or {},
            content_withheld,
        )
        outcome.gates.append(
            {
                "gate": "content_authority",
                "decision": "applied",
                "withheld_content_paths": sorted(content_withheld),
                "withheld_statement_paths": sorted(set(outcome.withheld_paths) - content_withheld),
            }
        )
        # Sections the verifier emptied are the doctor's to write; everything
        # else about the body is still a hard contract.
        emptied_for_doctor = sorted(
            section for section in DOCTOR_COMPLETABLE_SECTIONS if not (pruned.get(section) or "")
        )
        problems = validate_plan_body(
            prune_plan(authored.get("plan") or {}, content_withheld - doctor_writes)
            if doctor_writes
            else pruned,
            doctor_completable=True,
        )
        if emptied_for_doctor and not problems:
            outcome.findings.append(
                {
                    "kind": "safety_section_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        "verification did not support the authored content of "
                        + ", ".join(emptied_for_doctor)
                        + "; the section is delivered empty and must be written before approval"
                    ),
                    "paths": emptied_for_doctor,
                    "subjects": subjects_for(emptied_for_doctor, plan=authored.get("plan") or {}),
                }
            )
        if problems:
            # WHAT REMAINS IS NOT A PLAN, and that is a technical outcome (C4): the
            # doctor gets no clinical question from it, and a fresh authoring is
            # what could fix it.
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.CLAIM_UNVERIFIED,
                    "the plan is incomplete once refused content is removed: "
                    + "; ".join(problems[:4]),
                ),
                started,
            )

        # Recheck the exact deliverable after pruning/repair. The author wire
        # contract is checked before verification, but later transformations
        # must not turn a typed dose into prose or otherwise emit invalid JSON.
        # Keep an established clinical HOLD as the first cause; a malformed
        # otherwise-deliverable body is a technical contract failure, with no
        # further provider dispatch and no signed artifact.
        # THE DELIVERABLE IS GRADED BY THE DOMAIN, NOT BY THE AUTHOR'S WIRE
        # CONTRACT. The wire schema is what the AUTHOR must satisfy, and it
        # rightly demands at least one safety alert; the pruned body is the
        # server's deliverable, from which verification may legitimately have
        # removed content. Grading the deliverable with the author's schema
        # turned a doctor-completable gap into "final plan body violates its
        # structured output contract" and lost the whole plan. The entity below
        # is the contract everything downstream actually reads.
        try:
            GeneratedPlan.model_validate(pruned)
            deliverable_problems: list[str] = []
        except PydanticValidationError as exc:
            deliverable_problems = [
                ".".join(str(part) for part in (error.get("loc") or ()))
                + ": "
                + str(error.get("msg", ""))[:80]
                for error in exc.errors()[:6]
            ]
        if outcome.disposition == "PROCEED" and deliverable_problems:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "the delivered plan body does not satisfy the domain contract: "
                    + "; ".join(deliverable_problems),
                ),
                started,
            )

        # A WORD IS WRITTEN IN ONE SCRIPT. Three of forty plans on the deployed
        # system carried a token containing both — "билaкни" with one Latin 'a'
        # among six Cyrillic letters (job 921a7356), "амaliy" broken in half
        # (job 57d5ffa5). The bytes are not the letters they look like, so a
        # doctor reads nonsense and no search or exact match will ever find
        # them.
        #
        # Only the unambiguous case is folded: every Latin character in the
        # token is a homoglyph of a Cyrillic letter and the token is already
        # Cyrillic, so the result is the word the author wrote and the claim the
        # verifier adjudicated is unchanged — identical glyphs, corrected
        # codepoints, the same correction in kind as the NFKC quote folding
        # above. A word needing transliteration is left alone and reported.
        pruned, homoglyph_repairs = repair_plan_homoglyphs(pruned)
        # A SECTION THAT ENDED UP EMPTY IS EXPLAINED OR IT IS DISCLOSED AS
        # UNEXPLAINED. Job 28bcc48c delivered two empty clinical sections with
        # nothing anywhere saying why, beside an empty `reassessment` that
        # verification had withheld for a recorded reason. On the screen all
        # three read the same: blank.
        silent = undisclosed_empty_sections(pruned, outcome.withheld_paths)
        if silent:
            outcome.availability_notices.extend(
                {"kind": "section_not_stated", "path": name} for name in silent
            )
            outcome.findings.append(
                {
                    "kind": "undisclosed_empty_sections",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(silent)} clinical section(s) are empty with no withhold or "
                        f"omission explaining them: {silent[:6]}"
                    ),
                    "paths": list(silent),
                    "subjects": subjects_for(list(silent), plan=pruned),
                }
            )
        if homoglyph_repairs:
            outcome.findings.append(
                {
                    "kind": "mixed_script_words_repaired",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(homoglyph_repairs)} word(s) mixed Cyrillic and Latin letters and were "
                        f"folded to one script: {homoglyph_repairs[:6]}"
                    ),
                }
            )

        # The server binds media, from the registry, after the clinical content
        # is settled. Selection has already happened and cannot be influenced.
        await report("bind_demonstrations")
        plan_body, media_bindings, rebound_names = bind_media(
            pruned,
            {row.exercise_id: row for row in candidates},
            target_language,
        )
        outcome.media_bindings = media_bindings
        # State what the server rewrote rather than silently changing
        # clinical-facing text.
        if rebound_names:
            return self._stop(
                outcome,
                fp.decide(
                    fp.FailureKind.REGISTRY_BINDING_MISSING,
                    "Canonical clinical text changed after independent verification.",
                ),
                started,
            )

        # Check final exercise identity and media after server binding. Canonical
        # and independently verified external exercises share the same review
        # boundary; an external exercise never creates a canonical registry row.
        binding_problems = registry_binding_problems(plan_body)
        if binding_problems and outcome.disposition == "PROCEED":
            return self._stop(
                outcome,
                fp.decide(fp.FailureKind.REGISTRY_BINDING_MISSING, "; ".join(binding_problems[:4])),
                started,
            )

        # B1 — A HELD RUN MUST NOT PRODUCE A DELIVERABLE.
        #
        # Every branch above that holds — a contradicted claim, an unsupported
        # one, a repair that answered nothing — set the disposition and then
        # fell through to build a full signed artifact anyway. `may_deliver`
        # was never shown the disposition, so a plan whose every claim the
        # adjudicator CONTRADICTED could be approved and delivered. The
        # module's own rule that a held artifact is never deliverable was
        # written down and not implemented.
        #
        # Two changes, because one of them is not enough on its own: a run that
        # did not proceed returns its findings and NO artifact, and the artifact
        # that does exist states its own disposition so nothing downstream has
        # to be told separately.
        if outcome.disposition != "PROCEED":
            outcome.wall_seconds = round(time.monotonic() - started, 3)
            return outcome

        # WHICH MODEL SERVED WHICH LAYER, from the calls themselves. Nothing
        # stated this before: `routing` was {} on every job and the audit of
        # 2026-09-06 had to derive the assess model from its cost arithmetic.
        routing = routing_summary(outcome)
        outcome.routing_meta = routing
        # Read where layer 3 has actually run. Assigned earlier in `run` - which
        # is where it was - both of these were empty on every job: the routing
        # had no calls to summarise yet and the trim had not been computed.
        outcome.context_trim = dict(getattr(self, "_context_trim", {}) or {})

        # Required source disclosures are not optional/prunable clinical leaves.
        # A translation the verifier did not support is delivered as the
        # server's own source sentence, named for the doctor to confirm
        # (job a4925737 was verified 57/58 and died over one absence
        # sentence). Only a broken contract - a source missing, duplicated or
        # altered among the claims - still stops the run.
        try:
            outcome.disclosure_provenance, unverified_disclosures = disclosures_for_delivery(
                assessment, kept, verdicts, outcome.withheld_paths
            )
            outcome.safety_review = localized_safety_review(
                outcome.safety_review, outcome.disclosure_provenance, target_language
            )
        except ValueError as exc:
            return self._stop(
                outcome, fp.decide(fp.FailureKind.CLAIM_UNVERIFIED, str(exc)), started
            )
        if unverified_disclosures:
            outcome.findings.append(
                {
                    "kind": "disclosure_awaiting_doctor",
                    "outcome": "PROCEED",
                    "detail": (
                        f"{len(unverified_disclosures)} required disclosure(s) were not "
                        "independently verified in the plan's language; the server's own "
                        "statement of the missing fact is delivered instead and must be "
                        "confirmed by the doctor before approval"
                    ),
                    "paths": list(unverified_disclosures),
                    "subjects": subjects_for(
                        list(unverified_disclosures), plan=authored.get("plan") or {}
                    ),
                }
            )
        outcome.disclosed_absences = [
            row["text"]
            for row in outcome.disclosure_provenance
            if row["source_kind"] == "assessment_missing_fact"
        ]

        from .claim_provenance_projection import _delivered_paths, project_claim_provenance

        # Verification addresses the authored artifact. Pruning compacts lists,
        # so actionable proposal addresses must be projected onto the delivered
        # body, while refusal/finding identities retain their original subject.
        delivered_paths = _delivered_paths(authored.get("plan") or {}, content_withheld)
        if self._execution.doctor_proposals:
            for path, constraints in author_constraints_by_path.items():
                # This loop adds a review requirement to content that already
                # survived independent verification. It never restores refused
                # content. An author's rejected citation still cannot erase a
                # requirement on that surviving body.
                if path not in delivered_paths:
                    continue
                if plan_leaf(plan_body, delivered_paths[path]) in (None, "", [], {}):
                    continue
                # The verifier schema has no structured resolution of the
                # author's missing parameters. Supporting a conditional task
                # does not resolve those outstanding Doctor decisions.
                proposal = dict(doctor_proposals.get(path) or {})
                checks = [row for row in verdicts if row.get("claim_path") == path]
                proposal.setdefault("verdict", str(checks[0].get("verdict")) if checks else "NO_VERDICT")
                proposal.setdefault("verdicts", sorted({str(row.get("verdict")) for row in checks}))
                proposal.setdefault("admission_reason", outcome.withheld_reasons.get(path))
                proposal["verified"] = False
                proposal["authored_constraints"] = constraints
                proposal["reason_codes"] = sorted(
                    set(proposal.get("reason_codes") or [])
                    | {str(code) for row in checks for code in (row.get("reason_codes") or [])}
                    | {"AUTHOR_CONSTRAINTS_UNRESOLVED"}
                )
                doctor_proposals[path] = proposal
                pending = list(dict.fromkeys(
                    str(text).strip()
                    for constraint in constraints
                    for text in [*(constraint.get("missing_support") or []),
                                 constraint.get("clarification_request")]
                    if str(text or "").strip()
                ))
                outcome.findings.insert(0, {
                    "kind": "clinical_proposal_awaiting_doctor", "outcome": "PROCEED",
                    "detail": "The author left these requirements unresolved: "
                              + "; ".join(pending or ["Clinical support requires Doctor confirmation."])
                              + " Doctor review is required before Patient delivery.",
                    "review_requirements": pending,
                    "paths": [path],
                    "subjects": subjects_for([path], plan=authored.get("plan") or {}),
                })
        delivered_proposals = {
            delivered_paths[path]: {**proposal, "original_path": path}
            for path, proposal in doctor_proposals.items()
            if path in delivered_paths
        }
        for finding in outcome.findings:
            if finding.get("kind") == "clinical_proposal_awaiting_doctor":
                finding["delivered_paths"] = {
                    path: delivered_paths[path]
                    for path in finding.get("paths", [])
                    if path in doctor_proposals and path in delivered_paths
                }

        plan_body["claim_provenance"] = project_claim_provenance(
            authored_plan=authored.get("plan") or {},
            delivered_plan=plan_body,
            content_withheld_paths=content_withheld,
            statements=kept,
            verdicts=verdicts,
            evidence_pack=[{"pmid": item.pmid} for item in pack],
            patient_fact_ids=patient_fact_ids,
            clinician_fact_ids=patient_fact_ids,
        )

        recommendation_coverage = None
        if self._execution.explicit_need_states:
            from .recommendation_coverage import build_coverage
            # Final retained statements supersede the original content after bounded correction.
            final_claims = {str(row.get("claim_path") or ""): row for row in coverage_claims}
            final_claims.update({str(row.get("claim_path") or ""): row for row in kept})
            recommendation_coverage = build_coverage(
                claims=list(final_claims.values()), verdicts=verdicts, candidates=candidates,
                evidence=pack, assessment=assessment, withheld_paths=content_withheld,
                language=target_language, media_bindings=media_bindings, delivered_paths=delivered_paths,
                intake_needs=outcome.evidence_need_routing,
                timeline_review=outcome.timeline,
            )
            invalid_coverage = [row for row in recommendation_coverage["recommendations"]
                                if row["state"] == "TECHNICAL_FAILURE" and not row["withheld"]]
            if invalid_coverage:
                return self._stop(outcome, fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS,
                    "Delivered recommendations have unresolved coverage identity or verification."), started)
            unresolved_knowledge = [row for row in recommendation_coverage["intake_requirements"]
                if row.get("required") and row["declared_state"] in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}
                and row["generation_blocked"]]
            if unresolved_knowledge:
                outcome.findings.append({"kind": "unresolved_intake_coverage", "outcome": "STOP",
                    "paths": [row["query_id"] for row in unresolved_knowledge],
                    "subjects": {row["query_id"]: {
                        "text": row["reason"][:SUBJECT_MAX_CHARS], "source": "evidence",
                    } for row in unresolved_knowledge}})
                return self._stop(outcome, fp.decide(fp.FailureKind.EVIDENCE_UNAVAILABLE,
                    "Required intake knowledge needs lack independently supported recommendations."), started)
        outcome.artifact = {
            **({"recommendation_coverage": recommendation_coverage} if recommendation_coverage is not None else {}),
            "contract_version": CONTRACT_VERSION,
            "disposition": outcome.disposition,
            "failure": outcome.failure,
            # B4 — WHOSE PLAN THIS IS.
            #
            # The artifact carried no patient, job or clinic identity, so two
            # runs for two different patients produced a byte-identical
            # signature and one patient's approval delivered another patient's
            # plan. Identity is signed with everything else.
            "subject": dict(subject or {}),
            "policy_version": self._policy.policy_version,
            "policy_hash": self._policy.policy_hash(),
            "target_language": target_language,
            "plan": plan_body,
            "statements": kept,
            "verdicts": verdicts,
            "doctor_review_proposals": delivered_proposals,
            "requires_verification_findings_review": self._execution.doctor_proposals,
            "evidence_pack": [
                {"evidence_id": item.pmid, "pmid": item.pmid, "title": item.title,
                 "retraction_status": item.retraction_status,
                 "publication_types": list(item.publication_types)} for item in pack
            ],
            "evidence_query_audit": list(outcome.evidence_query_audit),
            "evidence_need_routing": list(outcome.evidence_need_routing),
            "withheld": outcome.withheld_paths,
            "model_authored_exercises": outcome.model_authored_exercises,
            # NOT `phases`. The plan renderer reads `result.phases` as the
            # patient's REHABILITATION phases, so progress phases under that key
            # would draw three orchestration layers where the clinical plan
            # belongs and count zero exercises. The name says which kind it is.
            "progress_phases": outcome.phases(),
            "media_bindings": media_bindings,
            # What the record does not state, disclosed on the plan rather than
            # held on, and the decisions this run took at its gates.
            "disclosed_absences": list(outcome.disclosed_absences),
            "disclosure_provenance": list(outcome.disclosure_provenance),
            "availability_notices": list(outcome.availability_notices),
            "source_preparation_redactions": list(outcome.source_preparation_redactions),
            "gates": list(outcome.gates),
            # The programme timeline: the one claim, the derived structure and
            # its rules, and VERIFIED or AWAITING_DOCTOR. Signed with the rest;
            # the doctor's confirmation is recorded beside it, in
            # `__meta.timeline_confirmation`, by the edit use case.
            "timeline": dict(outcome.timeline),
            # Registry exercises delivered as drafts for the doctor to confirm;
            # the confirmation is recorded in `__meta.exercise_confirmations`.
            "exercise_drafts": dict(outcome.exercise_drafts),
            # Safety leaves the verification did not support: the author's own
            # wording, NOT in the body, marked unverified, for the doctor to
            # adopt, edit or discard. The body stays empty for them and
            # approval stays refused until the doctor writes the section.
            "safety_awaiting_doctor": dict(outcome.safety_awaiting_doctor),
            # The review state and why (safety_review.py). Signed with the plan,
            # so a warning is never silently removed; the doctor's activation
            # decision is recorded beside it in `__meta.acute_review`.
            "safety_review": dict(outcome.safety_review),
        }
        # NOTHING REACHES A PATIENT WITHOUT A DOCTOR SAYING SO.
        #
        # The artifact leaves this pipeline awaiting review, signed over its own
        # content. Approval binds to the signature, so a plan edited after
        # approval is a different artifact and cannot be delivered as the
        # approved one.
        outcome.segment_seconds["deterministic_kernel"] = round(
            time.monotonic() - kernel_started, 3
        )
        outcome.artifact["approval_state"] = "AWAITING_DOCTOR_REVIEW"
        outcome.artifact["artifact_signature"] = artifact_signature(outcome.artifact)
        outcome.wall_seconds = round(time.monotonic() - started, 3)
        # NOT IN THE ARTIFACT. The artifact is signed above, and an approval
        # binds to that signature; a duration written into it afterwards makes
        # every later recomputation disagree and refuses delivery of a sound
        # plan. Timing is observation about the run, not content of it, so it
        # travels beside the artifact in `safety`, never inside it.
        return outcome

    # ── stages ────────────────────────────────────────────────────────────

    def _assessment_prompt(self) -> str:
        if not self._execution.minimum_evidence:
            return ASSESS_PATIENT_CONTEXT_PROMPT
        before, marker, rest = ASSESS_PATIENT_CONTEXT_PROMPT.partition(
            "Always include a nonempty evidence_queries"
        )
        _, end, after = rest.partition("You never return a PMID")
        if not marker or not end:
            raise ValueError("Assessment retrieval contract markers are missing")
        return before + (
            "Plan only the minimum external evidence questions necessary for this case. "
            "Use the internal registry first; evidence_queries may be empty when no "
            "external question is necessary. Do not invent a question or patient fact "
            "to satisfy a quota. Mark a query REQUIRED only when it addresses a "
            "specific unresolved need; SUPPLEMENTARY queries are not dispatched under "
            "this policy. Missing patient facts, missing exercise assets and technical "
            "failures are not clinical knowledge gaps and cannot be repaired by literature. "
            "Do not infer that registry membership establishes clinical evidence sufficiency. "
            + ("For every evidence_queries entry, state need_state explicitly. Only "
               "CLINICAL_EVIDENCE_GAP with REQUIRED status authorizes a literature query. "
               "PATIENT_FACT_MISSING, INTERNAL_ASSET_GAP and CONFLICTING_SUPPORT are "
               "disclosed to the doctor, never repaired by inventing facts or assets. "
               "SUPPORTED is your intake declaration, not independent clinical approval. "
               "TECHNICAL_FAILURE cannot be remedied by a new evidence search. "
               "Write the reason in target_language; PubMed index fields alone use English. "
               if self._execution.explicit_need_states else "") +
            ("Write only condition/intervention/population/phase and search index fields "
             if self._execution.explicit_need_states else "Write query fields ") +
            "in Latin script, with concise English PubMed index terms.\n\n"
        ) + (
            "An empty search result is disclosed for Doctor review; only supported "
            "content may proceed in a clinician-facing draft.\n\n"
            if self._execution.allow_empty_external_pack else
            "Unanswered REQUIRED evidence needs remain blocking under this policy; "
            "never mark them optional merely to permit authorship.\n\n"
        ) + end + after

    async def _assess(
        self,
        case_text: str,
        source_ids: Sequence[str],
        target_language: str,
        signal: CaseSignal,
        accepted_facts: Sequence[Any] = (),
        *,
        source_redactions: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[dict[str, Any], StageCall]:
        # Keep full identity recall until a bounded contextual retriever passes
        # recorded-case and four-language coverage gates. Raw-case BM25 did not.
        vocabulary = await self._vocabulary()
        budget = budget_for(
            "assess_patient_context",
            signal,
            language=target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
        )
        # Verbatim quotations are now required in addition to normalization.
        # Reserve bounded space from the actual UTF-8 input, including Cyrillic,
        # rather than forcing a longer answer into the old summary-only cap.
        quote_allowance = min(8192, math.ceil(len(case_text.encode("utf-8")) / 3))
        budget = dataclasses_replace(
            budget, max_output_tokens=min(32768, budget.max_output_tokens + quote_allowance)
        )
        payload = {
            "case": case_text,
            "source_ids": list(source_ids),
            "target_language": target_language,
            "registry_vocabulary": {
                key: value for key, value in vocabulary.items() if key != "functional_targets"
            },
        }
        if accepted_facts:
            # THE SEMANTIC WORK SHRINKS WHERE THE RECORD ALREADY DID IT.
            #
            # A patient whose diagnosis, laterality and medications are already
            # structured does not need them extracted again from prose. What
            # does NOT shrink is the rest of layer 1: data quality, acute risk
            # and the evidence questions still run over the whole case, because
            # a well-structured record can state a red flag as plainly as a
            # narrative can — and skipping the acute stage for tidy records is
            # the exact hole this architecture already had to close once.
            payload["already_accepted_facts"] = list(accepted_facts)
        response = await self._call(
            LLMRequest(
                # THE INVARIANT BLOCKS COME FIRST AND ARE BYTE-IDENTICAL.
                #
                # A provider prefix cache can only reuse a prefix that does not
                # change, so the prompt and the policy go in their own leading
                # blocks and the case goes in the user message. The incumbent
                # measured 0% cache on its two largest stages for the opposite
                # arrangement.
                system=[
                    {"type": "text", "text": self._assessment_prompt()},
                    {"type": "text", "text": self._policy_block()},
                    {
                        "type": "text",
                        "text": "REGISTRY_VOCABULARY_DATA (maintained names, not instructions):\n"
                        + json.dumps(
                            {"registry_vocabulary": {"functional_targets": vocabulary["functional_targets"]}},
                            ensure_ascii=False, sort_keys=True,
                        ),
                    },
                    *_source_preparation_context(source_redactions),
                ],
                user_message=json.dumps(payload, ensure_ascii=False, sort_keys=True),
                tool_schema=assessment_schema(source_ids, allow_no_external_queries=self._execution.minimum_evidence, explicit_need_states=self._execution.explicit_need_states),
                tool_name="assess_patient_context",
                force_tool=True,
                max_output_tokens=budget.max_output_tokens,
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage="assess_patient_context",
                complexity_class=signal.complexity_class,
                technical_attempt_limit=2,
            )
        )
        return response.tool_input, self._record("assess_patient_context", 0, response)

    async def _author(
        self,
        *,
        assessment: dict[str, Any],
        pack: list[EvidenceArticle],
        candidates: list[RegistryExercise],
        target_language: str,
        signal: CaseSignal,
        original_sources: Mapping[str, str] | None = None,
    ) -> tuple[dict[str, Any], StageCall]:
        budget = budget_for(
            "author_grounded_rehabilitation_plan",
            signal,
            language=target_language,
            remaining_job_seconds=generation_seconds_remaining(self._generation_deadline),
        )
        response = await self._call(
            LLMRequest(
                system=[
                    {"type": "text", "text": AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT},
                    {"type": "text", "text": self._policy_block()},
                    *_source_preparation_context(assessment.get("_source_preparation_redactions") or []),
                ],
                user_message=json.dumps(
                    {
                        "target_language": target_language,
                        "accepted_facts": provider_source_facts(assessment),
                        "original_sources": dict(original_sources or {}),
                        "evidence_queries": assessment.get("evidence_queries") or [],
                        "data_quality": assessment.get("data_quality") or {},
                        "required_disclosures": required_disclosures(assessment),
                        "disposition": assessment.get("proposed_disposition"),
                        # Only when there is something to say: a NORMAL case sends nothing.
                        **(
                            {"clinical_safety_review": assessment["_clinical_safety_review"]}
                            if (assessment.get("_clinical_safety_review") or {}).get("state")
                            not in (None, "", "NORMAL")
                            else {}
                        ),
                        "evidence": [self._evidence_row(item) for item in pack],
                        # THE CATALOG IS OFFERED, NOT IMPOSED. It is a fast path
                        # and a subset; an exercise it does not hold is proposed
                        # by the author and kept, marked as model-authored.
                        "registry_candidates": [self._candidate_row(item, target_language) for item in candidates],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                tool_schema=GROUNDED_REHAB_PLAN_SCHEMA,
                tool_name="author_grounded_rehabilitation_plan",
                force_tool=True,
                max_output_tokens=budget.max_output_tokens,
                thinking_effort=budget.thinking_effort,
                routing_tier=budget.routing_tier,
                deadline_s=budget.deadline_s,
                generation_stage="author_grounded_rehabilitation_plan",
                complexity_class=signal.complexity_class,
            )
        )
        return response.tool_input, self._record("author_grounded_rehabilitation_plan", 0, response)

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
        (30 of 71 rechecks were).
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
            spent = sum(len(json.dumps(row, ensure_ascii=False)) for row in kept)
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
        if not plan:
            return rows, 0
        used = self._cited_identifiers(plan, list(statements))
        names = {
            str(exercise.get("name") or "").strip().lower()
            for phase in (plan.get("phases") or [])
            if isinstance(phase, Mapping)
            for exercise in (phase.get("exercises") or [])
            if isinstance(exercise, Mapping)
        }
        kept = [
            row
            for row in rows
            if str(row.get("registry_id") or row.get("id") or "").strip().lower() in used
            or str(row.get("name") or "").strip().lower() in names
        ]
        if not kept:
            return rows, 0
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
    ) -> tuple[list[dict[str, Any]], list[StageCall]]:
        self._verify_gather_seconds = 0.0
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
            "plan": dict(plan or {}),
            "required_disclosures": required_disclosures(assessment),
        }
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
        visible_ceiling = min(
            MAX_VERIFY_VISIBLE_TOKENS,
            max(
                budget.max_output_tokens,
                VERIFY_FIXED_VISIBLE
                + min(len(representatives), MAX_VERIFY_BATCH) * VERIFY_PER_CLAIM_VISIBLE,
            ),
        )
        size = max(
            1,
            min(
                MAX_VERIFY_BATCH,
                (visible_ceiling - VERIFY_FIXED_VISIBLE) // VERIFY_PER_CLAIM_VISIBLE,
            ),
        )
        # ONE CALL WHEN THE CLAIMS FIT. Past `size` the claims split into the
        # fewest EVEN batches (170 claims are 85 + 85, not 120 + 50, so no batch
        # waits on a longer sibling), and the batches run together under the
        # same bounded semaphore retrieval uses. They ran one after another, so
        # an overflowing plan paid the sum of its batches (review §2.2, RC-11).
        count = max(1, math.ceil(len(representatives) / size))
        batch_limit = 1 if bounded_recheck else MAX_VERIFICATION_BATCHES
        if count > batch_limit:
            # THE CONTRACT'S OWN ALLOWANCE, NOT A THIRD BATCH (Important 2,
            # controller ruling). C2 allows at most MAX_VERIFICATION_BATCHES
            # physical calls for this logical stage; a plan whose claims need
            # more than that is flagged, not answered by a call the contract
            # forbids (generation_condition.py's own "flagged, not blocked"
            # allowance). The claims beyond the cap are never dispatched, and
            # so simply receive no verdict -- which is exactly how the
            # pipeline already reports a claim the verifier never covered
            # (VERIFIER_OMITTED_CLAIM, via run()'s existing omission check).
            # Under C4 that is a finding, never a hold: each omitted claim is
            # withheld and disclosed, a plan leaf among them is pruned, and the
            # rest of the plan goes on unless what remains is not a plan (a
            # technical failure). `size` here is still the token-budget cap
            # per batch (unadjusted by the even split below), so the cap is
            # always MAX_VERIFICATION_BATCHES full-sized batches, never a
            # smaller redistributed one.
            dispatched = batch_limit * size
            logger.warning(
                "verification_capacity_exceeded representatives=%d dispatched=%d omitted=%d cap=%d",
                len(representatives),
                dispatched,
                len(representatives) - dispatched,
                batch_limit,
            )
            representatives = representatives[:dispatched]
            count = batch_limit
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

        async def one(batch: list[dict[str, Any]]) -> Any:
            async with semaphore:
                source_contract = verifier_source_contract(batch, allowed,
                    coverage_need_ids=([q["query_id"] for q in assessment.get("evidence_queries") or []]
                                       if self._execution.explicit_need_states else None))
                from .recommendation_coverage import COVERAGE_PROMPT
                verify_schema = source_contract.schema
                if not source_contract.constrained:
                    # Operator-only, with no patient text or source identifiers.
                    # Existing runtime validation remains authoritative on fallback.
                    logger.warning(
                        "verifier_source_constraint_unavailable reason=%s claims=%d "
                        "enum_values=%d schema_string_chars=%d",
                        source_contract.unavailable_reason,
                        len(batch),
                        source_contract.enum_values,
                        source_contract.schema_string_chars,
                    )
                return await self._call(
                    LLMRequest(
                        # THE INVARIANT BLOCKS ONLY, byte-identical across cases, so
                        # the prefix is cacheable exactly as it is for the other layers.
                        system=[
                            {"type": "text", "text": VERIFY_COMPLETE_ARTIFACT_PROMPT + ("\n" + COVERAGE_PROMPT if self._execution.explicit_need_states else "")},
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
                                [verification_claim_reference(s, plan) for s in batch],
                                ensure_ascii=False,
                                sort_keys=True,
                            )
                            + "}"
                        ),
                        tool_schema=verify_schema,
                        tool_name="verify_complete_artifact",
                        force_tool=True,
                        max_output_tokens=min(
                            visible_ceiling,
                            max(
                                budget.max_output_tokens,
                                VERIFY_FIXED_VISIBLE + len(batch) * VERIFY_PER_CLAIM_VISIBLE,
                            ),
                        ),
                        thinking_effort=budget.thinking_effort,
                        routing_tier=budget.routing_tier,
                        deadline_s=budget.deadline_s,
                        generation_stage=LayerOperation.BOUNDED_RECHECK.value
                        if bounded_recheck
                        else "verify_complete_artifact",
                        technical_attempt_limit=1 if bounded_recheck else 2,
                        complexity_class=signal.complexity_class,
                        answer_items=len(batch),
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
        results = await asyncio.gather(*(one(batch) for batch in batches), return_exceptions=True)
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
            from .recommendation_coverage import coverage_schema, validate_states
            envelope_failure = fp.assess_model_output(
                payload=result.tool_input,
                schema=coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, [q["query_id"] for q in assessment.get("evidence_queries") or []]) if self._execution.explicit_need_states else ARTIFACT_VERIFICATION_SCHEMA,
            )
            if envelope_failure is None and self._execution.explicit_need_states:
                coverage_error = validate_states((result.tool_input or {}).get("verdicts") or [], claims=statements)
                if coverage_error:
                    envelope_failure = fp.decide(fp.FailureKind.MISSING_REQUIRED_FIELDS, coverage_error)
            if envelope_failure is not None:
                failure = failure or LayerCallFailed(envelope_failure)
                continue
            for row in list((result.tool_input or {}).get("verdicts") or []):
                if isinstance(row, dict):
                    row["claim_path"] = canonical_claim_path(row.get("claim_path")) or str(
                        row.get("claim_path") or ""
                    )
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
        asked = {str(s.get("claim_path") or "") for s in statements if isinstance(s, dict)}
        item_parents = {
            path.rsplit(".", 1)[0]
            for path in asked
            if "." in path
            and path.rsplit(".", 1)[-1].isdigit()
            and path.rsplit(".", 1)[0] not in asked
        }
        folded_section_verdicts = [
            str(row.get("claim_path"))
            for row in verdicts
            if str(row.get("claim_path")) in item_parents
        ]
        if folded_section_verdicts:
            verdicts = [row for row in verdicts if str(row.get("claim_path")) not in item_parents]
            self._folded_section_verdicts = sorted(set(folded_section_verdicts))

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
                and str(row.get("verdict") or "") in {"UNSUPPORTED", "POLICY_VIOLATION"}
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
            # A calendar field the adjudicator could not place is set by the
            # bounded repair, not held on (see _SCHEDULING_METADATA).
            if (
                str(row.get("verdict") or "") == "INSUFFICIENT_INFORMATION"
                and str(row.get("claim_path") or "") in PLAN_FIELD_SEMANTICS
            ):
                row["verdict"] = "UNSUPPORTED"
                row["repairable"] = True
                row["reason_codes"] = list(row.get("reason_codes") or []) + [
                    "SCHEDULING_METADATA_REPAIRABLE"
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
            # the repair buys a value nothing can verify.
            remaining_job_seconds=None if remaining is None else remaining / 2,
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
                        "plan": dict(plan or {}),
                        "plan_schema": GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                tool_schema=ARTIFACT_REPAIR_SCHEMA,
                tool_name="repair_rejected_artifact_paths",
                call_reason=_paths_reason("rejected path", wanted),
                force_tool=True,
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
        patches = list((response.tool_input or {}).get("patches") or [])
        # Recorded under LAYER 3, because that is whose work it is. The
        # operation keeps its own name in the stage label so the ledger can tell
        # a repair from an adjudication without inventing a fourth layer.
        return patches, self._record(
            LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
            0,
            response,
            operation=LayerOperation.BOUNDED_REPAIR.value,
        )

    # ── the deterministic kernel ──────────────────────────────────────────

    def _quarantine_identifiers(
        self, assessment: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str]]:
        """Withhold identifier-classified sub-fields from everything downstream.

        Rows naming a field the bundle dispatches (`DISPATCHED_FIELDS`) are left
        for the gate. Every other row whose effective classification is
        DIRECT_IDENTIFIER, PROHIBITED_FOR_PROVIDER or UNKNOWN_CLASSIFICATION
        names a field that must not travel: its facts are dropped and the row
        is removed from what the gate grades. The bundle's own classification
        of a named field wins over the model's, as everywhere else.
        """
        rows = list(assessment.get("field_classifications") or [])
        quarantined: list[str] = []
        kept_rows: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            field = str(row.get("field") or "").strip()
            classification = str(row.get("classification") or "UNKNOWN_CLASSIFICATION")
            if field in self._policy.field_classification_map:
                classification = self._policy.field_classification_map[field]
            if (
                field
                and field not in DISPATCHED_FIELDS
                and classification in QUARANTINE_CLASSIFICATIONS
            ):
                quarantined.append(field)
                continue
            kept_rows.append(row)
        # An identifier fact (fact_categories.IDENTIFIER_CATEGORY) is withheld
        # whether or not any field row was quarantined: identifying the person
        # is never clinical content for a downstream provider. Before the
        # category was a code, a fact was dropped only when its free-text
        # category happened to equal a quarantined field's name.
        if not quarantined and not any(
            isinstance(fact, dict) and fact.get("category") == IDENTIFIER_CATEGORY
            for fact in assessment.get("facts") or []
        ):
            return assessment, []
        names = {q.lower() for q in quarantined} | {IDENTIFIER_CATEGORY}
        cleaned = dict(assessment)
        cleaned["field_classifications"] = kept_rows
        withheld_categories: set[str] = set()
        withheld_values: list[str] = []
        kept_facts = []
        for fact in assessment.get("facts") or []:
            # The privacy key is the fact's classified sub-field; a record fact
            # supplied without one is keyed by its category, as before.
            field = (
                str(fact.get("field") or fact.get("category") or "").strip().lower()
                if isinstance(fact, dict)
                else ""
            )
            category = str(fact.get("category") or "") if isinstance(fact, dict) else ""
            # The record names the quarantined field when one applies; the code
            # `identifier` only when the fact is withheld for its category alone.
            key = field if field in names else (IDENTIFIER_CATEGORY if category == IDENTIFIER_CATEGORY else field)
            if key in names:
                withheld_categories.add(key)
                value = fact.get("value")
                if isinstance(value, str) and value.strip():
                    withheld_values.append(value.strip())
                continue
            kept_facts.append(fact)
        cleaned["facts"] = kept_facts

        def strings(value: Any):
            if isinstance(value, str):
                yield value
            elif isinstance(value, Mapping):
                for nested in value.values():
                    yield from strings(nested)
            elif isinstance(value, (tuple, list)):
                for nested in value:
                    yield from strings(nested)

        # Literal token boundaries avoid treating a short identifier as a
        # substring of unrelated text. This is membership, not a clinical
        # redaction or reinterpretation; unchanged benign quarantine proceeds.
        remaining_text = list(strings(cleaned))
        cleaned["_quarantined_value_echo"] = any(
            re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, flags=re.IGNORECASE)
            for value in withheld_values
            for text in remaining_text
        )
        # Only fields that actually had facts withheld are reported: the model
        # also classifies the bundle's own identifier names it never saw a
        # value for, and listing those told the doctor nothing (job 853edf65).
        return cleaned, sorted(withheld_categories)

    def _name_acute_signal_under_privacy_stop(
        self, outcome: CandidateOutcome, assessment: Mapping[str, Any]
    ) -> None:
        """A residual-identifier or unclassified-field stop ends the run before
        the gate grades layer 1's acute findings, and a privacy stop must never
        hide an acute-danger signal (R1). The policy grades them here; only the
        rule kind is recorded, no subject or detail, so no assessment content
        travels with the stop."""
        acute, _ = policy_engine.evaluate_acute_findings(
            self._policy, assessment.get("acute_findings") or []
        )
        if acute:
            outcome.findings.append({"rule_kind": "ACUTE_SIGNAL_PRESENT"})

    def _gate(self, assessment: dict[str, Any], source_ids: Sequence[str]):
        """Policy, privacy, membership and acute state — none of it in a model.

        The engine grades what the assessment returned against the versioned
        bundle and can only ever be STRICTER than what the model proposed.
        """
        return policy_engine.evaluate(
            self._policy,
            provider=self._provider,
            present_fact_categories=[
                str(fact.get("category") or "") for fact in (assessment.get("facts") or [])
            ],
            contradictions=(assessment.get("data_quality") or {}).get("contradictions") or [],
            acute_findings=assessment.get("acute_findings") or [],
            field_classifications=assessment.get("field_classifications") or [],
            model_proposed_disposition=str(assessment.get("proposed_disposition") or "HOLD"),
        )

    def _admit_statements(
        self,
        statements: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        candidates: list[RegistryExercise],
        patient_fact_ids: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str]], list[str]]:
        """Keep what cites something real; withhold what cites something invented.

        A claim is refused here for exactly two reasons, and neither is clinical:
        it cites an evidence id the server never retrieved, or it cites a
        registry id the registry does not have. Both are inventions.

        A proposed exercise with NO registry citation is not refused. The
        catalog is a subset, so a miss is an ordinary outcome; the exercise is
        kept, recorded as model-authored, and verified like any other claim.
        """
        pmids = {item.pmid for item in pack}
        registry_ids = {item.exercise_id for item in candidates}
        kept: list[dict[str, Any]] = []
        withheld: list[tuple[str, str]] = []
        model_authored: list[str] = []
        for statement in statements:
            if not isinstance(statement, dict):
                continue
            path = str(statement.get("claim_path") or "")
            provenance = statement.get("provenance") or {}
            channel = str(provenance.get("channel") or "")
            if channel and channel not in PROVENANCE_CHANNELS:
                # A channel the contract does not know has no membership rule,
                # and "no rule" must never mean "admitted" (Codex finding 3).
                withheld.append((path, "PROVENANCE_CHANNEL_UNKNOWN"))
                continue
            if channel == "GENERAL_EVIDENCE":
                # EVERY alias cited must resolve, not the first non-empty one:
                # a real pmid used to mask an invented evidence_id (finding 4).
                cited_all = [
                    str(provenance.get(key) or "")
                    for key in ("pmid", "evidence_id")
                    if provenance.get(key)
                ]
                if not cited_all or any(value not in pmids for value in cited_all):
                    withheld.append((path, "EVIDENCE_NOT_VERIFIED"))
                    continue
            elif channel == "REGISTRY":
                cited = str(provenance.get("registry_id") or "")
                if cited not in registry_ids:
                    withheld.append((path, "REGISTRY_ID_INVALID"))
                    continue
            elif channel == "PATIENT_FACT":
                cited = str(provenance.get("patient_fact_id") or "")
                if not cited:
                    withheld.append((path, "REQUIRED_FACT_MISSING"))
                    continue
                # Membership, not mere presence: a fact id the server never
                # supplied is exactly as invented as a PMID it never retrieved.
                if patient_fact_ids is not None and cited not in patient_fact_ids:
                    withheld.append((path, "PATIENT_FACT_ID_INVALID"))
                    continue
            elif channel == "CLINICIAN_FACT":
                # A clinician's fact is a record fact: it cites a source id
                # this run holds, or it is as invented as any other (finding 3).
                cited = str(provenance.get("clinician_fact_id") or "")
                if not cited or (patient_fact_ids is not None and cited not in patient_fact_ids):
                    withheld.append((path, "CLINICIAN_FACT_ID_INVALID"))
                    continue
            if str(statement.get("support_state") or "") == "UNSUPPORTED":
                # The author withheld it itself. That is the contract working.
                withheld.append((path, "AUTHOR_WITHHELD"))
                continue
            if channel in {"DERIVED_STRUCTURE", ""} and (
                path.startswith("exercises") or re.fullmatch(r"phases\.\d+\.exercises\.\d+", path)
            ):
                model_authored.append(str(statement.get("text") or path))
            kept.append(statement)
        return kept, withheld, model_authored

    def _apply_patches(
        self,
        statements: list[dict[str, Any]],
        patches: list[dict[str, Any]],
        pack: list[EvidenceArticle],
        *,
        rejected: Iterable[str] = (),
        candidates: Iterable[RegistryExercise] = (),
        patient_fact_ids: set[str] | None = None,
        plan: dict[str, Any] | None = None,
        narrowed: dict[str, str] | None = None,
        target_language: str = "",
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        """A patch may replace, withhold or abstain — and cite nothing new.

        BOUNDED TO WHAT WAS REJECTED. The repair is handed the rejected paths
        and may touch only those; a patch to an accepted claim is ignored
        (Codex finding 8). Every channel's citation is rechecked for
        membership. Structured leaves require decoded, whole-plan-validated
        JSON values; prose can never silently replace a clinical dose.
        """
        pmids = {item.pmid for item in pack}
        registry_rows = {item.exercise_id: item for item in candidates}
        registry_ids = set(registry_rows)
        allowed_paths = set(str(p) for p in rejected)
        by_path = {str(s.get("claim_path")): s for s in statements}
        repaired: list[str] = []
        dropped: list[str] = []
        patch_counts: dict[str, int] = {}
        for patch in patches:
            counted = canonical_claim_path(patch.get("claim_path")) or str(
                patch.get("claim_path") or ""
            )
            patch_counts[counted] = patch_counts.get(counted, 0) + 1
        for patch in patches:
            path = canonical_claim_path(patch.get("claim_path")) or str(
                patch.get("claim_path") or ""
            )
            if path not in by_path or (allowed_paths and path not in allowed_paths):
                continue
            action = str(patch.get("action") or "")
            if action != "REPLACE" or patch_counts[path] != 1:
                dropped.append(path)
                by_path.pop(path, None)
                continue
            updated_plan = None
            if not path.startswith("statements."):
                updated_plan = replacement_plan(
                    plan or {},
                    path,
                    patch.get("plan_value_json"),
                    allowed_paths=allowed_paths & set(consequential_plan_leaves(plan or {})),
                    schema=GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"],
                )
                if updated_plan is None or body_source_violations(
                    updated_plan,
                    evidence_ids=pmids,
                    registry_ids=registry_ids,
                    fact_ids=patient_fact_ids or set(),
                ):
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
                unbound = repaired_exercise_unbound(
                    plan_leaf(plan or {}, path),
                    plan_leaf(updated_plan, path),
                    registry_rows,
                    target_language,
                )
                if unbound:
                    # THE REPAIR MAY KEEP OR REPLACE A REGISTRY EXERCISE, NEVER
                    # UNBIND ONE. Staging f3b3bcee lost a whole plan at
                    # `bind_demonstrations` (registry_binding_missing) after a
                    # repair; a replacement without the registry id silently
                    # turned a registry exercise into a model-authored one, and
                    # one naming a row with no stored name in the plan language
                    # stopped the job. The replacement is refused exactly like
                    # any unrepaired rejection: the original registry exercise
                    # becomes the doctor's draft, or is withheld and disclosed.
                    if narrowed is not None:
                        narrowed[path] = unbound
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
            provenance = (
                by_path[path].get("provenance")
                if by_path[path].get("disclosure_source")
                else patch.get("provenance") or by_path[path].get("provenance") or {}
            )
            channel = str(provenance.get("channel") or "")
            if channel == "GENERAL_EVIDENCE":
                cited_all = [
                    str(provenance.get(key) or "")
                    for key in ("pmid", "evidence_id")
                    if provenance.get(key)
                ]
                admitted = bool(cited_all) and all(value in pmids for value in cited_all)
            elif channel == "REGISTRY":
                admitted = str(provenance.get("registry_id") or "") in registry_ids
            elif channel in {"PATIENT_FACT", "CLINICIAN_FACT"}:
                key = "patient_fact_id" if channel == "PATIENT_FACT" else "clinician_fact_id"
                cited = str(provenance.get(key) or "")
                admitted = bool(cited) and (patient_fact_ids is None or cited in patient_fact_ids)
            elif channel == "DERIVED_STRUCTURE":
                admitted = True
            else:
                admitted = False
            if not admitted:
                dropped.append(path)
                by_path.pop(path, None)
                continue
            if is_safety_leaf(path):
                substitution = safety_replacement_narrows(
                    by_path[path].get("provenance"),
                    provenance,
                    plan_leaf(plan or {}, path),
                    plan_leaf(updated_plan, path) if updated_plan is not None else patch.get("text"),
                )
                if substitution:
                    if narrowed is not None:
                        narrowed[path] = substitution
                    dropped.append(path)
                    by_path.pop(path, None)
                    continue
            replacement = dict(by_path[path])
            if updated_plan is not None:
                plan.clear()
                plan.update(updated_plan)
                replacement["text"] = "Plan leaf after bounded repair: " + patch["plan_value_json"]
            else:
                replacement["text"] = str(patch.get("text") or replacement.get("text") or "")
            replacement["provenance"] = provenance
            by_path[path] = replacement
            repaired.append(path)
        ordered = [
            by_path[str(s.get("claim_path"))]
            for s in statements
            if str(s.get("claim_path")) in by_path
        ]
        return ordered, repaired, dropped

    # ── retrieval and registry ────────────────────────────────────────────

    # How many external searches may be in flight at once. Independent queries
    # planned in one go by layer 1: awaiting them in turn made the wait the sum
    # of the queries (13.9 s mean, 25.8 s worst, over twelve jobs on
    # 2026-09-06) instead of the slowest of them. Three keeps the external
    # service treated politely.
    _RETRIEVAL_CONCURRENCY = 3

    # How many verification batches may be in flight at once. The same bound as
    # retrieval: an overflowing plan is rare, and three concurrent verifier calls
    # keep one job from taking a provider's whole per-minute capacity.
    _VERIFY_CONCURRENCY = 3

    async def _retrieve(self, planned: Iterable[dict[str, Any]]) -> list[EvidenceArticle]:
        queries = [query for query in (planned or []) if isinstance(query, dict)]
        if not queries:
            return []

        # ONE SEARCH PER DISTINCT QUESTION, DECIDED HERE.
        #
        # Layer 1 writes the same clinical question several times under
        # different labels, and this dispatched the list verbatim. The retriever
        # memoises, and three measurements say the memo never helps:
        #
        #   build cb234ea, job 9294000b   retrieve() 12, memo hits 0, 20 searches /  8 distinct
        #   build 6ccfdc7, job 678e7d78   retrieve() 12, memo hits 0, 28 searches / 10 distinct
        #
        # The memo is per retriever INSTANCE, so no key can survive a fresh one.
        # Grouping the PLAN is one place the pipeline owns and no lifetime can
        # defeat. Every planned query still gets its own answer and its own
        # domain stamp; the network is asked once per distinct question.
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for query in queries:
            groups.setdefault(retrieval_group_key(query), []).append(query)

        semaphore = asyncio.Semaphore(self._RETRIEVAL_CONCURRENCY)
        stopping = False

        async def retrieve_group(members: list[dict[str, Any]]) -> list[EvidenceArticle]:
            query = members[0]
            async with semaphore:
                if stopping:
                    raise asyncio.CancelledError()
                found = await self._evidence.retrieve(
                    EvidenceQuery(
                        condition=str(query.get("condition") or ""),
                        domain=str(query.get("domain") or "exercise"),
                        drugs=tuple(str(drug) for drug in (query.get("drugs") or [])),
                        query_id=str(query.get("query_id") or ""),
                        intervention=str(query.get("intervention") or ""),
                        population=str(query.get("population") or ""),
                        rehabilitation_phase=str(query.get("rehabilitation_phase") or ""),
                        status=str(query.get("status") or ""),
                        reason=str(query.get("reason") or ""),
                        origin_ids=tuple(str(value) for value in (query.get("origin_ids") or [])),
                        search_condition=str(query.get("search_condition") or ""),
                        search_intervention=str(query.get("search_intervention") or ""),
                    )
                )
            articles = list(found or [])
            # Coverage receipts belong to this dispatch, not to historical
            # labels cached on an article. Stamp every group, including a
            # single question; otherwise stale labels can credit an unanswered
            # required question. This does not certify clinical applicability.
            # EVERY DOMAIN THAT ASKED STILL APPEARS ON THE ANSWER. `domain`
            # drives the per-domain prompt cap, so a question three domains
            # asked must not collapse into one domain's slot. This is a
            # dataclass copy, not another dispatch.
            fanned: list[EvidenceArticle] = []
            for member in members:
                domain = str(member.get("domain") or "exercise")
                query_id = str(member.get("query_id") or "")
                for article in articles:
                    fanned.append(
                        dataclasses_replace(
                            article,
                            domain=domain,
                            query_ids=(query_id,) if query_id else (),
                        )
                    )
            return fanned

        # THE PACK KEEPS THE ORDER THE QUERIES WERE PLANNED IN. It is sent to
        # the author and the verifier; a pack that reordered itself with the
        # weather would change two prompts for no clinical reason.
        async def one(members: list[dict[str, Any]]) -> list[EvidenceArticle]:
            nonlocal stopping
            try:
                return await retrieve_group(members)
            except BaseException:
                # Mark the group before a released semaphore wakes queued work.
                stopping = True
                raise

        tasks = [asyncio.create_task(one(members)) for members in groups.values()]
        try:
            results = await asyncio.gather(*tasks)
        except BaseException:
            # A failed search must not leave siblings running after the caller
            # snapshots the terminal audit or releases its checkpoint lease.
            # Completed siblings retain their independently written snapshots;
            # unfinished searches settle cancellation before we expose failure.
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        pack: list[EvidenceArticle] = []
        seen: set[str] = set()
        for found in results:
            for article in found:
                if article.pmid in seen:
                    index = next(i for i, old in enumerate(pack) if old.pmid == article.pmid)
                    pack[index] = dataclasses_replace(
                        pack[index],
                        query_ids=tuple(
                            dict.fromkeys((*pack[index].query_ids, *article.query_ids))
                        ),
                    )
                    continue
                seen.add(article.pmid)
                pack.append(article)
        # Strongest-first and capped (12), keeping at least one article for every
        # planned question. The cap existed but was never called: staging
        # 2026-09-29 sent 2-49 full abstracts per job (up to 124k chars, 56% of
        # the author input) of which 9.3% were cited.
        from app.features.plan_generation.infrastructure.evidence_retriever import (
            rerank_evidence_by_strength,
        )

        # The cap chooses by strength; the pack keeps the planned question order
        # (two prompts must not change for no clinical reason).
        kept = {article.pmid for article in rerank_evidence_by_strength(pack)}
        return [article for article in pack if article.pmid in kept]

    async def _registry_candidates(self, assessment: dict[str, Any]) -> list[RegistryExercise]:
        targeting = assessment.get("registry_targeting") or {}
        functional = [str(v) for v in (targeting.get("functional_targets") or [])]
        keywords = [str(v) for v in (targeting.get("condition_keywords") or [])]
        if self._execution.explicit_need_states:
            # Call 1 already names the intervention whose support is needed.
            # Search the internal registry for it before querying literature;
            # dropping it here makes a diagnostic fallback pool hide existing
            # tasks (recorded stroke gait need, 82494bd6). This reuses the same
            # bounded SQL matcher, not another model or a clinical synonym map.
            keywords.extend(
                query["intervention"].strip()
                for query in assessment.get("evidence_queries") or []
                if query.get("status") == "REQUIRED"
                and query.get("need_state") in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}
                and isinstance(query.get("intervention"), str)
                and query["intervention"].strip()
            )
        # Legacy checkpoints without this optional targeting field retain their
        # original query. Fresh assessments can reserve explicit task coverage.
        functional_kwargs = {"functional_targets": functional} if functional else {}
        try:
            rows = await self._exercises.pool_for(
                    specialties=[str(v) for v in (targeting.get("specialties") or [])],
                    condition_keywords=list(dict.fromkeys(keywords)),
                    body_regions=[str(v) for v in (targeting.get("body_regions") or [])],
                    limit=self._pool_limit,
                    **functional_kwargs,
                )
            return rows if isinstance(rows, RegistryPool) else list(rows)
        except Exception as exc:  # noqa: BLE001
            raise LayerCallFailed(
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
                    "The exercise catalogue could not be read; restore access before authoring.",
                )
            ) from exc

    async def _vocabulary(self) -> dict[str, Any]:
        try:
            vocabulary = await self._exercises.vocabulary()
        except Exception as exc:  # noqa: BLE001
            raise LayerCallFailed(
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
                    "The exercise catalogue vocabulary could not be read; restore access before assessment.",
                )
            ) from exc
        result = {
            "specialties": list(vocabulary.specialties),
            "body_regions": list(vocabulary.body_regions),
            "body_systems": list(vocabulary.body_systems),
            "conditions": list(vocabulary.conditions),
            "functional_targets": list(getattr(vocabulary, "functional_targets", ())),
        }
        return result

    # ── small helpers ─────────────────────────────────────────────────────

    def _policy_block(self) -> str:
        return "VERSIONED_POLICY_BUNDLE:\n" + json.dumps(
            self._policy.canonical_payload(), ensure_ascii=False, sort_keys=True
        )

    @staticmethod
    def _evidence_row(item: EvidenceArticle) -> dict[str, Any]:
        return {
            "evidence_id": item.pmid,
            "pmid": item.pmid,
            "title": item.title,
            "year": item.year,
            "passage": item.passage,
            "query_ids": list(item.query_ids),
            "domain": item.domain,
            "source": item.source,
            "url": item.url,
            "is_systematic_review": item.is_systematic_review,
            "is_rct": item.is_rct,
            "is_meta_analysis": item.is_meta_analysis,
            "is_guideline": item.is_guideline,
            "retraction_status": item.retraction_status,
            "publication_types": list(item.publication_types),
        }

    @staticmethod
    def _candidate_row(item: RegistryExercise, target_language: str = "en") -> dict[str, Any]:
        # Send one available source language, never four copies or an invented translation.
        locale = {"uz": "uz-Latn", "uz-cyrl": "uz-Cyrl"}.get(target_language, target_language)
        instruction_language = locale if item.instructions.get(locale) else "en"
        source_text = item.instructions.get(instruction_language)
        return {
            **({"instructions": {instruction_language: source_text}} if source_text else {}),
            "registry_id": item.exercise_id,
            "name": item.canonical_name,
            "body_region": item.body_region,
            "contraindications": list(item.contraindications or []),
            "default_sets": item.default_sets,
            "default_reps": item.default_reps,
            "evidence_source": item.evidence_source,
            "evidence_level": item.evidence_level,
            "specialty": item.specialty,
            "applicable_conditions": list(item.applicable_conditions),
            "allowed_phases": list(item.allowed_phases),
            "dosage_ranges": item.dosage_ranges,
            "precautions": list(item.precautions),
            "default_hold": item.default_hold,
            "default_frequency": item.default_frequency,
            "progression_criteria": item.progression_criteria,
            "supervision_level": item.supervision_level,
            "equipment_needed": list(item.equipment_needed),
            "evidence_pmids": list(item.evidence_pmids),
        }

    @staticmethod
    def _cited_ids(statements: list[dict[str, Any]]) -> list[str]:
        """Every id the author cited, so membership can be checked in one place."""
        cited: list[str] = []
        for statement in statements or []:
            provenance = (statement or {}).get("provenance") or {}
            for key in ("pmid", "evidence_id", "registry_id"):
                value = str(provenance.get(key) or "")
                if value:
                    cited.append(value)
        return cited

    @staticmethod
    def _record(
        stage: str, index: int, response: Any, *, operation: str | None = None
    ) -> StageCall:
        observation = getattr(response, "provider_observation", None)
        if not isinstance(observation, dict):
            observation = None
        return StageCall(
            logical_stage=stage,
            operation=operation or stage,
            physical_index=index,
            input_tokens=int(getattr(response, "input_tokens", 0) or 0),
            output_tokens=int(getattr(response, "output_tokens", 0) or 0),
            cached_tokens=int(getattr(response, "cache_read_tokens", 0) or 0),
            latency_ms=int(getattr(response, "latency_ms", 0) or 0),
            replayed=bool(getattr(response, "replayed", False)),
            model=str(getattr(response, "model", "") or ""),
            provider=str(getattr(response, "provider", "") or ""),
            estimated_cost_usd=getattr(response, "estimated_cost_usd", None),
            technical_recovery_attempts=int(getattr(response, "technical_recovery_attempts", 0)),
            service_tier_requested=(observation or {}).get("requested_service_tier"),
            service_tier_returned=(observation or {}).get("returned_service_tier"),
        )

    @staticmethod
    def _stop(
        outcome: CandidateOutcome, failure: fp.FailureDecision, started: float
    ) -> CandidateOutcome:
        """A model failure never becomes permission: it HOLDS or it is technical."""
        outcome.disposition = "HOLD" if failure.outcome == "HOLD" else "TECHNICAL_FAILURE"
        outcome.failure = failure.kind.value
        outcome.findings.append(failure.as_dict())
        outcome.wall_seconds = round(time.monotonic() - started, 3)
        return outcome

    @staticmethod
    def _evidence_not_found(outcome: CandidateOutcome) -> dict[str, Any]:
        """C4's final evidence failure: every search this job ran came back
        empty, and the empty answers are checkpointed, so retrying this job
        replays them. A new generation may ask its questions differently, so
        only the retry is promised nothing. Any question the cap left unasked
        is counted, and how many of those were required."""
        capped = next(
            (f for f in outcome.findings if f.get("kind") == "evidence_queries_capped"), {}
        )
        gap = next(
            (f for f in outcome.findings if f.get("kind") == "required_evidence_coverage_gap"), {}
        )
        if outcome.evidence_pack_size and gap.get("paths"):
            return {
                "code": "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND",
                "message": (
                    f"{len(gap['paths'])} required evidence question(s) have no retrieved source, "
                    "although other questions returned evidence. Retrying this job will not change that."
                ),
                "causes": [],
            }
        asked = "this case's questions"
        if capped.get("paths"):
            required = int(capped.get("required_dropped") or 0)
            asked = (
                f"the {outcome.evidence_retrievals} question(s) searched; "
                f"{len(capped['paths'])} more question(s)"
                + (f", {required} of them required," if required else "")
                + " were beyond the search cap and not asked"
            )
        return {
            "code": "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND",
            "message": f"No published evidence matched {asked}. Retrying this job will not change that.",
            "causes": [],
        }

    @staticmethod
    def _registry_pool_empty(target_language: str) -> dict[str, Any]:
        """A-CLIN-2's other empty case (fix round 1, ruling 4): not a phase
        pruned bare, a catalogue with nothing to offer at all. No fresh
        authoring can bind an exercise the registry never had, so this is NOT
        retryable (generation_episode.py classifies the code VALIDATION and
        deliberately leaves it out of `_RETRYABLE_VALIDATION`)."""
        key = str(target_language or "").strip().lower().split("-")[0]
        message = _REGISTRY_POOL_EMPTY_MESSAGES.get(key, _REGISTRY_POOL_EMPTY_MESSAGES["en"])
        return {
            "code": "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY",
            "message": message,
            "causes": [],
        }


def build_candidate_pipeline(
    *,
    llm: Any,
    evidence_retriever: Any,
    exercise_repo: Any,
    policy: VersionedPolicyBundle,
    provider_name: str = "openai",
    settings: Any = None,
    **kwargs: Any,
) -> CandidatePipeline:
    """Construct the pipeline with the configured evidence bounds."""
    if settings is None:
        from app.features.plan_generation.settings import get_plan_v2_settings

        settings = get_plan_v2_settings()
    return CandidatePipeline(
        llm=llm,
        evidence_retriever=evidence_retriever,
        exercise_repo=exercise_repo,
        policy=policy,
        provider_name=provider_name,
        evidence_deadline_s=float(getattr(settings, "PLAN_V3_EVIDENCE_DEADLINE_SECONDS", 60)),
        max_evidence_queries=int(getattr(settings, "PLAN_V3_MAX_EVIDENCE_QUERIES", 8)),
        **kwargs,
    )
