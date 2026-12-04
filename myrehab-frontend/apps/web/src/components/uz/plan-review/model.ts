/**
 * The generated-plan review screen's MODEL: every reader of the plan record
 * and every wording rule that is not a component. Pure functions over the
 * plan's JSON; nothing here renders. Split out of plan-workspace.tsx
 * (2026-09-29) so the screen's parts can share one reading of the record.
 */
import type { PlanVerdict } from "@/lib/plan-verdicts";
import { namesMedicineTaken, readCaseFact } from "@/lib/fact-categories";
import { codeText, fill, type LanguageCode } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";

export type T = (key: string, fallback?: string) => string;

export type Dict = Record<string, unknown>;

export const isDict = (value: unknown): value is Dict =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

/** Text a clinician can read, or "" — never "undefined" or "[object Object]". */
export function text(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

export type Tone = "danger" | "warning" | "watch" | "neutral";

export const ATTRIBUTES: ReadonlyArray<{ field: string; key: string; fallback: string; tone: Tone }> = [
  { field: "contraindications", key: "planChipContra", fallback: "Do not do if", tone: "danger" },
  { field: "precautions", key: "planChipPrecaution", fallback: "Precautions", tone: "warning" },
  /* The pain ceiling the patient is told to stop at (entities.py:355, eight
     readers on the patient side). It was on the patient's screens and not on
     the doctor's, so the doctor approved a threshold they had never seen. */
  { field: "stop_if_pain_exceeds", key: "planExStopPain", fallback: "Stop if pain exceeds", tone: "warning" },
  { field: "weight_bearing", key: "planExWeightBear", fallback: "Weight-bearing", tone: "warning" },
  { field: "monitoring", key: "planChipMonitor", fallback: "Monitor", tone: "watch" },
  { field: "intensity", key: "planChipIntensity", fallback: "Intensity", tone: "neutral" },
  { field: "laterality", key: "planExLaterality", fallback: "Side", tone: "neutral" },
  { field: "assistance_level", key: "planExAssistance", fallback: "Assistance", tone: "neutral" },
  { field: "progression", key: "planChipProgression", fallback: "Progress when", tone: "neutral" },
  { field: "regression", key: "planChipRegression", fallback: "Ease off when", tone: "neutral" },
  /* HOW to perform the movement (entities.py:318-330), addressed to the
     patient. The dose says how much; this is the only field that says how,
     and it is the whole instruction for an exercise that needs no video. */
  { field: "instructions", key: "planExInstructions", fallback: "How to perform", tone: "neutral" },
  { field: "notes", key: "planChipNotes", fallback: "Notes", tone: "neutral" },
];

/**
 * Which of the three media states an exercise is in.
 *
 * entities.py:363-379 declares the vocabulary and says what each state means:
 * `available` an exact verified internal demonstration exists; `not_required`
 * the movement needs none and is "A COMPLETE and correct state, never a gap";
 * `unavailable` a demonstration would help and we do not have one — "the only
 * state a doctor can act on".
 *
 * This row branched on `video_url` alone, so the last two collapsed into one
 * blank cell. Measured on the capture fixture: the not_required exercise and
 * the unavailable one both rendered "" in the video column. One of them was
 * finished and the other was the doctor's open question, and the screen said
 * the same nothing about both.
 *
 * A plan written before `media_state` existed carries only the presence flag and
 * `video_url`. Such a row resolves to `unavailable`, the honest reading: "this
 * movement needs no demonstration" is a claim the server makes from the
 * registry, never one this component may infer from a missing field. The same
 * applies to a row claiming `available` with no URL — there is nothing to show,
 * so it is a gap the doctor can close.
 */
export type MediaState = "available" | "not_required" | "unavailable";

export function mediaStateOf(exercise: Dict): MediaState {
  if (text(exercise.video_url)) return "available";
  return text(exercise.media_state) === "not_required" ? "not_required" : "unavailable";
}

/** Exercises whose media state is a question, not a finished answer. */
export function needsDemonstration(exercise: Dict): boolean {
  return mediaStateOf(exercise) !== "not_required";
}

/* The controlled vocabularies (laterality, assistance, weight bearing, interaction
   severity and source) and their lookup live in lib/controlled-vocabulary.ts, the one
   table the doctor's review and the patient's prescription both read. */
export { VALUE_LABELS, attributeValueLabel } from "@/lib/controlled-vocabulary";

/**
 * Dosages the safety check changed, named for the doctor who is attesting.
 *
 * The engine clamps prescriptions it considers unsafe and records what it did
 * in `__meta.safety.clamps` as e.g. `reps 1->3`. The screen showed only the
 * final number, so a doctor approved "3 repetitions" without being told the
 * plan had said 1 and something else overrode it. That is the one number on
 * the row they are signing for.
 *
 * The clamp is keyed by exercise id, which `to_api_dict` strips from the
 * exercise itself; `__meta.exercise_provenance` carries the position-to-id
 * mapping, so the two are joined here. phase_number is 1-based, index 0-based.
 */
export const CLAMP_FIELDS: Readonly<Record<string, { key: string; fallback: string }>> = {
  reps: { key: "planClampReps", fallback: "repetitions" },
  sets: { key: "planClampSets", fallback: "sets" },
  duration: { key: "planClampDuration", fallback: "duration" },
  hold: { key: "planClampHold", fallback: "hold" },
  rest: { key: "planClampRest", fallback: "rest" },
};

/**
 * Medicines the case names that the plan did not schedule, by whose reading.
 *
 * The engine files every fact under a code (lib/fact-categories.ts). When the
 * plan's medication schedule is empty, a fact coded `medication` and not read
 * as absent is a medicine nothing schedules: the doctor is told the case names
 * it and why no adherence task exists, instead of a plan with no medication
 * section reading like a patient on no medication.
 *
 * `recorded`: an accepted structured record coded `medication` (its value, or
 *   its quote), and `__meta.safety.unscheduled_medications`, how plans written
 *   before the fact codes (backend 5e0c371a removed it) carried the list.
 * `assessed`: an excerpt the case assessment read as a medication
 *   (`assessment_annotations`, backend fact_authority.py), and a fact stored
 *   before the authority marker, which is read the same way. Shown as its
 *   verbatim quote, never the assessment's paraphrase, with the statement that
 *   the reading is unverified; never dropped, because a medicine the case
 *   names is stated, never denied.
 */
export type UnscheduledMedications = {
  recorded: string[];
  assessed: string[];
  /** The plan schedules at least one medicine. Nothing links a schedule entry
      to the case fact it came from (the schedule names the medicine in the
      plan's language, the fact quotes the case), so a scheduled plan cannot
      say which named medicine is missing: it lists what the case names, for
      the doctor to compare with the schedule (FE-1). */
  scheduled: boolean;
};

export function unscheduledMedications(result: Dict): UnscheduledMedications {
  const meta = isDict(result.__meta) ? result.__meta : null;
  const safety = meta && isDict(meta.safety) ? meta.safety : null;
  const scheduled = list(result.medication_schedule).filter(isDict).length > 0;
  const legacy = safety ? list(safety.unscheduled_medications).map((value) => text(value)) : [];
  const named = list(result.case_facts)
    .filter(isDict)
    .filter(namesMedicineTaken)
    .map((fact) => ({ fact, reading: readCaseFact(fact) }));
  const recorded = [...new Set([...legacy, ...named.filter(({ reading }) => reading.accepted).map(({ fact }) => text(fact.value) || text(fact.source_quote))].filter(Boolean))];
  const assessed = [...new Set(named.filter(({ reading }) => !reading.accepted).map(({ fact }) => text(fact.source_quote)).filter(Boolean))];
  return { recorded, assessed: assessed.filter((quote) => !recorded.includes(quote)), scheduled };
}

export function clampsByPosition(result: Dict): Map<string, string[]> {
  const map = new Map<string, string[]>();
  const meta = isDict(result.__meta) ? result.__meta : null;
  const safety = meta && isDict(meta.safety) ? meta.safety : null;
  const clamps = safety ? list(safety.clamps).filter(isDict) : [];
  const provenance = meta ? list(meta.exercise_provenance).filter(isDict) : [];
  if (!clamps.length || !provenance.length) return map;

  const byId = new Map<string, string[]>();
  for (const clamp of clamps) {
    const id = text(clamp.exercise_id);
    const changes = list(clamp.changes).map(text).filter(Boolean);
    if (id && changes.length) byId.set(id, changes);
  }
  for (const entry of provenance) {
    const changes = byId.get(text(entry.exercise_id));
    if (!changes) continue;
    const phase = Number(entry.phase_number);
    const index = Number(entry.index);
    if (!Number.isFinite(phase) || !Number.isFinite(index)) continue;
    map.set(`${phase - 1}:${index}`, changes);
  }
  return map;
}

/** "reps 1->3" as a sentence, or nothing rather than the raw token. */
export function clampSentence(t: (k: string, f?: string) => string, change: string): string {
  const match = /^([a-z_]+)\s+(.+?)\s*->\s*(.+)$/i.exec(change.trim());
  if (!match) return t("planClampGeneric", "A value was normalized to the registry dose range.");
  const field = CLAMP_FIELDS[match[1].toLowerCase()];
  if (!field) return t("planClampGeneric", "A value was normalized to the registry dose range.");
  return fill(t("planClampChange", "{field} adjusted from {from} to {to}"), {
    field: t(field.key, field.fallback),
    from: match[2],
    to: match[3],
  });
}

/* WHERE A C4 FINDING IS. `claim_path` is the plan's own dotted, zero-based
   path (`phases.0.goal`, `safety_alerts.1`; backend llm_functions
   claim_path) or a layer-1 fact (`facts[2].source_quote`). A finding the doctor
   cannot locate cannot be decided (final review I2), so it is named in the
   reader's language as far as it can be, and the rest is the raw path. A
   section the plan no longer has (lib/retired-plan-fields.json) is named
   nowhere: naming it would send the doctor to a place that does not exist. */
export function findingSection(t: (k: string, f?: string) => string, head: string): string {
  switch (head) {
    case "plan_metadata":
    case "verdict":
    case "decision":
    case "abstention_reason":
      return t("planEyebrowOverview", "Overview");
    case "medication_schedule": return t("planMedSchedule", "Medication schedule");
    case "drug_interactions": return t("planEyebrowInteractions", "Interactions");
    case "case_facts": return t("planSecContext");
    case "goals": return t("planSecGoals");
    case "assessments":
    case "recommended_assessments": return t("planSecAssessments");
    case "diet_plan": return t("planEyebrowDiet", "Nutrition");
    case "safety_alerts": return t("planTileAlerts", "Safety alerts");
    case "reassessment": return t("planOvReassess", "Reassessment");
    case "uncertainty": return t("planUncertaintyTitle", "Stated uncertainty");
    default: return "";
  }
}

// Only the doctor-facing projection changes; original verification records remain intact.
export function doctorFindingDetail(detail: string, code = ""): string {
  // The published route contract explicitly requires locale headline OR this
  // server-localized explanation, never both. The workspace's wordedPaths
  // calls this same rule, so the content meter records the replacement.
  if (["REGISTRY_SAFETY_METADATA_NOT_RECORDED", "REGISTRY_CONTRAINDICATIONS_NOT_RECORDED", "REGISTRY_PRECAUTIONS_NOT_RECORDED"].includes(code)) return "";
  // Match the complete known diagnostic template and its typed finding code.
  // Any extra clinical prose, even after a familiar diagnostic phrase, is retained.
  const templates: Record<string, RegExp> = {
    CLINICAL_PROPOSAL_AWAITING_DOCTOR: /^These proposals lack verified evidence and require explicit Doctor review before Patient delivery\.$/,
    EVIDENCE_RETRACTION_STATUS_LIMITED: /^Source retraction checks are limited to supplied publication metadata and the local registry\. Current worldwide retraction status is not independently certified; Doctor review is required\.$/,
    SUPPLEMENTARY_SEARCHES_NOT_REQUESTED: /^Policy limits retrieval to the assessment's required knowledge gaps\.$/,
    FACT_SOURCE_QUOTE_ALIGNED: /^\d+ quotation\(s\) realigned to their own source span without a provider call; no number changed\.$/,
    UNVERIFIABLE_FACTS_WITHHELD: /^\d+ extracted fact\(s\) did not quote the supplied text verbatim and were not admitted; the plan was written without them$/,
    UNREPAIRABLE_CLAIMS_WITHHELD: /^\d+ rejected path\(s\) named no plan leaf or statement and were withheld rather than repaired: \['[a-z_][a-z_0-9.]*'(?:, '[a-z_][a-z_0-9.]*')*\]$/,
    UNVERIFIED_CLAIMS_WITHHELD: /^\d+ claim\(s\) were not supported by verification and were withheld from the plan: [a-z_][a-z_0-9.]*(?:, [a-z_][a-z_0-9.]*)*$/,
    UNDISCLOSED_EMPTY_SECTIONS: /^\d+ clinical section\(s\) are empty with no withhold or omission explaining them: \['[a-z_][a-z_0-9.]*'(?:, '[a-z_][a-z_0-9.]*')*\]$/,
    REPAIRED_CLAIMS_NEED_DOCTOR_REVIEW: /^\d+ claim\(s\) were changed by the bounded repair and are delivered for the doctor to confirm$/,
    WRONG_OUTPUT_SCRIPT_WITHHELD: /^\d+ value\(s\) were still not in the plan language's script after the one bounded repair; withheld for the doctor to write$/,
  };
  return templates[code]?.test(detail) ? "" : detail;
}

/* A decision's spoken name: where, what, and about which item. The headline
   is a sentence, so its closing stop is dropped before the item follows. */
export function decisionLabel(where: string | undefined, headline: string, subject: string): string {
  const head = where ? `${where}: ${headline}` : headline;
  return subject ? `${head.replace(/[.!?。]+\s*$/u, "")} — ${subject}` : head;
}

/* Whose words a finding's subject is (backend PlanFinding.subject_source):
   the plan's own language, an English literature search, or the doctor's case
   text, whose language is whatever the doctor wrote in. Assess explanations
   may also fail the plan's language check; their actual language is not in the
   record. Use lang="" (unknown) for these rather than inheriting the interface
   or plan language. This preserves the explanation without claiming translation. */
export function findingSubjectLang(source: string, planLang: string | null, stated?: string | null): string | undefined {
  /* The server states the subject's language when it presented it from the
     view's own leaf or kept its English words (engine presentation_authority
     present_finding_subjects, Astra A-03); that statement wins. */
  if (stated) return stated;
  if (source === "plan") return planLang ?? undefined;
  if (source === "evidence") return "en";
  if (source === "case" || source === "assessment") return "";
  return undefined;
}

export function findingPhaseField(t: (k: string, f?: string) => string, field: string | undefined): string {
  switch (field) {
    case "goal": return t("planPhaseGoal", "Goal");
    case "entry_criteria": return t("planPhaseEntry", "Entry criteria");
    case "progression_criteria": return t("planPhaseProgress", "Progression criteria");
    case "regression_criteria": return t("planPhaseRegress", "Regression criteria");
    case "duration":
    case "duration_days":
      return t("planFindingAtDuration", "Duration");
    case "phase_name": return t("planFindingAtName", "Phase name");
    default: return "";
  }
}

/* WHERE A PATH IS, IN WORDS. The path is the row's CURRENT path in the plan on
   screen, as the server placed it (plan-review/1.2.0 findings[i].row, engine
   root 4.1); nothing here moves it. A row the server says is not delivered is
   named by its caller (planFindingAtExerciseRemoved / planFindingAtItemRemoved). */
export function findingLocation(t: (k: string, f?: string) => string, path: string): { named: string; raw: string } {
  // External lookup numbering is not a medication's position in the plan.
  if (/^drug_label:\d+$/.test(path) || path.startsWith('drug_label_coverage:')) return { named: t("planEvidenceTitle"), raw: path };
  const parts = path.split(/[.[\]]+/).filter(Boolean);
  const nth = (index: number) => (/^\d+$/.test(parts[index] ?? "") ? Number(parts[index]) + 1 : 0);
  const named: string[] = [];
  let used = 1;
  if (parts[0] === "phases" && nth(1)) {
    named.push(fill(t("planPhaseN", "Phase {n}"), { n: nth(1) }));
    used = 2;
    const field = findingPhaseField(t, parts[2]);
    if (parts[2] === "exercises" && nth(3)) {
      named.push(fill(t("planFindingAtExercise", "Exercise {n}"), { n: nth(3) }));
      used = 4;
    } else if (field) {
      named.push(field);
      used = 3;
    }
  } else if (parts[0] === "facts" && nth(1)) {
    /* A layer-1 fact is listed nowhere on this screen, so no number is given;
       what the doctor can open is the case. An author statement about the
       case as a whole (`statements.N`) is listed nowhere either: raw path. */
    named.push(t("planFindingAtFact", "In the case the plan was built from"));
    used = parts.length;
  } else {
    const section = findingSection(t, parts[0] ?? "");
    if (!section) return { named: "", raw: path };
    named.push(nth(1) ? `${section} · ${nth(1)}` : section);
    used = nth(1) ? 2 : 1;
  }
  return { named: named.join(" · "), raw: parts.slice(used).join(".") };
}

/* The blocker's links after the first, one per place a click goes to (`keyOf`): a row
   blank in two fields has two paths but one place, and the list named it twice
   (staging 2026-10-27). The first target is the blocker's own button. */
export function blockerExtraTargets(paths: readonly string[], labelOf: (path: string) => string, keyOf: (path: string) => string): Array<{ target: string; label: string }> {
  const seen = new Set(paths.slice(0, 1).map(keyOf));
  return paths.slice(1).filter((target) => !seen.has(keyOf(target)) && !!seen.add(keyOf(target))).map((target) => ({ target, label: labelOf(target) }));
}

/**
 * How many weeks each phase covers, read from the payload's own duration text.
 *
 * The phases carry a human string — "1-2 hafta", "2-6 hafta", "6-12 hafta" —
 * whose endpoints reconcile with plan_metadata.total_duration_weeks (2 + 4 + 6
 * = 12). Each phase's span is therefore its endpoint minus the previous one.
 *
 * If any phase cannot be read, or the numbers do not run forwards, this returns
 * null and the timeline is not drawn at all. A bar chart of invented widths
 * would be a claim about the shape of someone's treatment.
 */
export const DAY_MS = 86_400_000;
export const WEEK_MS = 7 * DAY_MS;

/* "week" in the four languages the plan can be written in. Uzbek Latin may use
   either apostrophe form, so the letter is matched loosely. */
export const WEEK_WORD = /week|hafta|ҳафта|хафта|недел|нед\b/i;
export const DAY_WORD = /\bday|\bkun|кун|день|дня|дней|дн\b/i;

/** Explicit clinical week numbers belong to the case's own time origin. */
export function statedWeekRange(duration: string): [number, number] | null {
  if (!WEEK_WORD.test(duration) || DAY_WORD.test(duration) || phaseDates(duration)) return null;
  const match = duration.match(/(\d+)\s*[-–—]\s*(\d+)/);
  if (!match) {
    // "Week 11" identifies a clinical week; "11 weeks" is a duration.
    // Do not reinterpret the latter as a starting week.
    const single = duration.trim().match(/^(?:week|неделя|ҳафта|хафта|hafta)\s+(\d+)$/i);
    const week = single ? Number(single[1]) : 0;
    return week > 0 ? [week, week] : null;
  }
  const from = Number(match[1]);
  const to = Number(match[2]);
  return from > 0 && to >= from ? [from, to] : null;
}

/** Both ISO dates in a phase duration, or null. */
export function phaseDates(duration: string): [number, number] | null {
  const dates = duration.match(/\d{4}-\d{2}-\d{2}/g);
  if (!dates || dates.length < 2) return null;
  const from = Date.parse(dates[0] + "T00:00:00Z");
  const to = Date.parse(dates[dates.length - 1] + "T00:00:00Z");
  if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) return null;
  return [from, to];
}

/**
 * The week this phase ENDS on, from however the backend phrased it.
 *
 * The duration field is free text with no unit contract, and one plan mixes
 * units: phase 1 "Days 9-14 after surgery", phase 2 "Weeks 3-4 after surgery".
 * Reading the first number pair gave 14 then 4, a negative span, and the whole
 * timeline was discarded — which is why the hero's signature chart never drew
 * for any real plan while its markup sat ready.
 *
 * Everything is converted to a week ENDPOINT so mixed units reconcile: day 14
 * and week 2 are the same instant.
 */
export function phaseEndWeek(duration: string): number | null {
  const text = duration.trim();
  if (!text) return null;

  const numbers = text.match(/\d+/g);
  if (!numbers || !numbers.length) return null;

  /* A day range is still a day range when it is written before the word
     "week" appears later in the sentence, so days win only when the number
     itself is introduced as days. */
  const saysDays = DAY_WORD.test(text) && !WEEK_WORD.test(text.split(/\d/)[0] || "");
  const last = Number(numbers.length > 1 ? numbers[1] : numbers[0]);
  if (!Number.isFinite(last) || last <= 0) return null;

  if (saysDays) return Math.max(1, Math.ceil(last / 7));
  if (WEEK_WORD.test(text)) return last;
  /* No unit word at all: the historical form was a bare cumulative week range
     ("1-2", "3-4"), so weeks is the safe reading. */
  return last;
}

/**
 * How many weeks each phase occupies, for the timeline bar.
 *
 * THE NUMBER FIRST, BECAUSE THE PROSE IS NOT ENGLISH. `duration_days` is a
 * number the backend states for every phase; `duration` is prose written in the
 * PATIENT'S language. Reading only the prose meant `phaseDates` and
 * `phaseEndWeek` had to recognise "weeks"/"недели"/"hafta"/"ҳафта" and every
 * form each takes, so the parse failed outside English and the whole chart
 * silently disappeared — the doctor saw no timeline at all and nothing said
 * why. The number carries no language.
 *
 * Prose remains the fallback for a plan authored before `duration_days`
 * existed. Anything that cannot be read, or that produces a zero or negative
 * span, still returns null: a bar chart of invented widths is a claim about
 * someone's treatment.
 */
export function phaseSpans(phases: Dict[], totalWeeks: number): number[] | null {
  if (!phases.length) return null;

  const days = phases.map((phase) => {
    const value = Number(phase.duration_days);
    return Number.isFinite(value) && value > 0 ? value : null;
  });
  if (days.every((value) => value !== null)) {
    return (days as number[]).map((value) => value / 7);
  }

  const dated = phases.map((phase) => phaseDates(text(phase.duration)));
  if (dated.every(Boolean)) {
    const spans = (dated as [number, number][]).map(
      ([from, to]) => (to - from + DAY_MS) / WEEK_MS,
    );
    if (spans.every((span) => span > 0)) return spans;
  }

  const stated = phases.map((phase) => statedWeekRange(text(phase.duration)));
  if (stated.every((range) => range !== null)) {
    const ranges = stated as [number, number][];
    // Only contiguous, inclusive week ranges define unambiguous widths. Keep
    // the existing duration/date route for other historical formats.
    if (ranges.every(([from], index) => !index || from === ranges[index - 1][1] + 1)) {
      return ranges.map(([from, to]) => to - from + 1);
    }
  }

  const ends: number[] = [];
  for (const phase of phases) {
    const end = phaseEndWeek(text(phase.duration));
    if (end === null) return null;
    ends.push(end);
  }
  const spans = ends.map((end, index) => end - (index ? ends[index - 1] : 0));
  if (spans.some((span) => span <= 0)) return null;
  /* The last endpoint is the plan's length. If it contradicts the stated total,
     one of the two is wrong and neither should be drawn as fact. */
  if (totalWeeks > 0 && ends[ends.length - 1] !== totalWeeks) return null;
  return spans;
}

/** "Weeks 2-4" for the legend, derived from the same spans the bar uses. */
export function phaseWeekLabel(spans: number[], index: number): string {
  const start = spans.slice(0, index).reduce((a, b) => a + b, 0);
  const from = Math.round(start) + 1;
  const to = Math.round(start + spans[index]);
  return to > from ? `${from}-${to}` : `${from}`;
}

/** The verdict as a word the doctor reads, and the tone it carries. */
export const VERDICT_TILE: Readonly<Record<PlanVerdict, { key: string; fallback: string; tone: string }>> = {
  proceed: { key: "planVerdictProceed", fallback: "Proceed", tone: "is-ok" },
  caution: { key: "planVerdictCaution", fallback: "With caution", tone: "is-caution" },
  contraindicated: { key: "planVerdictContra", fallback: "Do not send", tone: "is-danger" },
  insufficient_information: {
    key: "planVerdictInsufficient",
    fallback: "Insufficient information",
    tone: "is-danger",
  },
  evidence_unavailable: {
    key: "planVerdictNoEvidence",
    fallback: "Evidence unavailable",
    tone: "is-danger",
  },
  technical_interruption: {
    key: "planVerdictTechnical",
    fallback: "Stopped for a technical reason",
    tone: "is-caution",
  },
};


/** How loudly to say an interaction. Block is a stop, not a caution. */
export function severityTone(value: string): "danger" | "warning" | "neutral" {
  const v = value.trim().toLowerCase();
  if (v === "block") return "danger";
  if (v === "ok") return "neutral";
  return "warning";
}


/** Minutes past midnight for "8:00", "08:00", "08:00:00"; null for anything else. */
export function minutesOfDay(value: string): number | null {
  const match = /^\s*(\d{1,2})[:.](\d{2})/.exec(value);
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (!Number.isFinite(hours) || !Number.isFinite(minutes)) return null;
  if (hours > 23 || minutes > 59) return null;
  return hours * 60 + minutes;
}

/** "08:00" from minutes past midnight. */
export function clockLabel(minutes: number): string {
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

/* The job's lifecycle, as an export must state it. Anything not approved or
   delivered is printed as such; "unknown" when the caller sent no status. */
export const LIFECYCLE_FALLBACK: Record<string, string> = {
  succeeded: "Draft — not approved",
  approving: "Approval in progress — not approved",
  approved: "Approved",
  delivered: "Approved and delivered",
  active: "Approved and active",
  rejected: "Rejected — not approved",
  needs_clinician_input: "Held for clinical review — not approved",
  failed: "Generation failed — no plan",
  cancelled: "Cancelled — not approved",
  unknown: "Status unknown — treat as not approved",
};

export function approvalCompleted(status: string | null | undefined): boolean {
  return status === "approved" || status === "delivered";
}

/* ---- FITT-VP applicability (server-computed, see dose_applicability.py) ---- */
/* `not_stated_ok`: blank, and allowed to stay blank (engine UI-R2 contract,
   2026-10-11) — not a field the doctor is asked to state. */
export type FittState = "stated" | "not_applicable" | "inherited" | "missing" | "not_stated_ok";
export type FittField = { field: string; label: string; state: FittState; reason?: string; source?: string; value?: unknown };
export const FITT_LABELS: Array<[string, string, string]> = [
  ["sets", "planDoseSetsLabel", "Sets"],
  ["reps", "planDoseRepsLabel", "Reps"],
  ["duration_minutes", "planDoseMinutesLabel", "Minutes"],
  ["hold_seconds", "planDoseHoldLabel", "Hold (s)"],
  ["rest_seconds", "planDoseRestLabel", "Rest (s)"],
  ["days_per_week", "planDoseDaysLabel", "Days a week"],
  ["stop_if_pain_exceeds", "planDosePainLabel", "Stop if pain exceeds (0-10)"],
  ["intensity", "planChipIntensity", "Intensity"],
  ["progression", "planChipProgression", "Progress when"],
  ["regression", "planChipRegression", "Ease off when"],
];
/* THE SERVER'S PER-FIELD APPLICABILITY, AS THIS SCREEN READS IT. A pain
   limit belongs to an exercise only when the exercise states its own
   (`stop_if_pain_exceeds` "stated"); there is no plan-level stop list to
   inherit it from, so an inherited or missing pain limit is not a dose field
   the doctor is asked to state (owner decision 3, 2026-10-01). Every reader of
   the applicability (the row, the attention count, the decision list) reads
   it through this one function. */
export function doseApplicabilityOf(exercise: Dict): Dict | null {
  const raw = isDict(exercise.dose_applicability) ? exercise.dose_applicability : null;
  if (!raw) return null;
  const pain = raw.stop_if_pain_exceeds;
  if (pain === undefined || (isDict(pain) && pain.state === "stated")) return raw;
  return Object.fromEntries(Object.entries(raw).filter(([field]) => field !== "stop_if_pain_exceeds"));
}

export function fittOf(exercise: Dict, t: (k: string, f: string) => string): FittField[] {
  const raw = doseApplicabilityOf(exercise);
  if (!raw) return [];
  return FITT_LABELS.flatMap(([field, key, fallback]) => {
    const entry = raw[field];
    if (!isDict(entry) || typeof entry.state !== "string") return [];
    return [{ field, label: t(key, fallback), state: entry.state as FittState, reason: typeof entry.reason === "string" ? entry.reason : undefined, source: typeof entry.source === "string" ? entry.source : undefined, value: entry.value }];
  });
}
export function fittPlaceholder(fitt: FittField[], field: string, t: (k: string, f: string) => string): string | undefined {
  const f = fitt.find((row) => row.field === field);
  if (!f || f.state === "stated" || f.state === "not_stated_ok") return undefined;
  if (f.state === "missing") return t("planFittMissing", "not stated");
  if (f.state === "not_applicable") return `${t("planFittNa", "not applicable")} · ${codeText(t, "planFittReason_", f.reason)}`;
  return `${f.value != null ? `${f.value} · ` : ""}${codeText(t, "planFittSource_", f.source)}`;
}
/* The applicability is a server projection; it never travels back in an edit. */
export function withoutApplicability<T>(plan: T): T {
  const copy = JSON.parse(JSON.stringify(plan)) as Record<string, unknown>;
  if (Array.isArray(copy.phases)) {
    for (const phase of copy.phases) {
      if (isDict(phase) && Array.isArray(phase.exercises)) {
        for (const ex of phase.exercises) if (isDict(ex)) delete ex.dose_applicability;
      }
    }
  }
  return copy as T;
}

export function dosageOf(exercise: Dict, t: (k: string, f: string) => string, lang: LanguageCode): string {
  const parts: string[] = [];
  const sets = text(exercise.sets);
  const reps = text(exercise.reps);
  if (sets && reps) parts.push(sets + " × " + reps);
  else if (reps) parts.push(reps);
  /* `sets` and `reps` are independent optional fields (entities.py:305-306).
     A sets-plus-hold or sets-plus-duration prescription lost its set count
     here (Astra audit 2026-09-05). */
  else if (sets) parts.push(counted(t, lang, "planDoseSets", sets));
  const minutes = text(exercise.duration_minutes);
  if (minutes) parts.push(counted(t, lang, "planDoseMinutes", minutes));
  /* Built by concatenation these read "120с отдых": no space between the
     numeral and its unit, where the minutes beside them had one, and a
     nominative noun trailing a measurement. Russian wants "отдых 120 с". Word
     order is not something a join can decide, so each language gets the whole
     phrase and places the number itself. */
  const hold = text(exercise.hold_seconds);
  if (hold) parts.push(fill(t("planDoseHold", "{n} s hold"), { n: hold }));
  const rest = text(exercise.rest_seconds);
  if (rest) parts.push(fill(t("planDoseRest", "{n} s rest"), { n: rest }));
  return parts.join(" · ");
}

/* WHERE EACH ATTRIBUTE IS READ.
   Setup and the pain ceiling stay with the dose (a dose is never read without
   its limb, loading or stop threshold, board review 2026-09-05). The
   contraindication is printed in full on the row, always: it is the sentence
   that says do not perform this movement, and it is never folded behind a
   count. Everything else is the exercise's guidance, summarised on one bar by
   what it holds (guidance, contraindications, precautions) and opened with
   "Open" (the owner's reference, 2026-09-28). */
export const SETUP_FIELDS = new Set(["laterality", "weight_bearing", "assistance_level", "stop_if_pain_exceeds"]);

export const ATTR_BORDER: Record<Tone, string> = {
  danger: "border-danger",
  warning: "border-warning",
  watch: "border-primary",
  neutral: "border-line-strong",
};

/** The non-empty values in order, each once. For a renderer that must draw
    every field an item carries, not the first non-empty one. */
export function distinctTexts(values: readonly string[]): string[] {
  const seen = new Set<string>();
  return values.filter((value) => {
    const key = value.trim();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** Where an exercise sits in its own progression across phases (engine root 4.4). */
export type ExerciseContinuation = {
  /** The earlier phase it continues, named, and what the plan says changes (may be empty). */
  from?: { phase: string; change: string };
  /** The later phases that continue it, named. */
  later: readonly string[];
  /** The occurrence id of the progression's first row: every row of one exercise shares it. */
  chain: string;
};

/* ONE EXERCISE ACROSS PHASES (engine root 4.4, UI-R8). The server links each
   continuation to the occurrence it continues (`continues_occurrence`, an
   occurrence_id, never a position); the plan states what changes
   (`change_from_previous_phase`). Read here, by identity, into one
   progression per exercise; nothing is inferred from names. */
export function exerciseContinuations(phases: readonly Dict[], phaseName: (index: number) => string): Map<string, ExerciseContinuation> {
  const byOccurrence = new Map<string, { path: string; phaseIndex: number; occurrence: string }>();
  phases.forEach((phase, phaseIndex) => list(phase.exercises).forEach((exercise, index) => {
    if (isDict(exercise) && text(exercise.occurrence_id)) byOccurrence.set(text(exercise.occurrence_id), { path: `phases.${phaseIndex}.exercises.${index}`, phaseIndex, occurrence: text(exercise.occurrence_id) });
  }));
  const from = new Map<string, { phaseIndex: number; change: string; previous: string }>();
  const later = new Map<string, number[]>();
  const occurrenceAt = new Map<string, string>();
  phases.forEach((phase, phaseIndex) => list(phase.exercises).forEach((exercise, index) => {
    if (!isDict(exercise)) return;
    const path = `phases.${phaseIndex}.exercises.${index}`;
    if (text(exercise.occurrence_id)) occurrenceAt.set(path, text(exercise.occurrence_id));
    const earlier = byOccurrence.get(text(exercise.continues_occurrence));
    if (!earlier || earlier.phaseIndex >= phaseIndex) return;
    from.set(path, { phaseIndex: earlier.phaseIndex, change: text(exercise.change_from_previous_phase), previous: earlier.path });
    later.set(earlier.path, [...(later.get(earlier.path) ?? []), phaseIndex]);
  }));
  const chainOf = (path: string): string => {
    let at = path;
    for (let guard = 0; from.has(at) && guard < 64; guard += 1) at = from.get(at)!.previous;
    return occurrenceAt.get(at) ?? at;
  };
  const out = new Map<string, ExerciseContinuation>();
  for (const path of new Set([...from.keys(), ...later.keys()])) {
    const previous = from.get(path);
    out.set(path, {
      from: previous ? { phase: phaseName(previous.phaseIndex), change: previous.change } : undefined,
      later: (later.get(path) ?? []).map(phaseName),
      chain: chainOf(path),
    });
  }
  return out;
}
