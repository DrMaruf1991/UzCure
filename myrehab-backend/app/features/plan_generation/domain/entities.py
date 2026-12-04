"""Domain entities for plan generation.

Pure data + invariants. No SQLAlchemy, no FastAPI, no Anthropic SDK.
All medical content originates from the LLM — these structures only enforce shape,
not clinical correctness (that is the doctor's role at approval time).

Internal-only fields (prefixed `_` or otherwise non-public):
  Exercise.exercise_id, Exercise.ai_suggested      — stripped from API response
  DrugInteraction.source                            — "deterministic" | "ai_extension"
                                                      stripped from API response
to_api_dict() helpers strip these fields recursively.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ──────────────────────────────────────────────────────────────────────────
# Language
# ──────────────────────────────────────────────────────────────────────────


class PlanLanguage(str, Enum):
    EN = "en"
    RU = "ru"
    UZ = "uz"  # Uzbek — Latin script
    UZ_CYRILLIC = "uz-cyrl"  # Uzbek — Cyrillic script (Ўзбекча, кирилл алифбоси)

    @classmethod
    def _aliases(cls) -> dict[str, "PlanLanguage"]:
        """Every spelling this system has ever been handed, folded to lower case.

        One table, because it was previously two: the API declared its own
        literal list of accepted tags, which included ``uz-cyrl`` but not the
        BCP 47 ``uz-Cyrl`` that browsers and the frontend actually send. Every
        Uzbek-Cyrillic doctor got a 422 on submit over a single capital letter.
        """
        return {
            **{k: cls.EN for k in ("en", "english", "eng", "en-us", "en-gb")},
            **{k: cls.RU for k in ("ru", "russian", "rus", "ru-ru")},
            # Uzbek Cyrillic is listed before Latin Uzbek in intent: a tag that
            # names the script must never fall through to the Latin default.
            **{
                k: cls.UZ_CYRILLIC
                for k in (
                    "uz-cyrl",
                    "uz_cyrl",
                    "uz-cyrl-uz",
                    "uzc",
                    "uzbek_cyrillic",
                    "uzbek-cyrillic",
                    "uzbek cyrillic",
                    "kiril",
                    "kirill",
                    "cyrillic",
                )
            },
            **{
                k: cls.UZ
                for k in (
                    "uz",
                    "uzbek",
                    "uzb",
                    "o'zbek",
                    "ozbek",
                    "uz-latn",
                    "uz-latn-uz",
                    "uz-uz",
                )
            },
        }

    @classmethod
    def match(cls, value: str | None) -> "PlanLanguage | None":
        """The language this tag names, or None when it names none.

        Strict on purpose. `from_str` has to stay lenient for values already
        sitting in the database, but an API request is a live claim about what
        a clinician reads: a typo there must surface as an error, not quietly
        become an Uzbek plan nobody asked for.
        """
        if not value or not value.strip():
            return None
        return cls._aliases().get(value.strip().lower())

    @classmethod
    def from_str(cls, value: str | None) -> "PlanLanguage":
        """The language this tag names, defaulting to Uzbek.

        Lenient by necessity — it reads stored values, where an unrecognised
        tag must still yield a usable plan rather than an exception.
        """
        if not value:
            return cls.UZ
        return cls.match(value) or cls.UZ

    @property
    def display_name(self) -> str:
        return {
            self.EN: "English",
            self.RU: "Russian",
            self.UZ: "Uzbek",
            self.UZ_CYRILLIC: "Uzbek (Cyrillic)",
        }[self]


# ──────────────────────────────────────────────────────────────────────────
# Input — command object (use case argument)
# ──────────────────────────────────────────────────────────────────────────


class GeneratePlanCommand(BaseModel):
    """Validated, immutable input for the use case. Built from API DTO."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    doctor_id: int = Field(ge=1)
    clinic_id: int = Field(ge=1)
    patient_id: int | None = None
    patient_gender: Literal["male", "female"] | None = None
    is_pregnant: bool | None = None
    case_history_text: str = Field(min_length=20)
    document_id: int | None = Field(default=None, strict=True, gt=0)
    document_ids: list[int] = Field(default_factory=list)
    output_language: PlanLanguage = PlanLanguage.UZ
    # Provenance of `output_language`, set by the API resolver. Behaviourally
    # inert — nothing branches on these — but they are what lets the finished
    # job STATE its own language decision instead of silently presenting the
    # end result as if it were the request. See api/routes.LanguageResolution.
    output_language_requested: str | None = None
    output_language_source: Literal["request", "patient", "default"] = "default"
    # What the DOCTOR reads. abstention_reason is addressed to them, so it is
    # written in this language rather than the patient's. None means the client
    # did not say, and the plan language is used as before.
    clinician_language: str | None = None
    clinician_override: bool = False
    planning_timeframe: Literal["current", "historical_discharge"] | None = None
    planning_context_as_of: str | None = None
    clinical_context_update: str | None = None
    context_resolution_parent_job_id: str | None = None
    # Server-created, encrypted inside the durable job payload. The public
    # generation DTO does not accept this field from a client.
    patient_context_snapshot: dict[str, Any] | None = None
    # `<source_id>#<line>` keys the doctor accepted to generate without
    # (domain/patient_label_ambiguity.py); the same name as the public request
    # field, so every request field is a command field. Admission verifies they
    # are exactly the detected lines; the worker re-checks them before the first
    # provider request.
    withhold_ambiguous_label_lines: list[str] = Field(default_factory=list)
    # Keys of lines the doctor confirmed hold no name or identifier; sent as
    # written. Same binding and re-check as the withheld keys.
    release_ambiguous_label_lines: list[str] = Field(default_factory=list)

    @field_validator("document_ids", mode="before")
    @classmethod
    def _valid_document_ids(cls, value):
        from .source_documents import attached_document_ids

        if not isinstance(value, list):
            raise ValueError("document_ids must be a list of positive integers")
        attached_document_ids(document_ids=value)
        return value

    @field_validator("case_history_text")
    @classmethod
    def _strip(cls, v: str) -> str:
        stripped = v.strip()
        if len(stripped) < 20:
            raise ValueError("case_history_text must be at least 20 chars after strip")
        return v

    @model_validator(mode="after")
    def _context_resolution_is_complete(self) -> "GeneratePlanCommand":
        fields = (
            self.planning_timeframe,
            self.planning_context_as_of,
            self.clinical_context_update,
            self.context_resolution_parent_job_id,
        )
        if not any(value is not None for value in fields):
            return self
        if not all(value is not None for value in fields):
            raise ValueError("clinical context resolution fields must be supplied together")
        try:
            date.fromisoformat(str(self.planning_context_as_of))
        except ValueError as exc:
            raise ValueError("planning_context_as_of must be an ISO date") from exc
        if len(str(self.clinical_context_update).strip()) < 20:
            raise ValueError("clinical_context_update must contain at least 20 characters")
        return self


# ──────────────────────────────────────────────────────────────────────────
# Output — final plan structure (matches API contract verbatim)
# ──────────────────────────────────────────────────────────────────────────


class _LLMOutputModel(BaseModel):
    """Base for every model the LLM POPULATES. Treats `null` as "no value".

    THE DEFECT THIS REMOVES
    -----------------------
    Measured live 2026-07-27, deepseek-chat, 8 of 30 segmented generations:

        schema_validation: phases.0.exercises.0.weight_bearing: Input should be
        a valid string | phases.0.exercises.0.intensity: ... | laterality: ...

    Those fields are declared `str = ""`, so an explicit `null` is a hard
    validation error — and the whole plan then abandons the fast segmented path
    for the monolithic one, costing ~5x the wall-clock for the same plan.

    THE CONTRACT INVITED IT. The tool schema documents these fields as
    "Omit/empty when not applicable", and `null` is the most natural way a model
    expresses that. Worse, the SAME exercise object declares `rest_seconds` as
    `["integer","null"]` — so the schema tells the model null is acceptable for
    one field and rejects it for its neighbours. That inconsistency is ours, not
    the model's.

    NOT A DEEPSEEK PATCH. Measured across production: gpt-5.5 0/17, opus 0/5,
    gemini 0/1 — but 23 fields across 6 models carry the same trap, and only 3
    had ever been hit. Fixing the 3 observed ones would leave 20 loaded. Any
    model can emit null for any of them on any case.

    SEMANTICS: a null for a NON-REQUIRED field is dropped, so the field's own
    declared default applies — exactly what omitting the key would have done. A
    null for a REQUIRED field still fails, because that genuinely is missing
    clinical content and must not be silently defaulted away.
    """

    @model_validator(mode="before")
    @classmethod
    def _null_means_absent(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        drop = [
            k
            for k, v in data.items()
            if v is None and (fi := cls.model_fields.get(k)) is not None and not fi.is_required()
        ]
        return {k: v for k, v in data.items() if k not in drop} if drop else data

    @model_validator(mode="before")
    @classmethod
    def _empty_numeric_string_means_absent(cls, data: Any) -> Any:
        """An empty optional numeric slot is absent; clinical prose is not.

        Extracting a digit from "less than 60" invented an exact prescription;
        dropping "60-90" erased one. The old comment claimed notes retained
        those expressions, but no code did so. Preserve clean numeric strings
        for normal Pydantic parsing and reject unsupported strings explicitly.
        Call2's strict schema and bounded technical recovery handle malformed
        model output before verification. Edits must also obey the numeric
        contract instead of silently changing the Doctor's meaning.
        """
        if not isinstance(data, dict):
            return data
        out = None
        for key, value in data.items():
            if not isinstance(value, str) or value.strip():
                continue
            fi = cls.model_fields.get(key)
            if fi is None or fi.is_required() or "int" not in str(fi.annotation):
                continue
            if out is None:
                out = dict(data)
            out.pop(key, None)
        return out if out is not None else data


class Exercise(_LLMOutputModel):
    """Exercise entry inside a phase.

    Public fields (API contract): name, sets, reps, duration_minutes,
    frequency, notes, has_video, video_url, origin.

    `origin` is the clean public signal of provenance — 'registry' (offered or
    resolved from the registry) or 'ai_suggested' (LLM-invented). The doctor must
    see which exercises are AI-invented; `exercise_id`/`ai_suggested` stay internal.
    `video_url` is public so a doctor-attached video URL survives the
    `GeneratedPlan.model_validate` round-trip in EditPlanUseCase.

    Internal fields (stripped from API, kept for audit + post-validation):
      exercise_id  — registry id, or None for AI-suggested
      ai_suggested — True when the LLM invented the exercise
    """

    # `json_schema_extra` below shapes only the model-facing tool schema
    # (llm_functions.plan_tool_schema); validation is unchanged.
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={"required": ["name", "frequency", "days_per_week", "notes"]},
    )

    name: str
    sets: int | None = None
    reps: int | None = None
    duration_minutes: int | None = None
    frequency: str = ""
    # Structured, LANGUAGE-INDEPENDENT scheduling truth: how many days per week
    # this exercise is performed (1–7; 7 = every day). `frequency` above is a
    # localized display label only — it MUST NOT drive the calendar, because the
    # scheduler cannot reliably parse free text across uz/ru/en (a "3×/week" label
    # silently became a daily task). The scheduling compiler reads THIS field.
    days_per_week: int | None = Field(
        default=None,
        ge=1,
        le=7,
        description=(
            "STRUCTURED scheduling truth: how many days per week the patient performs this "
            "exercise (1-7; 7 = every day). This drives the calendar deterministically. "
            "`frequency` is only a localized display label. If the exercise is done "
            "multiple times PER day, that is still 7 here (every day) — express the per-day"
            " count in sets/reps/notes, never by lowering this number."
        ),
        json_schema_extra={"type": "integer"},
    )
    notes: str = ""

    # ── How to perform it ──────────────────────────────────────────────────
    # The dose fields above say HOW MUCH. `instructions` says HOW: it is the
    # only text a patient gets when the exercise has no video, which is a
    # COMPLETE and common state here (education, breathing, pacing, ADL items
    # need no demonstration). It had no slot in the tool schema, so it was
    # unreachable, and the column that renders it on the patient's card
    # (`plan_exercises.exercise_description`, read by today_tasks and checked by
    # plan_validator's NO_EXERCISE_GUIDANCE warning) was NULL on every
    # AI-authored exercise -- while the manual composer had always written it.
    #
    # Optional, like its neighbours: absent is a valid clinical state and must
    # never force a retry. `_null_means_absent` maps the explicit null that the
    # OpenAI strict path cannot omit onto this "" default.
    instructions: str = Field(
        default="",
        description=(
            "How to perform the movement, addressed to the PATIENT in the second person, "
            "1-3 short sentences. NULL FOR A REGISTRY EXERCISE (exercise_id from "
            "registry_candidates): the server inserts that exercise's reviewed canonical "
            "instructions in the requested language, so do not rewrite or translate them; "
            "put this Patient's adaptation (side, support, range or load limits) in "
            "notes/precautions. Write it only for an exercise you author that is not in the "
            "registry, where it is the only text telling the patient what to do. Null also "
            "for a non-movement entry (education, pacing)."
        ),
        json_schema_extra={"type": ["string", "null"]},
    )

    # ── Structured clinical prescription (P1) ──────────────────────────────
    # Dedicated slots so clinically-actionable detail is no longer buried in
    # free-text `notes`. All OPTIONAL: a plan that omits any of them is still
    # valid (never forces an LLM retry). String slots (not enums) because the
    # LLM owns the clinical value space; expected vocabularies are documented in
    # the field descriptions + prompt. Rendered on the doctor review screen.
    intensity: str = Field(
        default="",
        description=(
            "Target intensity or Borg RPE, e.g. 'low', 'moderate', 'RPE 11-13', '40-60% 1RM'."
        ),
    )
    laterality: str = Field(
        default="",
        description=(
            "Side trained: 'left', 'right', or 'bilateral'. Omit/empty when not side-specific."
        ),
    )
    assistance_level: str = Field(
        default="",
        description=(
            "'independent', 'supervised', 'assisted', or 'dependent' — how much help the "
            "patient needs."
        ),
    )
    weight_bearing: str = Field(
        default="",
        description=(
            "Weight-bearing status: 'NWB', 'PWB', 'WBAT', or 'FWB'. Omit/empty when not applicable."
        ),
    )
    hold_seconds: int | None = Field(
        default=None,
        ge=1,
        le=600,
        description="Positive isometric hold per rep, in seconds. Null when no hold applies.",
    )

    @field_validator("hold_seconds", mode="before")
    @classmethod
    def _legacy_zero_hold_means_no_hold(cls, value: Any) -> Any:
        from .dose_applicability import normalize_hold_seconds

        return normalize_hold_seconds(value)

    # THE ONLY PAIN THRESHOLD THE PRODUCT ACTS ON.
    #
    # `plan_exercises.stop_if_pain_exceeds` has eight readers -- red-flag
    # checks, execution holds, the safety monitor and the patient task card --
    # and on the AI path it was never written, because there was nowhere for it
    # to come from: absent from this entity and from the tool schema, so the
    # model could not author it and the server never filled it. A patient on a
    # generated plan reporting 9/10 pain was not flagged, not held and not
    # escalated. The machinery works the moment the value exists.
    #
    # 0-10 NRS. None means this exercise states no pain limit of its own; no
    # plan-level value stands in for it (owner decision, 2026-10-01).
    stop_if_pain_exceeds: int | None = Field(
        default=None,
        ge=0,
        le=10,
        description=(
            "Pain score on the 0-10 scale ABOVE which the patient must stop this exercise "
            "and not continue. This is the only pain threshold the system acts on: it "
            "drives the red-flag check, holds the next day's tasks and escalates to the "
            "clinician. Set it for any exercise where a specific limit is clinically "
            "indicated. Null when no exercise-specific limit applies."
        ),
    )
    rest_seconds: int | None = Field(
        default=None, ge=0, le=600, description="Rest between sets, in seconds (if any)."
    )
    monitoring: str = Field(
        default="",
        description=(
            "What to monitor during/after (e.g. 'HR, SpO2, dyspnea', 'stop if dizzy'). Omit"
            " when none."
        ),
    )
    progression: str = Field(
        default="",
        description=(
            "How to make THIS exercise harder once it is tolerated, and the sign that it is"
            " time. Phase-level advancement belongs in `progression_criteria`, not here. "
            "Null when the exercise is not progressed."
        ),
        json_schema_extra={"type": ["string", "null"]},
    )
    regression: str = Field(
        default="",
        description=(
            "How to scale THIS exercise back when it is not tolerated, so the patient "
            "reduces it instead of abandoning it. Null when there is nothing to scale back."
        ),
        json_schema_extra={"type": ["string", "null"]},
    )
    contraindications: str = Field(
        default="", description="When this specific exercise must NOT be performed."
    )
    precautions: str = Field(
        default="",
        description=(
            "Safety cautions WHILE PERFORMING this exercise -- what the patient must watch "
            "for and when to stop, addressed to the patient. This becomes the patient's "
            "STOP RULES on their daily task card, so write only genuine safety content "
            "here; general remarks belong in `notes`. Null when the exercise carries no "
            "caution of its own."
        ),
        json_schema_extra={"type": ["string", "null"]},
    )

    has_video: bool = False
    video_url: str = ""
    # WHICH of the three media states this exercise is in. SERVER-SET from the
    # registry row; the model cannot author it (it is absent from the tool
    # schema, which is additionalProperties: False).
    #
    #   "available"     an exact verified internal demonstration exists
    #   "not_required"  this exercise does not need a movement demonstration --
    #                    education, breathing, pacing, activity-of-daily-living.
    #                    A COMPLETE and correct state, never a gap.
    #   "unavailable"   a demonstration would help and we do not have one. The
    #                    only state a doctor can act on, via the add-video flow.
    #
    # `has_video` alone collapsed the last two into one indistinguishable
    # "false", so the review UI could neither promise the exception it offers
    # nor tell a clinician which exercises are actually worth their attention.
    media_state: Literal["available", "not_required", "unavailable"] = "unavailable"
    origin: Literal["registry", "ai_suggested"] = "registry"
    # Evidence provenance for a registry-backed exercise: the guideline/standard it
    # traces to (evidence_source, e.g. "ESSKA 2016") and its GRADE (evidence_level
    # A/B/C). PUBLIC — this is the plan's "cited" grounding for registry exercises
    # (which carry no PMIDs) and is shown to the doctor/patient. Server-filled from
    # the registry in resolve; the model never provides these.
    evidence_source: str = ""
    evidence_level: str = ""

    # Internal — stripped from public API response.
    exercise_id: str | None = Field(
        default=None,
        description="Pick an ID from the provided pool. Set null when inventing a new exercise.",
    )
    ai_suggested: bool = False
    # V4: PMIDs of retrieved evidence this exercise was grounded in (registry-miss
    # path only). INTERNAL — used for audit + post-generation PMID re-verification;
    # sources are NEVER shown to the doctor or patient.
    evidence_pmids: list[str] = Field(
        default_factory=list,
        description=(
            "ONLY when RETRIEVED_EVIDENCE is provided in the user message AND this exercise"
            " was invented to fill a registry gap: the exact PMIDs from RETRIEVED_EVIDENCE "
            "that support this exercise. Use ONLY PMIDs listed there; never invent a PMID. "
            "Omit/empty for pool exercises or when no evidence was provided."
        ),
    )


class Phase(_LLMOutputModel):
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "required": [
                "phase_number",
                "phase_name",
                "duration",
                "duration_days",
                "goal",
                "exercises",
            ]
        },
    )

    phase_number: int = Field(
        ge=1,
        description=(
            "Programme phase sequence identifier within this patient's plan. This number is not "
            "a registry-native clinical rehabilitation-stage code and does not establish "
            "membership in any registry allowed_phases value."
        ),
    )
    phase_name: str
    duration: str = Field(
        description=(
            "The WEEK SPAN this phase covers, e.g. 'Weeks 1-4'. Never a sentence, never the"
            " whole programme, and never the same span on two phases."
        ),
        json_schema_extra={"minLength": 1, "maxLength": 40, "pattern": r"\d"},
    )
    # THE SAME LENGTH AS A NUMBER, and it has to be declared HERE or it does not
    # exist. `duration` is prose for the reader in one of four languages; the
    # patient's schedule is built from a quantity, and recovering that quantity
    # by parsing the prose refused an Uzbek-Cyrillic plan at the approval click
    # (job 66dccc40, 2026-09-07: "1–3-ҳафталар" did not match a parser expecting
    # whitespace before the unit).
    #
    # `model_config` ignores extra keys, so adding the field to the wire schema
    # and to the plan writer was not enough: the value was validated away here
    # and never reached the row. Optional, because artifacts written before this
    # contract have none and the writer still falls back to reading the prose.
    duration_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description=(
            "The same length as `duration`, in whole days. The patient's schedule is built "
            "from this number and never from the words, so it must agree with the span in "
            "`duration'."
        ),
        json_schema_extra={"type": "integer"},
    )
    goal: str
    # Optional, evidence-based phase criteria. The doctor sees these on the plan
    # review screen so the plan is actionable. Optional so a plan that omits them
    # is still valid (never forces an LLM retry); rendered only when present.
    #   entry_criteria       — what must be true to START this phase (readiness gate)
    #   progression_criteria — what must be true to ADVANCE out of this phase
    #   regression_criteria  — what must be true to STEP BACK or hold
    #
    # `regression_criteria` closes a dead loop, not a cosmetic gap.
    # `rehab_phases.regression_criteria` has existed as a column all along and
    # `phase_progression.py` READS it to decide whether a patient should be
    # stepped back -- but nothing in the system ever wrote it. There was no slot
    # for it in the LLM output schema and no field here, so the value was always
    # NULL, `_parse_criteria(None)` always returned empty, and the regression
    # decision could never fire for any patient. A plan could say how to
    # advance and had no way to say when to stop.
    entry_criteria: str = Field(
        default="",
        description=(
            "Objective readiness criteria the patient must meet to START this phase (e.g. "
            "'Pain <4/10 at rest and able to bear partial weight'). Concrete and measurable"
            " where possible. Optional; omit only when not clinically applicable (e.g. "
            "phase 1)."
        ),
    )
    progression_criteria: str = Field(
        default="",
        description=(
            "Evidence-based, objective criteria for advancing the patient OUT of this phase"
            " to the next (e.g. 'Full knee extension and pain <3/10 during exercises'). "
            "Concrete and measurable where possible. Optional but strongly preferred so the"
            " doctor has clear advance criteria. Omit only when not clinically applicable."
        ),
    )
    regression_criteria: str = Field(
        default="",
        description=(
            "Objective criteria for stepping the patient BACK to the previous phase, or "
            "holding them in this one (e.g. 'Effusion returns, or pain >6/10 persisting 48h"
            " after a session'). Concrete and measurable where possible. Optional; omit "
            "only when not clinically applicable."
        ),
    )
    # Explicit schema bound; every accepted item and its safety content must
    # survive. Observed counts in prior plans are not a clinical truncation rule.
    exercises: list[Exercise] = Field(min_length=1, max_length=30)


class PlanMetadata(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    patient_name: str
    patient_id: str
    diagnosis_short: str
    start_date: date | None = Field(
        default=None,
        description=(
            "ISO 8601 calendar date YYYY-MM-DD when established by the clinical "
            "record or reviewing doctor. Otherwise null: the draft is unscheduled "
            "and the doctor must set a date before approval. Never infer it from "
            "a policy date or invent a calendar date."
        ),
        json_schema_extra={"pattern": r"^(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"},
    )
    total_duration_weeks: int | None = Field(
        default=None, ge=1, le=52, json_schema_extra={"type": "integer"}
    )
    total_duration_days: int | None = Field(
        default=None, ge=1, json_schema_extra={"type": "integer"}
    )
    # OPTIONAL weekly rest/lighter day. Was required — which forced a fixed weekly
    # "reward day" onto EVERY plan, including emergency abstentions (a "go to the ER"
    # plan carrying "Reward day (rest): Sunday" is clinically absurd). A rest day is
    # case-dependent and should follow fatigue/participation, not a fixed calendar
    # slot, and it never belongs on a withheld emergency plan. Empty default → a plan
    # may omit it; the renderer already shows the row only when it is present.
    reward_day: str = Field(
        default="",
        description=(
            "OPTIONAL. A single weekly rest/lighter-day name, ONLY when a fixed weekly rest"
            " day suits this case. Omit it when rest should follow fatigue/participation "
            "rather than a fixed calendar, and ALWAYS omit it when withholding a plan "
            "(abstention/emergency)."
        ),
    )
    post_discharge_cap_weeks: int = Field(
        ge=0,
        le=52,
        description=(
            "Scheduling bookkeeping, not a clinical claim: weeks after discharge the "
            "calendar may run when the record states such a limit; 0 means no separate cap "
            "and the plan follows total_duration_weeks."
        ),
    )
    post_discharge_note: str


class MedicationScheduleEntry(_LLMOutputModel):
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "required": [
                "time",
                "medication",
                "dose",
                "instructions",
                "duration",
                "frequency",
                "dose_times",
                "notes",
            ]
        },
    )

    time: str = Field(
        description=(
            "Patient-readable time-of-day label, IN THE OUTPUT LANGUAGE AND SCRIPT "
            "(dose_times carries the exact HH:MM)."
        )
    )
    # THE NAME THE PATIENT READS. Without a language rule the author chose per
    # run: the same Uzbek-Latin case scheduled the English generic name on one
    # staging job (9e852289) and the Uzbek spelling on the next (bc8a5e4d). No
    # drug is named here: a system-level example biases which drug is chosen.
    medication: str = Field(
        description=(
            "The medicine's name IN THE OUTPUT LANGUAGE AND SCRIPT: the spelling of its "
            "generic name used in that language (Uzbek Latin spelling in an Uzbek-Latin "
            "plan, Cyrillic spelling in a Russian or Uzbek-Cyrillic plan), whatever "
            "language the record uses. Never an English name in a non-English plan. A "
            "brand name stays exactly as it is written on the pack."
        )
    )
    dose: str
    instructions: str = Field(
        description=(
            "Only administration route and technical instructions documented in the "
            "provided record, patient-readable, IN THE OUTPUT LANGUAGE AND SCRIPT. "
            "Leave this empty when not recorded; do not infer route from drug name, "
            "dose or usual formulation. Put any needed clarification in Doctor review."
        )
    )
    duration: str
    frequency: str = Field(
        default="",
        description=(
            "Patient-readable cadence label, IN THE OUTPUT LANGUAGE AND SCRIPT. Fallback "
            "when dose_times is unparseable."
        ),
    )
    dose_times: list[
        Annotated[
            str,
            Field(
                description="24-hour HH:MM clinic-local time (Asia/Tashkent, GMT+5).",
                json_schema_extra={"pattern": r"^([01][0-9]|2[0-3]):[0-5][0-9]$"},
            ),
        ]
    ] = Field(
        default_factory=list,
        description=(
            "Only clock times the record documents. An empty array when the record gives a "
            "cadence without clock times; never derive times from a frequency label."
        ),
        json_schema_extra={"minItems": 0, "maxItems": 6},
    )
    notes: str = Field(
        default="",
        description=(
            "Evidence-grounded, patient-applicable clinician instruction from the record or"
            " RETRIEVED_EVIDENCE, in the output language. Never invent a hold rule, "
            "monitoring threshold, or food/timing instruction. Empty string is required "
            "when no supported instruction applies."
        ),
    )
    # V4: internal-only evidence grounding (PMIDs the LLM may cite for this
    # medication). Gated by _enforce_pmid_gate; stripped from the public API
    # in to_api_dict, exactly like Exercise.evidence_pmids.
    evidence_pmids: list[str] = Field(
        default_factory=list,
        description=(
            "ONLY when RETRIEVED_EVIDENCE is provided in the user message: the exact PMIDs "
            "from RETRIEVED_EVIDENCE that support recommending this medication. Use ONLY "
            "PMIDs listed there; never invent a PMID. Omit/empty when no evidence was "
            "provided. Never expose PMIDs in patient-facing text — they belong only here."
        ),
    )


class DrugInteraction(_LLMOutputModel):
    """Drug interaction surfaced to the patient/doctor.

    Public fields: title, description, severity.
    Internal `source` distinguishes deterministic vs AI-extension origin —
    stripped from API but written to job audit metadata for admin review.
    """

    model_config = ConfigDict(extra="ignore")

    title: str
    description: str
    severity: Literal["Caution", "OK", "Block"]

    # Internal provenance — "deterministic" (from medication_rules) or
    # "ai_extension" (LLM-supplied). Public response strips this.
    source: Literal["deterministic", "ai_extension"] = "ai_extension"


class Supplement(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    reason: str
    frequency: str
    duration: str
    # V4: internal-only evidence grounding (PMIDs the LLM may cite for this
    # supplement recommendation). Gated by _enforce_pmid_gate, re-verified at
    # NCBI, and stripped from the public API in to_api_dict — exactly like
    # Exercise.evidence_pmids and MedicationScheduleEntry.evidence_pmids.
    evidence_pmids: list[str] = Field(
        default_factory=list,
        description=(
            "ONLY when RETRIEVED_EVIDENCE is provided in the user message: the exact PMIDs "
            "from RETRIEVED_EVIDENCE that support recommending this supplement. Use ONLY "
            "PMIDs listed there; never invent a PMID. Omit/empty when no evidence was "
            "provided. Never expose PMIDs in patient-facing text — they belong only here."
        ),
    )


class FoodCategory(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    category: str
    examples: str
    purpose: str


class FoodAvoid(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    category: str
    reason: str


class DietPlan(_LLMOutputModel):
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "required": [
                "tailored_for",
                "recommended_foods",
                "foods_to_avoid",
                "supplements",
                "additional_recommendations",
            ]
        },
    )

    tailored_for: list[str] = Field(default_factory=list)
    recommended_foods: list[FoodCategory] = Field(default_factory=list)
    foods_to_avoid: list[FoodAvoid] = Field(default_factory=list)
    # Supplement recommendations live INSIDE the diet plan: nutrition and
    # supplementation are one clinical surface (they substitute for each other —
    # e.g. "oily fish" vs "fish-oil capsule"), so generating them together saves
    # tokens/latency and avoids a redundant top-level block. NOTE: this is the
    # LLM's supplement *recommendation* output only — the deterministic
    # drug↔supplement *interaction* safety layer (SupplementCatalogue,
    # supplementation here are plan-owned, produced by the LLM.
    supplements: list[Supplement] = Field(default_factory=list)
    additional_recommendations: list[str] = Field(default_factory=list)


class SafetyAlert(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    alert: str
    detail: str


class Actions(_LLMOutputModel):
    model_config = ConfigDict(extra="ignore")

    approve_button: str
    edit_button: str
    reject_button: str


class ClaimProvenance(_LLMOutputModel):
    """Grounding contract for one consequential non-exercise claim.

    Patient goals and clinician-recorded boundaries are facts from the complete
    case, not facts a PMID can establish. Recommendations still require external
    evidence. ``patient_context_and_evidence`` records the common joint case where
    the case establishes applicability and the paper supports the intervention.
    ``derived_plan_structure`` records a plan-AUTHORED scheduling/composition
    leaf (an allowlisted path such as a later phase's duration or a composed
    medication instruction): it is not a verbatim case fact and no passage
    asserts it verbatim, so its proof is derivation — it must bind to entailed
    patient facts and pass independent consistency verification, and it is
    surfaced to the clinician under its own provenance label, never as
    "verified evidence".
    """

    model_config = ConfigDict(extra="forbid")
    claim_path: str = Field(min_length=1)
    claim_text: str = Field(min_length=1)
    grounding_source: Literal[
        "external_evidence",
        "patient_context",
        "patient_context_and_evidence",
        "derived_plan_structure",
    ] = "external_evidence"
    evidence_pmids: list[str] = Field(default_factory=list)
    applicability: Literal["applicable", "uncertain", "not_applicable"]
    conflict_status: Literal["clear", "conflicting", "unchecked"]
    freshness_status: Literal["current", "stale", "unknown"]


class Verdict(str, Enum):
    """Triage outcome. Single signal driving how urgently the doctor must review.
    The rehab plan body (phases and their exercises, safety_alerts) carries the
    actual warnings — verdict is NOT a separate data block, just a severity tag.

    proceed — patient stable; plan immediately actionable
    caution — patient medically complex or has stacked risk factors; doctor
              should review specific clamps/contraindications before delivery

    Abstention / fail-closed states — NO plan body is produced (phases empty).
    The correct medical output is to withhold a plan and tell the doctor why, so
    the system never fabricates a rehabilitation plan on missing data, an
    exercise contraindication, or unavailable evidence:
    insufficient_information — the case lacks data required to prescribe safely
                               (e.g. weight-bearing status / post-op precautions
                               unclear, no functional baseline).
    contraindicated          — an active condition makes rehab generation unsafe
                               until clearance (e.g. unstable cardiac state,
                               suspected DVT/PE, unstable fracture).
    evidence_unavailable     — required grounding evidence could not be retrieved,
                               so an evidence-governed plan cannot be emitted.
    """

    PROCEED = "proceed"
    CAUTION = "caution"
    INSUFFICIENT_INFORMATION = "insufficient_information"
    CONTRAINDICATED = "contraindicated"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"

    @property
    def abstains(self) -> bool:
        """True for the fail-closed states that must NOT carry a plan body."""
        return self in {
            Verdict.INSUFFICIENT_INFORMATION,
            Verdict.CONTRAINDICATED,
            Verdict.EVIDENCE_UNAVAILABLE,
        }

    @classmethod
    def _missing_(cls, value):  # legacy DB rows may still carry escalate/monitoring_only
        if isinstance(value, str) and value.lower() in {"escalate", "monitoring_only"}:
            return cls.CAUTION
        return None


# REMOVED (2026-07-26, product decision): the six multidisciplinary coordination
# sections — referrals, assessments, outcome_measures, intervention_programmes,
# therapy_schedule, care_coordination — and their Referral / Assessment /
# OutcomeMeasure / InterventionProgramme models.
#
# They are removed at the ROOT, in this order, so no layer can resurrect them:
#   1. the LLM tool schema no longer declares them (llm_functions.plan_tool_schema),
#      so the model is never asked for them and spends no tokens on them;
#   2. this entity no longer declares them, and GeneratedPlan uses
#      `extra="ignore"`, so a legacy job result or a model that emits them anyway
#      is silently dropped rather than validated through;
#   3. the renderers are gone frontend-side, so historical plans already stored
#      with these keys stop displaying them too.
# Removing only the renderer would have left the model still generating (and
# being billed for) content nobody sees; removing only the schema would have left
# stored legacy plans rendering it. Both halves are required.


class OmittedPlanSection(_LLMOutputModel):
    """An explicitly considered domain and the author's patient-specific reason."""

    section: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    # Identity is separate from the localized section label. Old records lack
    # this field and remain readable; new provider requests constrain the keys.
    section_keys: list[str] = Field(default_factory=list)


class PlanGoal(_LLMOutputModel):
    """A plan-level rehabilitation goal generated for Doctor review and editing.

    Phase goals stay on their phase; these are the plan's own objectives.
    `kind` orders them on the screen: primary, then functional, then the
    measurable outcomes that show whether they were met.
    """

    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1, max_length=500)
    kind: Literal["primary", "functional", "outcome"] = "primary"
    measure: str = Field(default="", max_length=300)
    phase_number: int | None = Field(default=None, ge=1)


class CaseFact(_LLMOutputModel):
    """A source excerpt with explicit authority for its semantic annotations.

    Projected from layer 1's assessment after the quotation check, so every row
    carries the verbatim sentence it came from; a fact that failed the check is
    never here. Set by the server only (P1-T15 `_SERVER_OWNED_PLAN_FIELDS`).
    """

    model_config = ConfigDict(extra="ignore")

    category: str = Field(min_length=1, max_length=64)
    source_quote: str = Field(min_length=1, max_length=1000)
    presence: str = Field(default="", max_length=32)
    temporality: str = Field(default="", max_length=32)
    certainty: str = Field(default="", max_length=32)
    laterality: str = Field(default="", max_length=32)
    # Legacy model annotations were never independently verified. A missing
    # authority marker must not grant them accepted-record authority.
    annotation_authority: Literal["unverified", "accepted_record"] = "unverified"
    assessment_annotations: dict[str, str] = Field(default_factory=dict)


class PlanFinding(_LLMOutputModel):
    """C4: one verification finding the doctor decides on. Set by the server.

    One row per withheld or flagged path. `code` is the upper-case finding kind,
    and `message_key` is the corpus key the workspace renders. Layer 2 never
    authors it (P1-T15 `_SERVER_OWNED_PLAN_FIELDS`).
    """

    model_config = ConfigDict(extra="ignore")

    finding_id: str
    code: str
    claim_path: str | None = None
    message_key: str
    detail: str = ""
    # The item's own words, so the doctor can tell which item a decision is
    # about (domain/finding_subjects). `subject_source` says whose words: "case"
    # (the doctor's case text, verbatim), "plan" (the plan's language) or
    # "evidence" (an English literature search).
    subject: str = ""
    subject_source: str = ""


class GeneratedPlan(_LLMOutputModel):
    """Final plan delivered to API. Shape is the public contract."""

    # Tolerate extra LLM keys at every level so a single unsolicited field never
    # costs a full retry. Required-field and enum constraints still enforce shape.
    # `json_schema_extra` shapes only the model-facing tool schema.
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "required": [
                "verdict",
                "plan_metadata",
                "phases",
                "medication_schedule",
                "drug_interactions",
                "diet_plan",
                "safety_alerts",
                "actions",
            ]
        },
    )

    plan_metadata: PlanMetadata
    verdict: Verdict = Field(
        default=Verdict.PROCEED,
        description=(
            "Clinician-facing draft outcome. 'proceed'/'caution' REQUIRE a full plan body "
            "with phases. Current acute concerns, complexity, missing safety details and "
            "evidence gaps require explicit Doctor review, not whole-plan abstention. "
            "Describe unresolved assumptions and conditional activity; Patient activation "
            "is separately governed by clinical_safety_review and Doctor clearance. "
            "Abstain only when the supplied case contains no clinically meaningful "
            "rehabilitation question to draft around; then give the reason in "
            "abstention_reason and emit no phases. Never invent missing facts or support."
        ),
    )
    decision: Literal["proceed", "caution"] = Field(
        default="proceed", description="Legacy field. Mirror of verdict."
    )
    # Empty ONLY when the verdict abstains (fail-closed). A non-abstaining plan
    # MUST carry ≥1 phase — enforced in `_enforce_fail_closed`, not as a field
    # constraint, so an abstention with no phases is a valid shape rather than a
    # hard validation error that would force the LLM to fabricate a plan.
    phases: list[Phase] = Field(
        default_factory=list,
        max_length=8,
        description=(
            "The rehab plan body. Non-empty (>=1 phase) for a 'proceed' or 'caution' "
            "verdict — the plan is the product. EMPTY ARRAY for an abstaining verdict "
            "(insufficient_information / contraindicated / evidence_unavailable): do not "
            "fabricate phases when the correct output is to withhold the plan."
        ),
        json_schema_extra={"minItems": 0},
    )
    # Doctor-facing clinical reason the plan was withheld. Required (non-empty)
    # for an abstaining verdict; empty for proceed/caution.
    abstention_reason: str = Field(
        default="",
        description=(
            "REQUIRED (non-empty) when verdict is a fail-closed/abstaining value "
            "(insufficient_information / contraindicated / evidence_unavailable): one or "
            "two sentences, in the output language, telling the doctor exactly what is "
            "prevents identifying a clinically meaningful rehabilitation question. "
            "Current instability or incomplete evidence alone belongs in the Doctor "
            "review, not this abstention reason. Empty for proceed/caution."
        ),
    )
    # The language the plan was generated in (en/ru/uz/uz-cyrl). Carried through
    # to_api_dict so the review/patient UI renders the plan's STRUCTURAL labels
    # (Exercise, Dosage, Side, ...) in the plan's own language — not the viewer's
    # UI language — so a Russian plan reads coherently even under an English UI.
    output_language: str = ""
    medication_schedule: list[MedicationScheduleEntry] = Field(default_factory=list, max_length=40)
    drug_interactions: list[DrugInteraction] = Field(default_factory=list, max_length=40)
    diet_plan: DietPlan
    safety_alerts: list[SafetyAlert] = Field(default_factory=list, max_length=40)
    actions: Actions
    claim_provenance: list[ClaimProvenance] = Field(default_factory=list)
    # C4: verification findings for the doctor, set by the server from the
    # verifier's outcome (candidate_runner.c4_findings). Never model-authored.
    findings: list[PlanFinding] = Field(default_factory=list)
    # These are governed Call2 plan fields, not extra operational metadata.
    # Keep them through validation, Doctor edits, approval and patient storage.
    reassessment: list[str] = Field(default_factory=list)
    # The proper names the author deliberately left in their original form.
    # Declared so the language check can tell a name it was REQUIRED to keep
    # from a word it failed to translate, without a clinical list in code.
    untranslated_terms: list[str] = Field(default_factory=list, max_length=24)
    uncertainty: list[str] = Field(default_factory=list)
    omitted_sections: list[OmittedPlanSection] = Field(default_factory=list)
    # The doctor's workstation (2026-09-26): server- and doctor-owned, never
    # authored by the model (llm_functions._SERVER_OWNED_PLAN_FIELDS).
    goals: list[PlanGoal] = Field(default_factory=list, max_length=30)
    # `case_facts`, not `clinical_context`: approved plans' JSON already has a
    # `clinical_context` dict (current_medications, comorbidities) that
    # plan_save.patch_plan_clinical_context rewrites, which would erase these.
    case_facts: list[CaseFact] = Field(default_factory=list, max_length=80)

    # ── Multidisciplinary care domains — REMOVED 2026-07-26 ─────────────────
    # referrals / assessments / outcome_measures / intervention_programmes /
    # therapy_schedule / care_coordination were removed by product decision. See
    # the block comment where their models used to be defined, above. `extra` is
    # "ignore" on this model, so a legacy stored result or an LLM that emits these
    # keys anyway is dropped here rather than surfacing.
    #
    # ── Home monitoring, doctor notes, clearance and emergency criteria —
    # REMOVED 2026-10-01 (owner decision) ─────────────────────────────────────
    # The four sections are gone from this entity, from the author, verify and
    # repair contracts and from every reader. Their five stored keys are named
    # once, in domain/retired_plan_fields.py, which strips them from every stored
    # result a read path serves, so a legacy result shows none of them.

    @model_validator(mode="after")
    def _normalize_verdict_decision(self) -> "GeneratedPlan":
        """Reconcile the two triage representations toward the SAFER state.

        `verdict` (the Verdict enum) and `decision` (the legacy string the UI
        branches on) encode the same triage signal. A caller or the LLM may
        populate EITHER one. This method previously copied `verdict` onto
        `decision` unconditionally, so a `caution` arriving only via `decision`
        (with `verdict` left at its PROCEED default) was silently overwritten back
        to `proceed` -- hiding the caution from the doctor-review UI. Caution is a
        one-way ratchet: if EITHER field is caution, BOTH become caution, so the
        signal can never be downgraded regardless of which field carried it.

        Order matters: this runs before `_normalize_caution`, so a decision-only
        caution also lifts `verdict` to CAUTION in time to trigger the
        caution-driven safety-alert promotion below.
        """
        if self.verdict.abstains:
            # Abstention carries the real state in `verdict`; the legacy 2-value
            # `decision` the review UI branches on maps to "caution" so an
            # abstaining plan can never read as an actionable "proceed".
            self.decision = "caution"  # type: ignore[assignment]
        elif self.verdict == Verdict.CAUTION or self.decision == "caution":
            self.verdict = Verdict.CAUTION
            self.decision = "caution"  # type: ignore[assignment]
        else:
            self.decision = self.verdict.value  # type: ignore[assignment]
        return self

    @model_validator(mode="after")
    def _enforce_fail_closed(self) -> "GeneratedPlan":
        """Guarantee the fail-closed contract:
        * an abstaining verdict MUST give a clinical reason and carries NO plan
          body (phases are cleared — the doctor acts on the reason, they cannot
          approve/deliver a non-existent plan);
        * a non-abstaining verdict MUST carry ≥1 phase (the rehab plan is the
          product). This replaces the old `phases` min_length field constraint.
        """
        if self.verdict.abstains:
            if not (self.abstention_reason or "").strip():
                raise ValueError(
                    f"verdict '{self.verdict.value}' abstains and requires a "
                    f"non-empty abstention_reason"
                )
            self.phases = []
        elif not self.phases:
            raise ValueError("a non-abstaining plan must contain at least one phase")
        return self

    def to_api_dict(self) -> dict[str, Any]:
        """Clinical API representation, preserving evidence for Doctor review.

        Source identifiers and applicability are clinically meaningful data,
        not provider telemetry. Every recommendation keeps its source links.
        Only internal registry keys and duplicate origin flags are withheld.
        """
        raw = self.model_dump(mode="json")
        for phase in raw.get("phases", []):
            for ex in phase.get("exercises", []):
                # `origin` and `video_url` are KEPT (public provenance + doctor-
                # attached video). Only the raw registry id + the boolean flag
                # behind `origin` are stripped.
                ex.pop("exercise_id", None)
                ex.pop("ai_suggested", None)
        # `source` is intentionally KEPT (provenance, not PHI): the doctor sees
        # whether an interaction came from the curated deterministic DB
        # ("deterministic") or the LLM ("ai_extension"), to render the trusted
        # tier. The audit_meta counts remain available for ops.
        return raw

    def audit_meta(self) -> dict[str, Any]:
        """Audit-only view: counts of internal flags for the job result __meta block."""
        ai_sugg = sum(1 for ph in self.phases for ex in ph.exercises if ex.ai_suggested)
        det_di = sum(1 for di in self.drug_interactions if di.source == "deterministic")
        ai_di = sum(1 for di in self.drug_interactions if di.source == "ai_extension")
        return {
            "ai_suggested_exercise_count": ai_sugg,
            "deterministic_drug_interactions": det_di,
            "ai_extension_drug_interactions": ai_di,
            "verdict": self.verdict.value,
        }

    def exercise_provenance(self) -> list[dict[str, Any]]:
        """Server-only per-exercise provenance that MUST survive generation ->
        approval -> delivery. `to_api_dict()` strips exercise_id/evidence_pmids from
        the public phases (the client uses `origin` as the provenance signal), but
        the plan writer needs the registry exercise_id to persist provenance and
        link registry videos. This list is carried in the job result's `__meta`
        (internal audit block) and read by the writer, keyed by (phase_number,
        index) so it can be matched back to each exercise deterministically."""
        out: list[dict[str, Any]] = []
        for ph in self.phases:
            for i, ex in enumerate(ph.exercises):
                out.append(
                    {
                        "phase_number": ph.phase_number,
                        "index": i,
                        # `name` makes the sidecar EDIT-STABLE: the plan writer
                        # matches provenance by (phase_number, name), which survives
                        # a composer delete/reorder (indices shift, the name travels
                        # with the exercise). `index` is kept as a legacy fallback.
                        "name": ex.name,
                        "exercise_id": ex.exercise_id,
                        "origin": ex.origin,
                        "ai_suggested": ex.ai_suggested,
                        "evidence_pmids": list(ex.evidence_pmids),
                        "evidence_source": ex.evidence_source or None,
                        "evidence_level": ex.evidence_level or None,
                    }
                )
        return out

    @property
    def is_actionable(self) -> bool:
        """True when the plan can be approved + delivered as a rehab plan."""
        return self.verdict in (Verdict.PROCEED, Verdict.CAUTION)
