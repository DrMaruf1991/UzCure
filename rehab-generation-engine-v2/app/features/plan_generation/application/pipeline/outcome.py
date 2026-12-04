"""Run accounting: the stage-call ledger, the candidate outcome, the layer-call
failure and when an optional call may be abandoned.

Moved from candidate_pipeline.py unchanged; candidate_pipeline re-exports the names
other modules import from it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGES
from app.features.plan_generation.application.llm_functions import LLMFunction
from app.features.plan_generation.application.clinical_hold import ClinicalHoldDetail
from app.features.plan_generation.policy import failure_policy as fp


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
    # S1: localization per presented locale (start/end relative to the
    # presentation start, UTC start, seconds, chunks, final state). The
    # presentation calls run inside the `bind_demonstrations` boundary, so
    # without this a slow locale could not be named from durable data.
    localization_timeline: list[dict[str, Any]] = field(default_factory=list)
    # Dispatches that never returned a usable response. They cost wall time
    # and sometimes tokens, and they are not StageCalls, so every account
    # built from `calls` was blind to them.
    aborted_attempts: list[dict[str, Any]] = field(default_factory=list)
    # What layer 1 asked the exercise catalogue for, and which rows it
    # offered. This pair decides every exercise the plan can contain.
    registry_targeting: dict[str, Any] = field(default_factory=dict)
    registry_pool_ids: list[str] = field(default_factory=list)
    # In-memory exact snapshots for deterministic presentation binding; not a
    # second registry query and not a new authored clinical source.
    presentation_registry_rows: list[Any] = field(default_factory=list, repr=False)
    # THE FOUR PRESENTATIONS COME FROM THE THREE CALLS (owner, 2026-10-09). An
    # English-master run asks the author for each English text in four
    # languages and the verifier for each translation's clinical equivalence;
    # the server derives the presentations from these with no further request.
    # {English: {locale: text}} and {English: {locale: confirmed}}.
    presentation_master: bool = False
    presentation_texts: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)
    presentation_fidelity: dict[str, dict[str, bool]] = field(default_factory=dict, repr=False)
    presentation_numeric_evidence: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    presentation_issues: list[dict[str, str]] = field(default_factory=list, repr=False)
    # English texts the verifier returned no fidelity judgement for (F3).
    presentation_fidelity_unjudged: list[str] = field(default_factory=list, repr=False)
    # The stage whose paid call reached the provider and failed. Under the
    # three-call contract it is never repeated: the job ends with this cause.
    paid_call_failed: str | None = None
    # Each case source's language as ASSESS read it, with the server's observed
    # script, length and digest (case_language.py). Signed into the artifact.
    case_input: dict[str, Any] = field(default_factory=dict)
    calls: list[StageCall] = field(default_factory=list)
    logical_stages: tuple[str, ...] = ()
    # The C3 progress steps this attempt reported, in order (the dial's own
    # names). How far the attempt got decides whether a job bound it met was
    # spent behind an earlier hold (doctor_draft.held_cause).
    reached_steps: list[str] = field(default_factory=list)
    routing_reasons: dict[str, str] = field(default_factory=dict)
    evidence_need_routing: list[dict[str, Any]] = field(default_factory=list)
    # External evidence that could not be read (application/evidence_gaps):
    # one row per (question, source, reason), each clinician-acknowledged.
    evidence_gaps: list[dict[str, Any]] = field(default_factory=list)
    # B2B: one row per safety domain (relevance, deciding ids, reason, the
    # searched question). Case-derived text: privacy-handled like the routing.
    safety_domain_audit: list[dict[str, Any]] = field(default_factory=list)
    # The patient's own medicines as this run handled them (case_medicines.py):
    # per current medication fact, where the plan addresses it and whether its
    # regulatory label was asked for; per pair, how it was assessed. Signed into
    # the artifact and shown to the doctor (routes.DOCTOR_REVIEW_RECORDS).
    medication_review: dict[str, Any] = field(default_factory=dict)
    # NEED-1: every documented current problem fact against the needs that cite
    # it and the delivered plan (application/need_closure). Ids and states only.
    need_closure: dict[str, Any] = field(default_factory=dict)
    # The sex each supplied source states, compared by the server (patient_sex, D1).
    patient_sex_by_source: dict[str, Any] = field(default_factory=dict)
    # PH: each need grounded in a current function, with the first phase and
    # day it is scheduled (application/phase_baseline). Ids and numbers only.
    current_function_schedule: list[dict[str, Any]] = field(default_factory=list)
    # CON: each case-wide restriction with the delivered binding alert that
    # carries it, or not_bound (application/case_restrictions). Ids only.
    case_restrictions: list[dict[str, Any]] = field(default_factory=list)
    evidence_pack_size: int = 0
    evidence_retrievals: int = 0
    registry_offered: int = 0
    model_authored_exercises: list[str] = field(default_factory=list)
    withheld_paths: list[str] = field(default_factory=list)
    # Author sentences withheld while the plan item at that path was delivered
    # on its own verdict (ledger DB-3): not content, so not in withheld_paths.
    withheld_statement_paths: list[str] = field(default_factory=list)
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
    # A request measured too large for the model before it was sent: the
    # stage and the numbers, so the doctor is told which part did not fit
    # (decision OM-81; NEVER-FAIL d27). None when nothing overflowed.
    context_overflow: dict[str, Any] | None = None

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
        if stage == "verify_complete_artifact" or stage in PRESENTATION_STAGES:
            # Likewise the presentations' own wall-clock key spans their aborted calls.
            continue
        key = f"llm:aborted:{stage}"
        out[key] = round(out.get(key, 0.0) + int(attempt.get("latency_ms") or 0) / 1000, 3)
    out.pop("unattributed", None)
    out["unattributed"] = round(max(0.0, float(wall_seconds or 0.0) - sum(out.values())), 3)
    return out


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
# worker. Every other technical failure of those calls - a timeout, the
# generation deadline, a provider outage, a malformed answer, and a dispatch
# whose outcome is unknown - means only that nothing was repaired or verified,
# and the rejected or repaired paths are withheld.
#
# An unresolved dispatch is NOT surfaced for an optional call (HX R5-04, L-33):
# a worker that died after sending the repair left its checkpoint pending, every
# resume met the same unresolved checkpoint, and the plan assess, author and
# verify had already produced was forfeited (old engine: DISPATCH_UNRESOLVED;
# never-fail: an endless wait). The unknown call is never re-sent; its answer,
# if one was billed, is not needed to deliver the plan with those paths withheld.
_NEVER_ABANDONED = frozenset({fp.FailureKind.JOB_BUDGET_BOUNDARY})


def optional_call_may_be_abandoned(exc: LayerCallFailed) -> bool:
    if getattr(exc.__cause__, "code", None) == "VERIFICATION_CAPACITY_EXCEEDED":
        return False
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
