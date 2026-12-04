"""Application ports — interfaces the use case depends on.

Following Dependency Inversion: the use case talks to these Protocols, not to
SQLAlchemy / Anthropic SDK directly. Concrete implementations live in
`infrastructure/`.
"""

from __future__ import annotations

from asyncio import CancelledError
from dataclasses import dataclass, field
from datetime import datetime
from typing import NamedTuple, Any, Protocol, runtime_checkable

from app.features.plan_generation.domain import (
    GeneratedPlan,
)


# ──────────────────────────────────────────────────────────────────────────
# Patient
# ──────────────────────────────────────────────────────────────────────────


@runtime_checkable
class PatientRepo(Protocol):
    # The patient record is read for generation once, by the Patient360
    # snapshot (infrastructure/patient_context_snapshot.py); there is no second
    # patient read on this port (ledger C5-7).
    async def doctor_has_patient(
        self, *, doctor_id: int, patient_id: int, clinic_id: int
    ) -> bool: ...

    async def can_add_new_plan(self, *, patient_id: int) -> bool: ...

# ──────────────────────────────────────────────────────────────────────────
# Exercise registry
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RegistryExercise:
    exercise_id: str
    canonical_name: str
    display_name_uz: str | None
    display_name_ru: str | None
    display_name_en: str | None
    specialty: str
    body_region: str | None
    category: str | None
    default_sets: str | None
    default_reps: str | None
    # None = the registry did not record this field (unknown); [] = the reviewed
    # row records an explicit empty list. Never collapse the two
    # (domain/registry_recording.py).
    contraindications: list[str] | None
    has_verified_video: bool
    video_url: str | None
    # The registry's own media state, not merely whether a playable asset
    # exists. `has_verified_video` collapses two clinically DIFFERENT facts into
    # one boolean: "this exercise needs no demonstration" and "this exercise
    # wants a demonstration and we do not have one". A doctor can act on the
    # second and has nothing to do about the first, so a UI given only the
    # boolean must either nag about both or stay silent about both.
    #
    # verified | placeholder | unavailable | not_required (see
    # models/exercise_library.py). None when the registry row said nothing.
    video_status: str | None = None
    video_review_candidate_url: str | None = None
    video_content_review: dict[str, Any] | None = None
    # Envelope used by post-LLM safety check. Schema:
    #   {sets_min, sets_max, reps_min, reps_max, duration_min, duration_max}
    # Sentinel reps_min=reps_max=1 marks non-rep-based exercise (duration-based
    # when duration_max present, education/instructional otherwise).
    dosage_ranges: dict[str, Any] | None = None
    # Registry safety text, surfaced to the reviewing doctor when the model left
    # the delivered exercise's own field blank (see use_case._resolve_exercises).
    # The safety scan consumes `contraindications`; `precautions` is display-only.
    # Same recording contract as `contraindications`: a row that states nothing
    # has not recorded it (None), which is not an empty list.
    precautions: list[str] | None = None
    # Registry evidence provenance — the guideline/standard this exercise traces to
    # (evidence_source, e.g. "ESSKA 2016") and its GRADE (evidence_level A/B/C).
    # Every registry exercise carries these (100% populated); they are the plan's
    # "cited" grounding for registry-backed exercises (which have no PMIDs), and are
    # surfaced onto the delivered exercise + recorded in the evidence ledger.
    evidence_source: str | None = None
    evidence_level: str | None = None
    # Complete registry suitability envelope. Candidate retrieval used to retain
    # these facts in Postgres but drop them at the repository boundary. The
    # evidence-aware suitability model therefore saw only a name plus warnings
    # and rejected even explicitly applicable, guideline-backed candidates.
    # Defaults keep older adapters/tests source-compatible while SQL-backed
    # production candidates always populate the authoritative values.
    aliases: list[str] = field(default_factory=list)
    # Uzbek Latin and Uzbek CYRILLIC are separately AUTHORED in the registry
    # (`display_name` carries en / ru / uz / uz-Latn / uz-Cyrl). Carrying only
    # the legacy `uz` alias meant the Cyrillic plan TRANSLITERATED the Latin
    # name instead of using the authored one, and transliteration is not
    # translation: measured against production 2026-08-31, all 2461 rows have an
    # authored uz-Cyrl and the transliterated value differed for 744 of them —
    # ANKLE_CALF_RAISE_001 rendered "Товонни котариш" against the authored
    # "Товонни кўтариш". 32 rows also have `uz` disagreeing with `uz-Latn`, so
    # the legacy alias substitutes safely for neither. Optional, so a row
    # without an authored value still falls back.
    display_name_uz_latn: str | None = None
    display_name_uz_cyrl: str | None = None
    body_system: str | None = None
    subcategory: str | None = None
    allowed_phases: list[str] = field(default_factory=list)
    applicable_conditions: list[str] = field(default_factory=list)
    safety_level: str | None = None
    default_hold: str | None = None
    default_frequency: str | None = None
    progression_criteria: str | None = None
    supervision_level: str | None = None
    equipment_needed: list[str] = field(default_factory=list)
    exercise_tags: list[str] = field(default_factory=list)
    evidence_pmids: list[str] = field(default_factory=list)
    icf_codes: list[str] = field(default_factory=list)
    instructions: dict[str, str] = field(default_factory=dict)
    difficulty_rank: int | None = None
    # Persisted revision plus a content identity; neither implies clinical approval.
    registry_version: int | None = None
    registry_content_sha256: str | None = None


@dataclass(frozen=True)
class AiSuggestedExerciseLog:
    """One AI-invented exercise queued for admin review.

    Batched so the post-LLM resolver can flush every invented exercise from a
    plan in a SINGLE write, instead of one awaited commit per exercise (which
    turned N invented exercises into N separate db round-trips)."""

    name: str
    condition: str
    doctor_id: int
    clinic_id: int
    plan_job_id: str


class RegistryVocabulary(NamedTuple):
    """The index terms this registry actually uses.

    Read from the registry itself, never written down here. It is the allowed
    answer set for targeting: a term that is not in the registry cannot select
    anything, so offering it would only invite a wrong answer.
    """

    specialties: tuple[str, ...]
    body_systems: tuple[str, ...]
    body_regions: tuple[str, ...]
    conditions: tuple[str, ...] = ()
    functional_targets: tuple[str, ...] = ()


class RegistryPool(list[RegistryExercise]):
    """List-compatible candidates with exact-snapshot availability diagnostics."""

    def __init__(self, rows=(), *, functional_targeting: dict[str, Any] | None = None):
        super().__init__(rows)
        self.functional_targeting = functional_targeting or {
            "state": "unobserved", "scope": "legacy_or_unreported_pool", "targets": []
        }


#: Registry rows one generation offers the author (decision HX L-13: keep 40).
#: The ONE value: the repository used to default to 50 while the pipeline
#: passed 40 (UA-8), so a caller that omitted the limit got a different pool.
#: `pool_for` takes no default; the pipeline's default is this constant.
REGISTRY_POOL_LIMIT = 40


@runtime_checkable
class ExerciseRepo(Protocol):
    async def pool_for(
        self,
        *,
        specialties: list[str],
        condition_keywords: list[str],
        body_regions: list[str] | None = None,
        functional_targets: list[str] | None = None,
        limit: int,
    ) -> list[RegistryExercise]: ...

    async def vocabulary(self) -> RegistryVocabulary: ...

    async def get(self, *, exercise_id: str) -> RegistryExercise | None: ...

# ──────────────────────────────────────────────────────────────────────────
# Embeddings (registry retrieval)
# ──────────────────────────────────────────────────────────────────────────

#: Why an embedding request was made. Recorded on every physical request
#: (models/retrieval_embedding_call.py). Neither is a generation call: the
#: three logical calls (assess, author, verify) and the job's physical-call cap
#: are untouched by them.
REGISTRY_EMBEDDING_PURPOSE = "registry_embedding"
QUERY_EMBEDDING_PURPOSE = "query_embedding"
EMBEDDING_PURPOSES = frozenset({REGISTRY_EMBEDDING_PURPOSE, QUERY_EMBEDDING_PURPOSE})


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Turns texts into vectors. One instance embeds with ONE model.

    `model` names the vector space: vectors from different models are never
    compared (the store keys every row by it). `purpose` is one of
    EMBEDDING_PURPOSES and is recorded with the physical request.
    """

    model: str

    async def embed(self, texts: list[str], *, purpose: str) -> list[list[float]]: ...


# ──────────────────────────────────────────────────────────────────────────
# Drug oracle
# ──────────────────────────────────────────────────────────────────────────


# ──────────────────────────────────────────────────────────────────────────
# LLM provider
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LLMRequest:
    system: list[dict[str, Any]]  # cache-controlled blocks
    user_message: str
    tool_schema: dict[str, Any]
    tool_name: str
    max_output_tokens: int = 8192
    # No temperature/seed field (LM-12): the Responses adapter sends neither and
    # the Responses API has no seed, so such a field only promised a control
    # the engine does not have.
    # `force_tool` is gone (ledger HX A F5 / H3 §5 / FA H2): no adapter read
    # it; the only adapter always binds the strict json_schema.
    # Per-request extended-thinking effort ("low" | "medium" | "high"), chosen by
    # the use case from case complexity so simple cases run fast and complex
    # multi-morbid cases keep reasoning depth. None → the provider's configured
    # default (budget-derived tier).
    thinking_effort: str | None = None
    # Per-request wall-clock deadline (seconds) for THIS provider call. None → the
    # provider's configured default (PLAN_V2_PROVIDER_TIMEOUT_SECONDS). The use
    # case sets a SHORT grace on the thinking/auto-tool call so a slow or stalled
    # extended-thinking generation is cut over early to a fast forced-tool call,
    # and the full provider timeout on the forced-tool recovery. Enforced by the
    # provider via asyncio.wait_for.
    deadline_s: float | None = None
    # Provider-agnostic adaptive route. OpenAI maps economy/balanced/frontier to
    # Luna/Terra/Sol; non-OpenAI fallbacks keep their configured model while
    # honoring the same reasoning effort and schema contract.
    routing_tier: str | None = None
    # PHI-free stage/complexity labels for routing telemetry and audit. They are
    # decisions already made by the application profile, never inferred from raw
    # prompt length inside a provider adapter.
    generation_stage: str | None = None
    complexity_class: str | None = None
    # PHI-free reason for THIS request beyond its stage (e.g. the rejected
    # claim paths a repair addresses). Recorded on the call ledger row.
    call_reason: str | None = None
    # Technical attempts inside this same semantic operation. Specialized
    # source-quote correction permits exactly one dispatch, not nested retries.
    technical_attempt_limit: int = 2  # the first attempt plus one retry (C2)
    # How many items the answer covers (claims to verify, paths to repair).
    # Operational only, never part of checkpoint identity (prompt_sha hashes
    # system, user message, schema and tool): it lets the provider project a
    # Standard-tier duration and pay for Fast only when the deadline needs it
    # (application/service_tier_policy.py).
    answer_items: int | None = None
    # Operational only; never part of semantic checkpoint identity. A resumed
    # worker supplies a fresh bounded lease to the same durable request.
    job_deadline_monotonic: float | None = None
    # The generation's one product deadline (dispatch_budget), on the same
    # clock. Operational only; every call's deadline_s is cut to what remains.
    generation_deadline_monotonic: float | None = None
    # Routing only, never sent to the model and never part of checkpoint
    # identity: the stable part of a request schema whose wire form carries
    # per-request enums (the verifier's claim paths and source ids). The
    # provider's prompt-cache routing key hashes this instead of the wire
    # schema, so requests whose instructions are byte-identical share a key.
    cache_routing_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class LLMResponse:
    tool_input: dict[str, Any]  # parsed tool_use input — the structured plan
    raw_text: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    latency_ms: int
    model: str
    estimated_cost_usd: float
    # Did the model run OUT OF OUTPUT WINDOW mid-reply?
    #
    # Both providers always knew this (Anthropic stop_reason="max_tokens",
    # OpenAI finish_reason="length") and both LOGGED it and dropped it, so a
    # truncated plan reached the use case as an ordinary malformed tool_input.
    # The retry then re-issued the SAME max_output_tokens and truncated again --
    # an identical retry that could never succeed. Carrying it here is what makes
    # the retry adaptive instead of a loop.
    #
    # Defaults keep every existing constructor call (and test double) valid; a
    # provider that cannot report it degrades to "not truncated", which is the
    # pre-existing behaviour rather than a false alarm.
    truncated: bool = False
    stop_reason: str = ""
    # Provider leg that actually returned this response. Model names are not a
    # reliable substitute when the fallback chain crosses providers.
    provider: str = ""
    # Set when a per-call deadline blowout was recovered by retrying once on
    # the next reasoning tier down (v1.1 bounded repair). Carries the ORIGINAL
    # model so provenance shows the substitution; None on a first-try answer.
    tier_downgraded_from: str | None = None
    # HOW MUCH OF THE WINDOW THE MODEL SPENT THINKING.
    #
    # The provider ceiling is REASONING-INCLUSIVE: hidden deliberation and the
    # visible answer share it. `openai_provider` computes this value and passed
    # it to a `logger.info` line ONLY -- it never reached LLMResponse, so the
    # spend ledger, stage_usage, the job record and every test were blind to the
    # one quantity that actually exhausts the ceiling.
    #
    # That blindness is why several successive builds sized the wrong number.
    # Measured on this system's own shapes: a 12-claim verification batch needs
    # ~2.5k output tokens in English and ~4.1k in Russian against a 32768
    # ceiling -- eight times the headroom -- while production reported that
    # ceiling exhausted. The answer was never the problem, and nothing said so.
    #
    # Carried here so every request STATES its own reasoning consumption and it
    # can be asserted on rather than rediscovered. 0 from a provider that does
    # not report it, which is the pre-existing behaviour, not a false zero.
    reasoning_tokens: int = 0
    # A durable completed response reused within this exact job. No provider
    # request or additional charge occurred during this execution attempt.
    replayed: bool = False
    # Already consumed by this logical operation, including durable replay.
    # Specialized Call1 quote/query completion shares this allowance.
    technical_recovery_attempts: int = 0
    # The call-ledger row of the dispatch that produced this answer (stamped by
    # RecordingLLMProvider), so a refusal marks that exact row, not the stage's latest.
    physical_call_id: int | None = None
    # Operator-only observation of this physical invocation; absent on legacy/replay.
    provider_observation: dict[str, Any] | None = None
    # The digest (failure_policy.schema_digest) of the tool schema the server
    # already validated this answer against, set by CandidateRecoveryProvider
    # after its schema check; empty when no server-side check ran. The pipeline
    # passes the result down instead of validating the same answer again
    # (HX F-G14).
    contract_checked: str = ""


# ──────────────────────────────────────────────────────────────────────────
# Evidence retrieval (V4 hybrid layer)
#
# When the internal registry does not cover a condition, the use case retrieves
# real, graded evidence from PubMed (directly, or from a local cache of earlier
# PubMed answers) to GROUND the generated plan. Every article carries a real PMID + URL;
# no fabricated citations. Sources are stored internally for audit and are NEVER
# surfaced to the doctor or patient — they are a quality/safety mechanism only.
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class EvidenceArticle:
    """A single piece of retrieved external evidence. Decoupled from any concrete
    retriever (PubMed ArticleResult, vector chunk, ...) so the application layer
    never depends on infrastructure. `pmid` and `url` are guaranteed real by the
    retriever; they are validated again before the plan is saved (hard PMID gate)."""

    pmid: str
    title: str
    journal: str
    year: str
    url: str
    # Evidence quality signals used to rank/grade grounding strength.
    is_systematic_review: bool = False
    is_rct: bool = False
    is_meta_analysis: bool = False
    is_guideline: bool = False
    source: str = "pubmed"  # which source produced it (pubmed | evidence_cache | ...)
    passage: str = ""
    # WHY this article was retrieved, matching EvidenceQuery.domain. Evidence is
    # fetched per domain and merged into one pack before being cut to the prompt
    # cap; without this the cut is domain-blind, and exercise rehabilitation —
    # far richer in systematic reviews than drug-exercise interaction work —
    # takes every slot. Empty on rows cached before this field existed.
    domain: str = ""
    # Stable machine-facing evidence-need ids that caused this article to be
    # retrieved.  One PMID can answer several needs, so this is a tuple rather
    # than a single tag.  These ids survive flattening/deduplication and let the
    # prompt cap preserve coverage for every requested clinical question.
    query_ids: tuple[str, ...] = ()
    publication_types: tuple[str, ...] = ()
    # Observation of the local retraction registry, never a claim that a
    # current worldwide retraction search ran. Legacy cache rows are unknown.
    retraction_status: str = "unknown"


@dataclass(frozen=True)
class EvidenceQuery:
    """What to retrieve evidence for. `domain` lets one retriever serve every plan
    element — exercises now; drugs / interactions / supplements / diet next — each
    mapping to the right query construction inside the adapter."""

    condition: str
    domain: str = "exercise"  # exercise | drug_interaction | supplement | diet
    icd10_code: str | None = None
    max_results: int = 10
    # The patient's medications, for the drug domain only. A separate field
    # because the previous route folded them into `condition` as
    # "<condition> (amlodipine, metformin)" — and normalise_condition strips
    # bracketed content, so every drug name was deleted before the query was
    # built. The live query read "(total knee replacement) AND (drug
    # interaction)" with no drug named anywhere in it.
    drugs: tuple[str, ...] = ()
    # The candidate assessor authors a complete evidence question. These fields
    # must survive the application boundary; a domain label is not a substitute
    # for its intervention, population or rehabilitation phase.
    query_id: str = ""
    intervention: str = ""
    population: str = ""
    rehabilitation_phase: str = ""
    status: str = ""
    reason: str = ""
    origin_ids: tuple[str, ...] = ()
    # The librarian's form of the same question (see _EVIDENCE_QUERY_ITEM):
    # searched only when the full question returns nothing.
    search_condition: str = ""
    search_intervention: str = ""
    # Which publication filter the source applies (B2B, SPEC-SOURCES):
    # "systematic_recent" (SR/RCT/MA/guideline, last 10 years) for every
    # question but the adverse-event, interaction and medication-precaution
    # safety domains, which search every publication type with no date window.
    publication_scope: str = "systematic_recent"
    # The safety domain this question grounds, when it is one (safety_domains).
    safety_domain: str = ""


@runtime_checkable
class EvidenceRetriever(Protocol):
    async def retrieve(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        """Return graded external evidence for the query, or an empty list if none
        found. MUST NOT fabricate: every returned article has a real PMID + URL.
        Implementations may read a local cache before the source and raise
        when the source fails (not when it finds nothing) so the caller can
        fail closed."""


@runtime_checkable
class DrugLabelSource(Protocol):
    """A medicine's regulatory label sections as citable evidence (B2B, SPEC-SOURCES).

    `articles_for` returns one EvidenceArticle per label section, cited by the
    label's set id and version, for the drugs Call 1 named; [] when none is
    found or the source fails (a failure is recorded, never an outage)."""

    async def articles_for(self, drugs: list[str]) -> list[EvidenceArticle]: ...

    async def lookup(self, drugs: list[str]) -> DrugLabelLookup: ...


@dataclass(frozen=True)
class DrugLabelLookup:
    """One label operation's articles and completed, operation-local receipts.

    Audit rows travel with the answer; consumers must not slice a shared
    mutable source log across concurrent awaits. This is retrieval provenance,
    not a statement that a passage was selected for the final evidence pack.
    """

    articles: tuple[EvidenceArticle, ...] = ()
    audit: tuple[dict[str, Any], ...] = ()


class DrugLabelLookupCancelled(CancelledError):
    """Cancellation propagates with receipts for dispatches already attempted."""

    def __init__(self, audit: tuple[dict[str, Any], ...]) -> None:
        super().__init__()
        self.audit = audit


@runtime_checkable
class LLMProvider(Protocol):
    async def call_with_tool(self, req: LLMRequest) -> LLMResponse: ...


# ──────────────────────────────────────────────────────────────────────────
# Job persistence
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    status: str
    progress_step: str
    result: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    created_at: str
    started_at: str | None
    completed_at: str | None
    # Immutable UTC submission deadline; retries cannot renew it.
    generation_deadline_at: str | None = None
    # The generation strategy the job ran under (generation_strategy.py);
    # None on rows written before v1225 and read as three_stage.
    generation_strategy: str | None = None
    # Internal body-snapshot version for conditional GET; not serialized.
    updated_at: datetime | None = None
    # Self-stated condition. A pre-terminal job that reports "stuck" is a job
    # nothing is running -- previously indistinguishable from one mid-generation,
    # so the only way to find it was to wait and notice.
    # Operator-facing technical cause chain; None on success. See the column note.
    error_detail: str | None = None
    # transient | validation | clinical | data. Distinguishes a clinical hold
    # from a technical failure, which the canonical spec requires never be
    # conflated. None on success and for an unclassified code.
    failure_class: str | None = None
    liveness: str = "unknown"
    worker_id: str | None = None
    heartbeat_age_seconds: float | None = None
    attempt_count: int = 0
    # WHERE this run spent its time and money, keyed by generation stage
    # (RC-46). PHI-free: stage names, call counts, tokens, milliseconds and
    # dollars. Reported on every terminal status -- including failures, which
    # are precisely the runs whose cost profile was previously impossible to
    # obtain without reading container logs.
    stage_usage: dict[str, dict[str, float]] | None = None
    # The language the PLAN BODY is written in, resolved at submission from the
    # patient's own language. It is not the reader's interface language and the
    # two are routinely different: a clinician reading the Cyrillic interface
    # reviews a plan written in Uzbek Latin for the patient. Reporting it is
    # what lets a screen say so instead of silently mixing scripts.
    output_language: str | None = None
    # How many times a clinician has edited the generated plan, and whether the
    # generator's own draft is still on record to compare against.
    edit_count: int = 0
    has_original_result: bool = False
    # The assigned patient this job was for, from the row. The route returns
    # it so a run that produced no plan can go back to the case input for the
    # same patient. Production 2026-09-05: the route read it before the record
    # carried it, and every job detail read was a 500 for 24 minutes.
    patient_id: int | None = None
    episode_status: str | None = None
    # WHAT THE RUN CAN SAY ABOUT ITSELF WITHOUT AN OUTCOME: the stage it
    # reached, the stages it started, their elapsed milliseconds, the failure
    # code and stage, and which attempt this was. Written on every ending that
    # produces no plan -- a failure and, since 2026-09-07, a clinical pause.
    # PHI-free: names, milliseconds, codes and counts.
    self_report: dict[str, Any] | None = None
    # POST /jobs/{id}/retry calls this job has already had (C5), so the record
    # stops calling a failure retryable once they are spent.
    manual_retries_used: int = 0
    # The latest manual retry's call floor: the current episode's calls are the
    # ledger rows above it (C2). None before any retry.
    call_floor: int | None = None
    # Internal admission projection; checkpoints never leave the backend.
    retry_minimum_calls: int = 3
    retry_confirmed_after_uncertainty: bool = False
    retry_blocked_by_uncertainty: bool = False
    physical_calls_recorded: int = 0
    dispatch_recovery: dict[str, Any] | None = None
    # Internal aggregate floors for read-only ledger reconciliation. Never
    # returned as operator billing data in the doctor-facing API.
    usage_totals: dict[str, Any] | None = None
    # What the run reached, persisted with the result (v1218,
    # application/generation_outcome): completed_four_language |
    # draft_incomplete | stopped_technical; None while not settled.
    outcome: str | None = None


@dataclass(frozen=True)
class JobListItem:
    """Light row for the doctor's pending-plans inbox (lost-plan recovery)."""

    job_id: str
    patient_id: int | None
    status: str
    created_at: str
    verdict: str | None
    escalation_level: str | None
    plan_id: int | None
    progress_step: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    outcome: str | None = None


@runtime_checkable
class JobRepo(Protocol):
    async def create(
        self,
        *,
        doctor_id: int,
        clinic_id: int,
        request_payload: dict[str, Any],
        request_hash: str,
    ) -> JobRecord: ...

    async def get(self, *, job_id: str, doctor_id: int, clinic_id: int) -> JobRecord | None: ...

    async def list_for_doctor(
        self,
        *,
        doctor_id: int,
        clinic_id: int,
        status: str | None = None,
        patient_id: int | None = None,
        verdict: str | None = None,
        limit: int = 50,
        offset: int = 0,
        before_created_at: datetime | None = None,
        before_job_id: str | None = None,
    ) -> tuple[list[JobListItem], int, tuple[datetime, str] | None]: ...

    async def mark_running(
        self, *, job_id: str, step: str | None = None, worker_id: str | None = None
    ) -> bool:
        """Atomically claim a queued job. Returns True only if THIS caller got it.
        `step=None` leaves the step the requeue wrote."""
        ...

    async def heartbeat(self, *, job_id: str, worker_id: str | None = None) -> bool:
        """Publish liveness. Returns False when this worker no longer owns the job."""
        ...

    async def update_progress(
        self, *, job_id: str, step: str, preceding_stopped: bool = False
    ) -> bool: ...

    # Returns True when THIS worker's fenced write persisted the result;
    # False when the row was no longer its running job (audit H2).
    # `evidence_ledger` is the plan's signed audit row; it commits in the same
    # transaction as the success, or not at all.
    async def mark_succeeded(
        self, *, job_id: str, result: dict[str, Any], evidence_ledger: Any | None = None
    ) -> bool: ...

    async def mark_failed(
        self,
        *,
        job_id: str,
        code: str,
        message: str,
        detail: str | None = None,
        failure_trace: dict[str, Any] | None = None,
    ) -> bool: ...

    async def mark_needs_clinician_input(
        self,
        *,
        job_id: str,
        assessment: dict[str, Any],
        self_report: dict[str, Any] | None = None,
    ) -> None: ...

    async def record_usage(self, *, job_id: str, totals: dict[str, Any]) -> None:
        """Persist complete generation-level usage on every terminal path."""
        ...

    async def cancel(self, *, job_id: str, doctor_id: int, clinic_id: int) -> bool: ...

    async def claim_for_approval(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        expected_edit_count: int | None = None,
    ) -> bool:
        """Atomically transition succeeded -> approving. Returns True only for
        the single caller that won the claim; concurrent approvers get False."""
        ...

    async def release_approval_claim(self, *, job_id: str, doctor_id: int, clinic_id: int) -> None:
        """Revert approving -> succeeded when the post-claim write fails, so the
        doctor can retry instead of being stuck in a transient state."""
        ...

    async def mark_approved(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        plan_id: int,
    ) -> None: ...

    async def mark_rejected(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        rejection_reason: str | None,
    ) -> None: ...

    async def update_result(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        result: dict[str, Any],
        expected_edit_count: int | None = None,
        counts_as_edit: bool = True,
    ) -> int:
        """Replace result_json with edited content. Returns the revision.

        `counts_as_edit=False` writes without moving the revision: the approval
        recording the doctor's own review decisions into the plan they just
        reviewed is the record OF that review, not a change TO it.
        """


# ──────────────────────────────────────────────────────────────────────────
# Cooldown guard (prevent retry storm after failures)
# ──────────────────────────────────────────────────────────────────────────


# ──────────────────────────────────────────────────────────────────────────
# Use case result
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class GenerationOutcome:
    plan: GeneratedPlan
    llm_input_tokens: int
    llm_output_tokens: int
    llm_cache_read_tokens: int
    llm_latency_ms: int
    estimated_cost_usd: float
    ai_suggested_exercise_count: int
    safety_meta: dict[str, Any] | None = None
    # The artifact the pipeline signed, persisted once in the job result's
    # server-owned `__meta` (§8.3). Its unkeyed signature proves the stored
    # artifact is intact; it does not prove the approved body came from it, since
    # a doctor edit or the Uzbek-Latin letter pass changes the body afterwards.
    artifact: dict[str, Any] | None = None
    llm_model: str = ""
    llm_provider: str = ""
    # §22.11 provenance: when a per-call deadline blowout was recovered by a
    # bounded tier downgrade, the ORIGINAL model is recorded so the stored
    # result names the substitution. None on a first-try answer.
    tier_downgraded_from: str | None = None
    # ── Verdict + escalation (read by the worker for status + the Tier-1 push) ──
    # `verdict`/`is_actionable` mirror the plan's triage tag.
    # `requires_doctor_review` is ALWAYS True — every AI plan is doctor-reviewed
    # before a patient sees it (invariant #1). It is NEVER an auto-deliver flag.
    # `escalation_level` is the content-driven signal ("routine" | "escalated")
    # that drives the critical "review now" push; `escalation_reasons` names why.
    verdict: str = "proceed"
    is_actionable: bool = True
    requires_doctor_review: bool = True
    escalation_level: str = "routine"
    # Structured, PHI-free, language-agnostic: [{"code": str, "count": int|None,
    # "total": int|None}]. The frontend renders each code via its own i18n table
    # (trilingual); the worker push maps codes to a short label. Never prose.
    escalation_reasons: list[dict[str, Any]] = field(default_factory=list)
    # Self-declared segmented-generation condition. Carried on the OUTCOME, not
    # on the use-case instance: the worker builds __meta from the outcome alone,
    # so a use-case attribute is a write nothing can ever read. That was the
    # actual bug — `_last_segmentation` had 3 writes and 0 readers, which made
    # `__meta.segmentation` permanently absent and therefore made "did
    # segmentation run?" unanswerable from a job result, whatever the flag said.
    segmentation: dict[str, Any] | None = None
    # PHI-free routing evidence: no patient text or diagnosis is persisted here.
    routing_meta: dict[str, Any] | None = None


# ──────────────────────────────────────────────────────────────────────────
# Plan writer (Stage K — approve copies job result_json into rehab_plans tree)
# ──────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PlanWriteResult:
    plan_id: int
    patient_id: int
    phase_count: int
    exercise_count: int
    medication_count: int
    daily_task_count: int
    # The language code ACTUALLY written to rehab_plans.output_language. Echoed
    # by the approve endpoint so a caller can assert persisted == resolved
    # without database access. This is the exact hop where "uz-cyrl" was
    # silently truncated to "uz-cy" for months, invisible over HTTP.
    output_language: str = ""


@runtime_checkable
class PlanWriter(Protocol):
    async def write_approved_plan(
        self,
        *,
        job_id: str,
        doctor_id: int,
        clinic_id: int,
        result_json: dict[str, Any],
        approved_by_id: int,
    ) -> PlanWriteResult:
        """Atomic copy: result_json -> rehab_plans + rehab_phases +
        plan_exercises + medication_schedules + plan_visibility_rules +
        daily_tasks (phase 1)."""

    async def mark_delivered(
        self,
        *,
        plan_id: int,
        clinic_id: int,
        doctor_id: int,
    ) -> tuple[int, bool]:
        """Publish gate (Design 1). Supersede the prior current plan, activate
        this plan's meds, generate phase-1 daily_tasks, set status='delivered'
        + is_current_version=true + delivered_at, write the delivery
        confirmation + an APPROVE DoctorSignoff. Returns (patient_id,
        is_revision) where is_revision is True when a prior current plan was
        superseded (vs a first delivery)."""

    async def get_plan_ownership(
        self,
        *,
        plan_id: int,
        clinic_id: int,
    ) -> tuple[int | None, str] | tuple[int | None, str, int, datetime | None] | None:
        """Return ownership/status and, when available, patient/delivery time.
        does not exist in the clinic. Used by the use case to separate authz
        (owner mismatch) from deliverability (status)."""

    async def block_drug_titles(
        self,
        *,
        plan_id: int,
        clinic_id: int,
    ) -> list[str]:
        """Return Block-severity drug-interaction titles from the delivered
        plan body (rehab_plans.ai_raw_response.drug_interactions). Empty list
        when none. Used to push a patient-facing safety warning on delivery."""


__all__ = [
    "ExerciseRepo",
    "GenerationOutcome",
    "JobListItem",
    "JobRecord",
    "JobRepo",
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "PatientRepo",
    "PlanWriteResult",
    "PlanWriter",
    "RegistryExercise",
]
