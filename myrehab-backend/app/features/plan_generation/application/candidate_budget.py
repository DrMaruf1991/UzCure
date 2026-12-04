"""How much model to spend on this patient, decided from what the case contains.

Every request the candidate issues states its own tier, effort, output ceiling
and deadline. None is left to a provider default: a stage that does not state
them runs on whatever the configuration happens to hold, at whatever effort,
with whatever deadline, and is invisible in per-stage accounting — which is
exactly how one live stage ended up on the database-default model with a 660 s
deadline that nothing had chosen.

WHAT DRIVES THE DECISION. Only counts, and only counts of things the model
itself reported or the server measured: how long the case is, how many facts,
medications, comorbidities, contraindications and rehabilitation domains the
assessment found, how many contradictions and missing facts it flagged, how
many acute findings are unresolved, how much of the registry covered it, and
how many claims the artifact carries. There is no diagnosis here, no drug, no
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

import math
from dataclasses import dataclass
from typing import Any, Mapping

# Tiers and efforts, weakest first. Ordering is what lets a decision be
# described as "at least this much" without a table of special cases.
TIERS: tuple[str, ...] = ("economy", "balanced", "frontier")
EFFORTS: tuple[str, ...] = ("low", "medium", "high")

# No single call may run longer than this. A stage that cannot fit is refused
# before it is issued rather than being killed by the job watchdog with nothing
# to show for the spend.
#
# RAISED FROM 300 BY MEASUREMENT, not by preference. The slowest authoring call
# that has ever SUCCEEDED took 252 s (staging 732d9dcc, Uzbek Cyrillic); with the
# headroom below that stage needs 353 s, and the bounded retry needs 1.25x that
# again or `candidate_recovery` refuses it. 300 could not hold either number,
# which is why three Uzbek-Cyrillic generations died PROVIDER_TIMEOUT with zero
# output tokens on 2026-09-07 while English runs beside them succeeded.
MAX_CALL_DEADLINE_S = 450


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

    case_words: int = 0
    fact_count: int = 0
    medication_count: int = 0
    comorbidity_count: int = 0
    contraindication_count: int = 0
    domain_count: int = 0
    contradiction_count: int = 0
    missing_required_count: int = 0
    unresolved_acute_count: int = 0
    evidence_conflict_count: int = 0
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
        facts = list(assessment.get("facts") or [])
        quality = assessment.get("data_quality") or {}
        acute = list(assessment.get("acute_findings") or [])
        queries = list(assessment.get("evidence_queries") or [])
        return cls(
            case_words=case_words,
            fact_count=len(facts),
            medication_count=sum(
                1 for fact in facts if fact.get("category") == "medication"
            ),
            comorbidity_count=sum(
                1 for fact in facts if fact.get("category") == "comorbidity"
            ),
            contraindication_count=sum(
                1 for fact in facts if fact.get("category") == "alert"
            ),
            domain_count=len({str(query.get("domain") or "") for query in queries if query}),
            contradiction_count=len(quality.get("contradictions") or []),
            missing_required_count=len(blocking_missing_facts(quality)),
            unresolved_acute_count=sum(
                1
                for finding in acute
                if str(finding.get("state") or "") in {"UNCERTAIN", "CONTRADICTED"}
            ),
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
        # `domain_count` counts the distinct free-text labels layer 1 gave its
        # own evidence queries, and a model writes five to nine of them for any
        # case: measured on twelve production and staging jobs (2026-09-06),
        # this driver was elevated on every one, which made every patient at
        # least "moderate" and bought the raised reasoning effort for both the
        # author and the verifier. The number of labels a model chose is not a
        # property of the patient. The counts that are — case length,
        # medications, comorbidities, contraindications, contradictions,
        # unresolved acute findings, evidence conflicts, registry coverage and
        # artifact size — are all still drivers below and above. The count is
        # kept in the signal and reported, so this can be re-decided against
        # evidence rather than from memory.
        if self.contradiction_count:
            drivers.append("data_conflict")
        if self.unresolved_acute_count:
            drivers.append("acute_uncertainty")
        if self.evidence_conflict_count:
            drivers.append("evidence_conflict")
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
    "assess_patient_context": Budget("economy", "low", 12288, 120, ()),
    "plan_evidence_queries": Budget("economy", "low", 2048, 90, ()),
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
    "author_grounded_rehabilitation_plan": Budget("balanced", "medium", 16384, 240, ()),
    # MEASURED, like the two above. Both sat at 4096 while verification has
    # written 7 886 VISIBLE tokens and the repair 3 996 — one at nearly double
    # its ceiling, the other at 97.6% of it. Surfaced by the wire-budget
    # invariant rather than by a failure, which is the point of having it.
    # The wire cap leaves 13 312 for verification and 19 968 for the repair once
    # their measured reasoning is reserved, so both fit with real headroom.
    "verify_complete_artifact": Budget("balanced", "medium", 10240, 180, ()),
    "repair_rejected_artifact_paths": Budget("balanced", "medium", 8192, 180, ()),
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


# HOW LONG THIS STAGE ACTUALLY TAKES, IN THIS LANGUAGE. Seconds, the slowest
# single COMPLETED call, from 207 stage rows across production (059e3007) and
# staging (4048f16) on 2026-09-06/07. Each cell is (seconds, how many calls).
#
# MEASURED THE ONLY WAY THAT IS UNAMBIGUOUS. A stage row whose `aborted_calls`
# is non-zero carries the aborted attempt's seconds inside its own `latency_ms`
# with no way to split them — production job f450ac90 reads `calls 1,
# physical_calls 2, aborted_calls 1, latency 282 493 ms`, one abort and one
# success in a single number. Six such rows are EXCLUDED rather than divided,
# because dividing them invents a measurement. My first pass did divide them,
# and produced an assess maximum of 216 s and a verify maximum of 161 s that
# nothing had ever taken.
#
# THIS REPLACES DIVIDING A TOKEN CEILING BY A TOKEN RATE, which described
# nothing the provider ever saw. `openai_provider._responses_total_output_budget`
# returns `min(visible * 2, _WIRE_OUTPUT_CAP)`, so every stage asking for 12,288
# or more sends the SAME 24,576-token request: a ceiling of 12,288 and a ceiling
# of 56,770 are one envelope. Five rounds of raising and cutting that ceiling
# could not move the provider's request by a single token, and every deadline
# computed from it was arithmetic on a fiction.
#
# Latency is measured directly, per language, which is also why English must not
# be made to wait on Uzbek Cyrillic's clock: English authoring has never taken
# more than 174 s and Cyrillic has reached 252 s.
_MEASURED_STAGE_SECONDS: dict[str, dict[str, tuple[int, int]]] = {
    # THE ONE STAGE THAT CANNOT EARN MORE LATER, so it is given its worst case
    # rather than its window. Layer 1 decides the complexity class, so it runs
    # before its own drivers exist and can never be classified complex itself.
    # The clean window here maxes at 51-94 s, but eight of its first attempts
    # have aborted at exactly 120 003-120 005 ms and a retry then succeeded at
    # 138.5 s. That 138.5 s is real work by this stage on this system, it is not
    # attributed to a language, and it is the number this row holds.
    "assess_patient_context": {
        "en": (139, 26),
        "ru": (139, 11),
        "uz": (139, 10),
        "uz-cyrl": (139, 15),
    },
    "author_grounded_rehabilitation_plan": {
        "en": (174, 24),
        "ru": (208, 10),
        "uz": (189, 13),
        "uz-cyrl": (252, 12),
    },
    "verify_complete_artifact": {
        "en": (89, 24),
        "ru": (99, 10),
        "uz": (89, 13),
        "uz-cyrl": (85, 12),
    },
    # THIN IN TWO LANGUAGES, AND TREATED AS THIN. The repair fires on a minority
    # of runs. Below ENOUGH_SAMPLES a measurement may only RAISE the configured
    # deadline, never cut it, so Uzbek and Uzbek Cyrillic keep the configured
    # 180 s while English and Russian, with 13 and 6 calls, are sized from what
    # they have actually done.
    "repair_rejected_artifact_paths": {
        "en": (56, 13),
        "ru": (55, 6),
        "uz": (59, 4),
        "uz-cyrl": (63, 4),
    },
}

# How many calls a cell needs before it is allowed to SHORTEN a configured
# deadline. Raising one is always allowed: a single call that took longer than
# the budget is proof the budget is too small, while a handful that were quick
# is not proof the next one will be.
ENOUGH_SAMPLES = 8

# What the slowest observed call is multiplied by. A deadline equal to the
# measured maximum fails every run that reaches it: staging 732d9dcc succeeded at
# 252 s against a 240 s budget only because it started before the clamp landed,
# and the three runs after it did not. 1.4 puts every observed call inside its
# budget with room for one slower than any yet seen, and still leaves the
# bounded retry its 1.25x inside MAX_CALL_DEADLINE_S.
LATENCY_HEADROOM = 1.4

# BCP-47 spellings the API and the patient record both use, folded to the keys
# the measurement was taken under. An unknown language gets the slowest column,
# never the fastest: a language nobody has measured is not evidence of speed.
_LANGUAGE_KEYS: dict[str, str] = {
    "en": "en",
    "ru": "ru",
    "uz": "uz",
    "uz-Latn": "uz",
    "uz-latn": "uz",
    "uz-cyrl": "uz-cyrl",
    "uz-Cyrl": "uz-cyrl",
}
SLOWEST_LANGUAGE_KEY = "uz-cyrl"


def language_key(language: str) -> str:
    """The column this language was measured under."""
    return _LANGUAGE_KEYS.get(language, SLOWEST_LANGUAGE_KEY)


def measured_stage_seconds(stage: str, language: str) -> tuple[int, int]:
    """The slowest this stage has been observed to take in this language, and
    how many calls that is from. `(0, 0)` when the stage has no measurement."""
    row = _MEASURED_STAGE_SECONDS.get(stage)
    if not row:
        return (0, 0)
    return row.get(language_key(language)) or max(row.values())


# What `recovery_request` multiplies a timed-out call's deadline by on its one
# retry. A first attempt must stay strictly below MAX / this, or the escalation
# is empty and `candidate_recovery` refuses the retry — which turns a single
# provider hang into a failed generation.
#
# REPRODUCED FROM THE DEPLOYED CODE, not read: under build 0f49f6e a `long_case`
# Uzbek-Cyrillic assessment was given the whole 300 s cap, so 300 * 1.25 was
# still 300. Staging job 6fdb9151 is the result — one attempt, 300 s, zero
# tokens, run failed.
RECOVERY_DEADLINE_MULTIPLIER = 1.25


# A complex case, and the opening stage, may legitimately run longer.
COMPLEX_CASE_MULTIPLIER = 1.25


def stage_deadline(
    stage: str,
    language: str,
    *,
    complex_case: bool = False,
    configured: int | None = None,
) -> int:
    """THE ONLY PLACE A CALL DEADLINE IS COMPUTED.

    It was computed in two places with different arithmetic — here from a token
    ceiling, and in the worker's lease as `deadline * 1.5` — so the lease and the
    calls it had to cover disagreed by construction. One function, called by
    both, is what stops them drifting apart again.

    THE OPENING STAGE GETS ITS WORST CASE, because it is the only stage that
    cannot earn one later: layer 1 decides the complexity class, so it runs
    before its own drivers exist and can never be classified complex itself.
    Eight of its first attempts aborted at exactly 120 003-120 005 ms and the
    retry then succeeded at 85.8 s, 98.0 s and 138.5 s.
    """
    base = _BASE.get(stage) or Budget("balanced", "medium", 4096, 180, ())
    floor = base.deadline_s if configured is None else configured
    seconds, samples = measured_stage_seconds(stage, language)
    deadline = math.ceil(seconds * LATENCY_HEADROOM) if seconds else floor
    if samples < ENOUGH_SAMPLES:
        # Thin evidence may RAISE a configured deadline and never cut it. The
        # headroom is applied to the measurement, not to the configured value:
        # feeding 180 s through 1.4x would invent a 252 s budget out of a number
        # nobody measured.
        deadline = max(deadline, floor)
    if complex_case or stage == "assess_patient_context":
        deadline = math.ceil(deadline * COMPLEX_CASE_MULTIPLIER)
    # A FIRST ATTEMPT LEAVES THE RECOVERY SOMEWHERE TO GO. `candidate_recovery`
    # refuses a retry whose deadline cannot exceed the attempt that just timed
    # out — "a timeout with no larger effective budget cannot be repaired by
    # buying the same transport again", which is right. Giving a first attempt
    # the whole cap is what makes the escalation empty, and staging job 6fdb9151
    # is what that costs: one attempt, 300 s, zero tokens, run failed.
    return min(deadline, int(MAX_CALL_DEADLINE_S / RECOVERY_DEADLINE_MULTIPLIER))


def budget_for(
    stage: str,
    signal: CaseSignal,
    *,
    language: str = "en",
    remaining_job_seconds: float | None = None,
) -> Budget:
    """The budget this stage gets for this case, and the reasons it got it.

    Effort is the complexity lever, and it moves before the model tier does.
    A stronger model that emits three times the tokens for the same stage is
    how the incumbent turned its hardest cases into its most expensive
    failures; raising deliberation first is cheaper and was never tried.
    """
    base = _BASE.get(stage) or Budget("balanced", "medium", 4096, 180, ())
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
        if stage == "author_grounded_rehabilitation_plan":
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

    # THE DEADLINE COMES FROM HOW LONG THIS STAGE HAS ACTUALLY TAKEN IN THIS
    # LANGUAGE, not from a token ceiling divided by a token rate.
    #
    # THE DEFECT THAT COST THREE GENERATIONS. Uzbek-Cyrillic authoring's slowest
    # SUCCESSFUL call is 252 s (staging 732d9dcc); every authoring call was given
    # 240. English had 27% of room under that number, Russian 13%, Uzbek 21%, and
    # Cyrillic had less than none — its measured maximum is ABOVE its own budget.
    # A plan of ordinary length in that script therefore times out on schedule,
    # which is exactly what staging jobs 2c1ae9d7 and 4606d4d4 recorded: two
    # attempts, 540 s of the doctor's time, zero output tokens, no plan.
    #
    # WHY NO AMOUNT OF TOKEN TUNING COULD HAVE FOUND IT. The ceiling above never
    # reaches the provider once it passes 12,288:
    # `_responses_total_output_budget` returns `min(visible * 2, 24576)`, so a
    # stage asking for 12,288 and a stage asking for 56,770 send the identical
    # request. The ceiling still does its own job — it is what the provider is
    # asked for below that bound, and no measured call has ever been truncated by
    # it — but it cannot tell anyone how long a call will run.
    deadline = stage_deadline(stage, language, complex_case=complexity == "complex")
    if remaining_job_seconds is not None:
        deadline = max(1, min(deadline, int(remaining_job_seconds)))

    return Budget(
        routing_tier=tier,
        thinking_effort=effort,
        max_output_tokens=ceiling,
        deadline_s=deadline,
        drivers=drivers or ("none",),
    )


def worst_case_stage_deadline(stage: str, signal: "CaseSignal", language: str = "") -> int:
    """The longest this stage may legitimately run for THIS case.

    The lease a job is given is decided before layer 1 has read the case, from
    length alone; layer 1 may then classify the case complex, which lengthens
    every later stage deadline. Sizing the lease from the opening signal made a
    complex case hand its lease back in the middle of work that was going
    perfectly well (four jobs on 2026-09-06, 273-316 s between created_at and
    started_at, each gap equal to the first attempt's own latencies).

    IT IS THE SAME FUNCTION THE CALL ITSELF USES, with the complex class
    assumed. It used to be `budget_for(...).deadline_s * 1.5` — a second piece of
    deadline arithmetic that had to be kept in step with the first by hand, and
    was not: with a measured deadline it reserved 1.5x a number that already
    carried its own headroom, and the lease outgrew the job ceiling that bounds
    it.
    """
    return stage_deadline(stage, language, complex_case=True)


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
