"""How much model to spend on this patient, decided from what the case contains.

Every request the candidate issues states its own tier, effort, output ceiling
and deadline. None is left to a provider default: a stage that does not state
them runs on whatever the configuration happens to hold, at whatever effort,
with whatever deadline, and is invisible in per-stage accounting — which is
exactly how one live stage ended up on the database-default model with a 660 s
deadline that nothing had chosen.

WHAT DRIVES THE DECISION. Only counts, and only counts of things the model
itself reported or the server measured: how long the case is, how many
medications, comorbidities and contraindications the assessment found, how
many contradictions and missing facts it flagged, how many acute findings are
unresolved, how much of the registry covered it, and how many claims the
artifact carries. There is no diagnosis here, no drug, no
threshold on a vital sign, no disease name. A clinician reading this file
should find nothing of theirs in it — what those counts MEAN clinically lives
in the versioned policy bundle, and the judgement lives in the model.

WHAT MORE TOKENS CANNOT BUY. A case missing safety-critical information does
not get a bigger budget; it gets a HOLD and a reconciliation request. Spending
more on an incomplete case buys a more confident answer to a question that
cannot be answered yet. `hold_rather_than_spend` names that explicitly so no
caller can drift into treating scarcity of information as scarcity of context.
"""

from __future__ import annotations

from collections.abc import Mapping

import math
from dataclasses import dataclass
from typing import Any, Mapping

# Tiers and efforts, weakest first. Ordering is what lets a decision be
# described as "at least this much" without a table of special cases.
TIERS: tuple[str, ...] = ("economy", "balanced", "frontier")
EFFORTS: tuple[str, ...] = ("low", "medium", "high")

@dataclass(frozen=True)
class Budget:
    """What one request may consume, and why."""

    routing_tier: str
    thinking_effort: str
    max_output_tokens: int
    deadline_s: int
    drivers: tuple[str, ...]

    def as_log_fields(self) -> str:
        return (
            f"tier={self.routing_tier} effort={self.thinking_effort} "
            f"cap={self.max_output_tokens} deadline={self.deadline_s} "
            f"drivers={list(self.drivers)}"
        )


def blocking_missing_facts(quality: Mapping[str, Any] | None) -> list[str]:
    """The absences the assessor says block safe planning.

    New assessments name them in `blocking_missing_facts`; an assessment that
    predates the field (replay fixtures, older recordings) is read the old way,
    where every listed absence blocked. The production wire schema requires the
    field, so the fallback never applies to a live run.
    """
    quality = dict(quality or {})
    if "blocking_missing_facts" in quality:
        return [
            str(item) for item in (quality.get("blocking_missing_facts") or []) if str(item).strip()
        ]
    return [
        str(item) for item in (quality.get("missing_required_facts") or []) if str(item).strip()
    ]


def normalise_data_quality(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """An assessment from a provider or fixture that predates
    `blocking_missing_facts` is read the old way - every listed absence blocked
    - by writing that list in before the schema is graded, so a legacy shape is
    a legacy meaning, never a schema violation. A live strict-schema provider
    always supplies the field and is returned unchanged."""
    quality = assessment.get("data_quality")
    if not isinstance(quality, dict) or "blocking_missing_facts" in quality:
        return dict(assessment)
    fixed = dict(quality)
    fixed["blocking_missing_facts"] = list(quality.get("missing_required_facts") or [])
    return {**assessment, "data_quality": fixed}


def disclosed_missing_facts(quality: Mapping[str, Any] | None) -> list[str]:
    """Absences the plan discloses as unknown without holding the case."""
    quality = dict(quality or {})
    blocking = set(blocking_missing_facts(quality))
    return [
        str(item)
        for item in (quality.get("missing_required_facts") or [])
        if str(item).strip() and str(item) not in blocking
    ]


@dataclass(frozen=True)
class CaseSignal:
    """What the case turned out to contain, counted.

    Built from the assessment the model returned, so it describes THIS patient
    rather than a guess made from length before anything was read.
    """

    # EVERY FIELD HERE HAS A READER AND A WRITER (ledger C3-7 / OM-85). Three
    # did not: `fact_count` and `domain_count` were counted and read by
    # nothing (a comment said the domain count was "kept in the signal and
    # reported"; nothing reported it), and `evidence_conflict_count` drove an
    # "evidence_conflict" driver that nothing ever set. A count the budget
    # does not read is not a budget input.
    case_words: int = 0
    medication_count: int = 0
    comorbidity_count: int = 0
    contraindication_count: int = 0
    contradiction_count: int = 0
    missing_required_count: int = 0
    unresolved_acute_count: int = 0
    # None means NOT YET KNOWN. Zero means the catalog was searched and held
    # nothing, which is a real driver; conflating the two made every case
    # look like a registry gap before the catalog had been consulted.
    registry_coverage: int | None = None
    claim_count: int = 0

    @classmethod
    def from_assessment(
        cls,
        assessment: Mapping[str, Any],
        *,
        case_words: int,
        registry_coverage: int | None = None,
    ) -> "CaseSignal":
        from .safety_review import is_active_acute_finding

        # WHAT THE CASE CONTAINS, COUNTED ONCE (LM-3). A fact the first call
        # itself read as negated ("no anticoagulation") is not something the
        # case contains, and the same fact extracted twice is one fact: p141
        # had six negated alerts and was given the "contraindications"
        # driver. The reading is the model's own `presence`, never a keyword.
        contained: dict[tuple[str, str, str], Mapping[str, Any]] = {}
        for index, fact in enumerate(assessment.get("facts") or []):
            if not isinstance(fact, Mapping) or str(fact.get("presence") or "").lower() == "negated":
                continue
            value = " ".join(str(fact.get("value") or "").split()).casefold()
            # Only a stated value can be a duplicate of another; a fact with
            # no value is not evidence that two facts are the same.
            key = (
                str(fact.get("category") or ""),
                str(fact.get("field") or "").strip().casefold(),
                value or f"\x00{index}",
            )
            contained.setdefault(key, fact)
        facts = list(contained.values())
        quality = assessment.get("data_quality") or {}
        acute = [row for row in assessment.get("acute_findings") or [] if isinstance(row, Mapping)]
        return cls(
            case_words=case_words,
            medication_count=sum(
                1 for fact in facts if fact.get("category") == "medication"
            ),
            comorbidity_count=sum(
                1 for fact in facts if fact.get("category") == "comorbidity"
            ),
            contraindication_count=sum(
                1 for fact in facts if fact.get("category") == "alert"
            ),
            contradiction_count=len(quality.get("contradictions") or []),
            missing_required_count=len(blocking_missing_facts(quality)),
            # C3-6: currency, not certainty alone. A NEGATED or historical
            # finding marked UNCERTAIN counted, and a PRESENT current one did
            # not (140ceb02, the one genuine current acute case, had no acute
            # driver). The same reading safety_review uses for the review state.
            unresolved_acute_count=sum(1 for finding in acute if is_active_acute_finding(finding)),
            registry_coverage=registry_coverage,
        )

    @property
    def complexity_drivers(self) -> tuple[str, ...]:
        """Which counts are actually elevated, named so a log can show them."""
        drivers: list[str] = []
        if self.case_words >= 1000:
            drivers.append("long_case")
        if self.case_words >= 3000:
            drivers.append("very_long_case")
        if self.medication_count >= 5:
            drivers.append("polypharmacy")
        if self.comorbidity_count >= 3:
            drivers.append("multimorbidity")
        if self.contraindication_count:
            drivers.append("contraindications")
        # No driver counts layer 1's evidence-query domains: a model writes five
        # to nine free-text labels for any case (twelve production and staging
        # jobs, 2026-09-06), so such a driver was elevated on every patient and
        # bought the raised effort everywhere. The number of labels a model
        # chose is not a property of the patient.
        if self.contradiction_count:
            drivers.append("data_conflict")
        if self.unresolved_acute_count:
            drivers.append("acute_uncertainty")
        if self.registry_coverage == 0:
            drivers.append("registry_gap")
        if self.claim_count >= 120:
            drivers.append("large_artifact")
        return tuple(drivers)

    @property
    def complexity_class(self) -> str:
        """simple | moderate | complex, from how many drivers are elevated."""
        count = len(self.complexity_drivers)
        if count == 0:
            return "simple"
        if count <= 2:
            return "moderate"
        return "complex"


def hold_rather_than_spend(signal: CaseSignal) -> str | None:
    """When the answer is reconciliation, not a larger budget.

    Missing safety-critical information and an unresolved acute signal are both
    absences of fact. No amount of context supplies them, and buying more only
    makes the resulting answer more confident. Both belong to the doctor.
    """
    if signal.missing_required_count:
        return f"{signal.missing_required_count} required fact(s) missing: reconcile, do not spend"
    if signal.unresolved_acute_count:
        return (
            f"{signal.unresolved_acute_count} acute finding(s) unresolved: "
            "resolve with the clinician, do not spend"
        )
    return None


# Per-stage starting points. Reading, judging and repairing are cheap; only
# authoring writes patient-language prose at length, so only authoring starts
# with a large ceiling. Verification's answer is verdicts and ids, which do not
# grow with the script — a lesson the incumbent paid for by scaling it and
# producing 55k-token single calls.
# The deadline field of these starting points is 0 and is never read: a call's
# deadline is what remains of its attempt (stage_deadline), never a per-stage
# constant (decision D-1).
_BASE: dict[str, Budget] = {
    # MEASURED, NOT ASSUMED. 4096 was set without measurement and 42 of 45
    # runs across both environments emitted more than it: median 6 938, p90
    # 9 589, max 33 052. A ceiling nothing respects is not a ceiling — it only
    # bites when the provider truncates, and then the one bounded retry raises
    # it by 35% (`recovery_request`), to 5 530, which is still below the MEDIAN.
    # That is why layer 1 dies of `technical_recovery_exhausted` instead of
    # recovering: production job fc5e230b, 2026-09-07, two physical calls,
    # 217 s, 33 052 output tokens, no plan.
    #
    # 12288 covers the measured p90 with headroom, and the retry escalates from
    # it to ~16.6k, above every successful run observed.
    # MEASURED 2026-10-17 (claude-sonnet-5-5, the stored en set-2 request replayed): at low
    # the assessment read 15 facts, 6 of 9 current medicines and left 17 of 28 numeric
    # sentences unquoted (Fable, FABLE-C23-AUDIT item 5); at medium 53 facts, 9 of 9,
    # 2 unquoted, 93 s; at high 62 facts, 0 unquoted, 180 s. Medium is the base; the
    # deadline bound (effort_within_deadline, PLAN_V2_ANTHROPIC_ASSESS_SECONDS_*) serves
    # the highest effort the stage's seconds fund and records the cap - a 240 s budget
    # funds low only (assess gets ~87 s); a 300 s budget funds medium.
    "assess_patient_context": Budget("economy", "medium", 12288, 0, ()),
    # MEASURED, like the stage above it. 10240 is the ENGLISH base — the number
    # the language ratios multiply — and 13 of 18 English runs emitted more than
    # it: median 11 280, p90 14 249, max 14 591. Across all four languages the
    # p90 is 16 257 and the max 17 447, so every language was authoring at or
    # over its own limit, and Uzbek Cyrillic (median 15 192 against an effective
    # 15 770) was running with 4% of room.
    #
    # 16384 covers the English p90 with headroom; the ratios then give Russian
    # 21 955, Uzbek 23 101 and Uzbek Cyrillic 25 231, all clear of the observed
    # maximum. This buys ROOM, not deliberation: the tier and effort are
    # untouched.
    "author_grounded_rehabilitation_plan": Budget("balanced", "medium", 16384, 0, ()),
    # The experiment's one request writes the assessment AND the plan: AUTHOR's cap
    # plus ASSESS's, scaled by language like AUTHOR (generation_strategy.py).
    "author_complete_plan_single_request": Budget("balanced", "medium", 16384 + 12288, 0, ()),
    # MEASURED, like the two above. Both sat at 4096 while verification has
    # written 7 886 VISIBLE tokens and the repair 3 996 — one at nearly double
    # its ceiling, the other at 97.6% of it. Surfaced by the wire-budget
    # invariant rather than by a failure, which is the point of having it.
    # The wire cap leaves 13 312 for verification and 19 968 for the repair once
    # their measured reasoning is reserved, so both fit with real headroom.
    "verify_complete_artifact": Budget("balanced", "medium", 10240, 0, ()),
    "repair_rejected_artifact_paths": Budget("balanced", "medium", 8192, 0, ()),
}

# What a longer script costs in OUTPUT, measured on this system's own cases
# rather than on its exercise names. The name ratio (about 1.7 to 2.25) is a
# property of short noun phrases and was applied to clinical prose, where the
# measured ratio is materially smaller.
_LANGUAGE_OUTPUT_RATIO: dict[str, float] = {
    "en": 1.00,
    "ru": 1.34,
    "uz": 1.41,
    "uz-cyrl": 1.54,
    "uz-Latn": 1.41,
    "uz-Cyrl": 1.54,
}

# MEASURED ASSESS TIME BY INPUT LANGUAGE (2026-10-17, staging, the stored set-2 ASSESS
# requests of ledger rows 1843 en / 1842 ru / 1845 uz / 1844 uz-Cyrl replayed once each at
# effort medium with the same schema-guided request shape, max_tokens 40,260; host logs
# /srv/myrehab/tmp/claude-assess-probe2.log and claude-assess-probe-{ru,uz,uz-cyrl}.log):
# en 93.0 s (18,304 out), ru 122.8 s (22,707), uz 122.7 s (22,738), uz-Cyrl 138.0 s (25,288).
# The ratio bounds the assessment's effort against its deadline; the output ceiling is not
# language-scaled for Layer 1 (see _PROSE_STAGES).
_ASSESS_TIME_RATIO = {"ru": 1.32, "uz": 1.32, "uz-Cyrl": 1.48, "uz-cyrl": 1.48}

# Only stages whose visible output is patient-language prose scale with the
# script. A verdict list does not get longer in Cyrillic.
_PROSE_STAGES = {
    # Layer 1 is NOT here any more, by measurement. Staging ledger 2026-09-29,
    # 198 completed Luna assessments: largest total output en 11,318, uz 10,073,
    # uz-cyrl 9,189, ru 8,185 - English, the ratio's base, is the LARGEST; its
    # output is mostly codes and ids, not prose. Scaling it gave Uzbek 17,595
    # and Uzbek Cyrillic 18,923 visible tokens (25-27k on the wire), and every
    # one of the 7 truncated assessments was a runaway that spent that whole
    # ceiling (27,676-63,355 tokens, 74 s on job a23c2c3f) before a retry that
    # took 10 s. The English base, 12,288 visible, is 1.55x the largest
    # completed output in any language.
    "author_grounded_rehabilitation_plan",
    "repair_rejected_artifact_paths",
}


def _step(values: tuple[str, ...], current: str, by: int) -> str:
    index = values.index(current) if current in values else 0
    return values[max(0, min(len(values) - 1, index + by))]


# THE DEADLINE OF A CALL IS WHAT REMAINS OF ITS ATTEMPT (decision D-1).
#
# This used to be a per-stage, per-language constant: the slowest completed call
# measured in September (assess 139 s, author up to 252 s, verify up to 99 s)
# times 1.4, times 1.25 for the opening stage or a complex case, capped at
# 450 / 1.25. Each constant was computed on its own, so a normal case's three
# calls summed to 613-716 s before anything cut them, and the worker sized its
# job watchdog from the same sum (706-778 s). Only dispatch_budget's one clock
# kept a run inside the promise, and nothing stated it. The ledger of 2026-10-04
# measures today's calls an order of magnitude below those constants (assess max
# 28.6 s, author 80.3 s, verify 36.3 s; dispatch_budget.STAGE_RESERVE_SECONDS),
# which is why the deadline is no longer a measurement of the past but a share
# of the time this attempt has left.
#
# One function, called by every stage: the remaining seconds of the attempt,
# less what the mandatory stages after this one are guaranteed
# (dispatch_budget.stage_seconds_available). dispatch_budget.bind_to_generation_deadline
# applies the same arithmetic again at every dispatch (the technical retry and
# the rate-limit wait included), so the two cannot drift apart.
def stage_deadline(stage: str, *, remaining_s: float | None = None) -> int:
    """The deadline of one `stage` call when `remaining_s` seconds of the attempt
    are left (None: a fresh attempt, the whole configured deadline). Never more
    than remains; 0 when nothing is left for this stage."""
    from app.features.plan_generation.application.dispatch_budget import (
        GENERATION_FINALIZATION_RESERVE_SECONDS,
        generation_deadline_seconds,
        stage_seconds_available,
    )

    if remaining_s is None:
        remaining_s = generation_deadline_seconds() - GENERATION_FINALIZATION_RESERVE_SECONDS
    return max(0, int(stage_seconds_available(stage, float(remaining_s))))


def effort_within_deadline(
    effort: str,
    deadline_s: float,
    seconds_by_effort: Mapping[str, float],
    *,
    headroom: float = 1.25,
) -> tuple[str, str | None]:
    """The highest effort, at or below `effort`, whose MEASURED whole-call seconds
    times `headroom` fit `deadline_s`; and the reason when that is not `effort`.

    Measured 2026-10-17 (staging, claude-opus-5-5, adaptive thinking, one stored
    author request replayed): high 377 s, medium 251 s, low 81 s, while the
    author's deadline was 189-264 s - 8 of 8 author calls timed out before
    their first answer token across two runs. An effort the deadline cannot
    fund is not deliberation, it is a paid timeout. When even the lowest
    measured effort does not fit, the lowest is served and the reason says so:
    the deadline stop that follows is then visible as a budget fact, never as
    a vendor stall.
    """
    if not seconds_by_effort:
        return effort, None
    start = EFFORTS.index(effort) if effort in EFFORTS else len(EFFORTS) - 1
    for level in reversed(EFFORTS[: start + 1]):
        seconds = seconds_by_effort.get(level)
        if seconds is None or float(seconds) * float(headroom) <= float(deadline_s):
            return (level, None) if level == effort else (level, f"effort_capped_by_deadline:{effort}->{level}")
    lowest = EFFORTS[0]
    return lowest, f"effort_unfunded_by_deadline:{effort}->{lowest}"


def budget_for(
    stage: str,
    signal: CaseSignal,
    *,
    language: str = "en",
    remaining_job_seconds: float | None = None,
    author_model_fixed: bool = False,
    effort_seconds: Mapping[str, float] | None = None,
    effort_headroom: float = 1.25,
) -> Budget:
    """The budget this stage gets for this case, and the reasons it got it.

    Effort is the complexity lever, and it moves before the model tier does.
    A stronger model that emits three times the tokens for the same stage is
    how the incumbent turned its hardest cases into its most expensive
    failures; raising deliberation first is cheaper and was never tried.
    """
    base = _BASE.get(stage) or Budget("balanced", "medium", 4096, 0, ())
    drivers = signal.complexity_drivers
    complexity = signal.complexity_class

    effort = base.thinking_effort
    tier = base.routing_tier
    ceiling = base.max_output_tokens

    # THE COMPLEXITY LEVERS MOVE AUTHORING ONLY. The step used to apply to
    # every stage, so a moderate case verified, repaired and rechecked at
    # "high": measured over 48 h on staging (2026-09-29), high vs medium
    # means were verify 45.4 s vs 25.2 s, repair 15.6 s vs 8.4 s, recheck
    # 21.5 s vs 11.6 s, and job dbc44320 spent 210 s where the checking
    # stages at base effort project to about 146 s. A verifier's job is to
    # withhold, and more deliberation did not withhold better; assess is
    # sized by its own deadline multiplier and keeps its base effort too.
    if complexity == "moderate":
        if stage == "author_grounded_rehabilitation_plan":
            effort = _step(EFFORTS, effort, 1)
    elif complexity == "complex":
        # Only AUTHORING earns a stronger model, and only for a genuinely
        # complex case. Checking never rises above balanced: a verifier's job
        # is to withhold, and a model that writes more does not withhold better.
        if stage == "author_grounded_rehabilitation_plan" and author_model_fixed:
            # A FIXED AUTHOR MODEL IGNORES THE TIER (LM-4). The provider pins the
            # authoring model (OPENAI_REHAB_AUTHOR_MODEL), so a tier step bought
            # nothing and a complex case authored at base effort while a moderate
            # one got the step up (staging, W7: 806 vs 3,379 median reasoning
            # tokens). The complex lever is then the same effort step.
            effort = _step(EFFORTS, effort, 1)
        elif stage == "author_grounded_rehabilitation_plan":
            # ONE LEVER, NOT TWO. Authoring used to step effort AND tier for a
            # complex case: frontier at "high". Measured on production
            # 2026-09-05 (jobs cedd73ec, 80cd759c): 207 s and 269 s for the
            # authoring call alone, 7.0k and 8.4k of its 21k output tokens
            # spent on reasoning, USD 0.56 each — 64% of a 5-6 minute
            # generation the owner called far too long. The stronger model is
            # the complexity answer for authoring; it keeps the base effort.
            tier = _step(TIERS, tier, 1)

    if "long_case" in drivers:
        ceiling = int(ceiling * 1.5)
    if "very_long_case" in drivers:
        ceiling = int(ceiling * 2.0)
    if "large_artifact" in drivers and stage == "verify_complete_artifact":
        ceiling = int(ceiling * 1.5)

    if stage in _PROSE_STAGES:
        ceiling = int(ceiling * _LANGUAGE_OUTPUT_RATIO.get(language, 1.0))

    # THE DEADLINE IS WHAT REMAINS OF THIS ATTEMPT, less what the mandatory
    # stages after this one are guaranteed (stage_deadline, decision D-1). It
    # was a per-language measured constant; see the note above stage_deadline.
    deadline = stage_deadline(stage, remaining_s=remaining_job_seconds)

    # THE EFFORT MUST FIT THE DEADLINE (measured per vendor and model; see
    # effort_within_deadline). The complexity lever above raises effort; this
    # bound lowers it to what the remaining clock can fund, and says so.
    if effort_seconds:
        # The measured seconds are English; the other languages take longer. Prose
        # stages scale by the output ratio the ceilings use; the assessment by its
        # MEASURED time ratio (not the prose ratio: Fable, FABLE-C34-PRE-AUDIT F1).
        if stage == "assess_patient_context":
            ratio = _ASSESS_TIME_RATIO.get(language, 1.0)
        else:
            ratio = _LANGUAGE_OUTPUT_RATIO.get(language, 1.0) if stage in _PROSE_STAGES else 1.0
        scaled = {level: seconds * ratio for level, seconds in effort_seconds.items()}
        effort, capped = effort_within_deadline(effort, deadline, scaled, headroom=effort_headroom)
        if capped:
            drivers = (*tuple(drivers), capped)

    return Budget(
        routing_tier=tier,
        thinking_effort=effort,
        max_output_tokens=ceiling,
        deadline_s=deadline,
        drivers=drivers or ("none",),
    )


def opening_signal(case_words: int, structured: Mapping[str, Any] | None = None) -> CaseSignal:
    """What is known BEFORE the case has been read.

    Only the first call faces this. It gets length and whatever structured
    counts the record already carries — never a guess about clinical content.
    """
    structured = structured or {}
    return CaseSignal(
        case_words=case_words,
        medication_count=int(structured.get("medication_count") or 0),
        comorbidity_count=int(structured.get("comorbidity_count") or 0),
        contraindication_count=int(structured.get("contraindication_count") or 0),
        contradiction_count=int(structured.get("unresolved_contradictions") or 0),
        missing_required_count=int(structured.get("missing_critical_information") or 0),
    )
