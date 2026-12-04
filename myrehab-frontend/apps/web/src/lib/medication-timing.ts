import { counter, type CountFn } from "@/lib/i18n/counted";
/* A MEDICINE'S CLOCK SCHEDULE, AS THE ENGINE READS IT.

   medication_schedule[i].dose_times is the scheduling authority: 24-hour HH:MM
   clocks, at most six (rec-engine domain/entities.py MedicationScheduleEntry,
   DOSE_TIME_PATTERN; an edit with any other value is refused by path,
   invalid_dose_times). `time` is only a patient-readable label in the plan's
   language. When the plan is approved, the reminder schedule is written from
   dose_times; `time` is read only when dose_times is absent, and a dose_times
   list whose length disagrees with the stated doses_per_day schedules nothing
   (infrastructure/plan_writer.py, services/prescription_time.py
   structured_dose_times).

   THE DEFECT THIS EXISTS FOR (independent audit ASTRA-02, 2026-10-09). The
   medication edit form showed and edited only `time` and copied the old
   dose_times forward, so a doctor who changed "08:00" to "10:00" saved a plan
   whose reminders still fired at 08:00. The form now edits dose_times itself,
   and a save is refused, by field, when what the doctor sees would not be
   what is scheduled. */

/** rec-engine entities.DOSE_TIME_PATTERN. */
export const DOSE_TIME_PATTERN = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
/** rec-engine MedicationScheduleEntry.dose_times maxItems. */
export const MAX_DOSE_TIMES = 6;

/** The clocks a doctor typed, split on commas, semicolons or spaces. */
export function splitClockList(value: string): string[] {
  return value.split(/[\s,;]+/).map((part) => part.trim()).filter(Boolean);
}

export type ClockListProblem =
  | { code: "format"; value: string }
  | { code: "too_many"; max: number }
  | { code: "repeated"; value: string };

/** Why a typed clock list cannot be saved as dose_times, or null. */
export function clockListProblem(times: readonly string[]): ClockListProblem | null {
  const bad = times.find((time) => !DOSE_TIME_PATTERN.test(time));
  if (bad !== undefined) return { code: "format", value: bad };
  if (times.length > MAX_DOSE_TIMES) return { code: "too_many", max: MAX_DOSE_TIMES };
  const seen = new Set<string>();
  for (const time of times) {
    if (seen.has(time)) return { code: "repeated", value: time };
    seen.add(time);
  }
  return null;
}

/* rec-engine prescription_time.exact_clock: a complete 24-hour or explicit
   AM/PM clock, normalised to HH:MM; anything else is not a clock. */
const LABEL_CLOCK = /^([0-9]{1,2}):([0-9]{2})(?:\s*([ap])\.?m\.?)?$/i;
function exactClock(value: string): string | null {
  const match = LABEL_CLOCK.exec(value.trim());
  if (!match) return null;
  let hour = Number(match[1]);
  const minute = Number(match[2]);
  const meridiem = match[3];
  if (minute > 59 || (meridiem && !(hour >= 1 && hour <= 12)) || (!meridiem && hour > 23)) return null;
  if (meridiem) hour = (hour % 12) + (meridiem.toLowerCase() === "p" ? 12 : 0);
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

/** The clocks a `time` label states when it is nothing but clocks
    (prescription_time.punctuated_clock_list); null for a worded label. */
export function labelClocks(label: unknown): string[] | null {
  if (typeof label !== "string" || !label.trim()) return null;
  const slots = label.trim().split(/\s*[,;]\s*/).map(exactClock);
  return slots.every((slot): slot is string => slot !== null) ? [...new Set(slots)].sort() : null;
}

/* ONE SCHEDULE PER MEDICINE: THE STRUCTURED FIELDS (ASTRA-02, ASTRA-R4-01).
   rec-engine application/medication_edit_contract.py is the owner: a row whose
   schedule is exactly one the doctor reviewed needs nothing; any other row is
   saved only when the edit names it in plan_metadata.medication_timing_confirmed
   (the doctor's statement that the structured fields are the schedule the
   wording describes), and a changed row whose structured fields contradict
   each other is refused by field. The labels are never read to decide either.
   These are the engine's keys; absent and empty are different schedules (an
   absent dose_times reads the `time` clock, [] schedules no clock). */
export const MEDICATION_LABEL_KEYS = ["time", "frequency", "duration"] as const;
export const MEDICATION_STRUCTURED_KEYS = ["dose_times", "doses_per_day", "interval_days", "weekdays", "as_needed", "course_days", "open_course"] as const;
/** What the engine compares to decide a schedule changed (medication_edit_contract.schedule_signature). */
export const MEDICATION_SCHEDULE_KEYS = ["medication", ...MEDICATION_LABEL_KEYS, ...MEDICATION_STRUCTURED_KEYS] as const;
export const MEDICATION_TIMING_CONFIRMATION_FLAG = "medication_timing_confirmed";

const ABSENT = { __absent__: true };
function scheduleSignature(row: Record<string, unknown> | null | undefined): string {
  const value = row ?? {};
  return JSON.stringify(MEDICATION_SCHEDULE_KEYS.map((key) => (Object.hasOwn(value, key) ? value[key] ?? null : ABSENT)));
}
/** Whether `after`'s schedule differs from `before`'s (a new row always does). */
export function medicationScheduleChanged(before: Record<string, unknown> | null | undefined, after: Record<string, unknown>): boolean {
  return !before || scheduleSignature(before) !== scheduleSignature(after);
}

export type MedicationTimingProblem =
  | { code: "label_disagrees"; label: string; doseTimes: string[] }
  | { code: "count_disagrees"; dosesPerDay: number; doseTimes: string[] }
  /** The engine cannot schedule these structured fields together (prescription_time.structured_cadence). */
  | { code: "fields_contradict"; field: "interval_days" | "weekdays" | "course_days" };

const isCount = (value: unknown): value is number => typeof value === "number" && Number.isInteger(value);

/** Why this medication row, as it would be saved, would schedule something
    other than what the doctor sees in it; null when the two agree. */
export function medicationTimingProblem(row: Record<string, unknown>): MedicationTimingProblem | null {
  /* An absent (or null) dose_times is the legacy form: the engine reads the
     `time` clock itself (plan_writer), so the label cannot disagree with it. */
  const explicit = Array.isArray(row.dose_times);
  const doseTimes = explicit ? (row.dose_times as unknown[]).filter((time): time is string => typeof time === "string") : [];
  const stated = explicit ? labelClocks(row.time) : null;
  if (stated) {
    const scheduled = [...new Set(doseTimes)].sort();
    if (stated.length !== scheduled.length || stated.some((time, index) => time !== scheduled[index])) {
      return { code: "label_disagrees", label: String(row.time).trim(), doseTimes };
    }
  }
  const perDay = row.doses_per_day;
  if (doseTimes.length && isCount(perDay) && perDay !== new Set(doseTimes).size) {
    return { code: "count_disagrees", dosesPerDay: perDay, doseTimes };
  }
  const weekdays = Array.isArray(row.weekdays) && row.weekdays.length > 0;
  const interval = row.interval_days !== null && row.interval_days !== undefined;
  if (row.as_needed === true && interval) return { code: "fields_contradict", field: "interval_days" };
  if (row.as_needed === true && weekdays) return { code: "fields_contradict", field: "weekdays" };
  if (weekdays && interval) return { code: "fields_contradict", field: "interval_days" };
  if (row.open_course === true && row.course_days !== null && row.course_days !== undefined) return { code: "fields_contradict", field: "course_days" };
  return null;
}

/* THE OPERATIVE SCHEDULE IS RENDERED, NEVER TYPED (ASTRA-02, run 5).
   A confirmation tick recorded an assertion that free-text wording agreed with
   the structured fields; it never made them agree. The wording (`time`,
   `frequency`, `duration`) is now provenance only: the generated or quoted
   text, never edited and never operative (rec-engine medication_edit_contract
   refuses a changed row whose wording is neither reviewed provenance nor
   empty). What the doctor and patient read as the schedule is rendered here,
   deterministically, from the structured fields alone. Nothing is read out of
   prose; an unstated field stays unstated, and a row whose schedule cannot be
   rendered is unresolved (`medicationScheduleUnresolved`), which the server
   refuses on a changed row. */
export type ScheduleLanguage = "en" | "ru" | "uz" | "uz-Cyrl";

const canonicalCount = (value: unknown, low: number, high: number): number | null =>
  typeof value === "number" && Number.isInteger(value) && value >= low && value <= high ? value : null;

function canonicalWeekdays(value: unknown): number[] {
  if (!Array.isArray(value) || !value.every((day) => canonicalCount(day, 1, 7) !== null)) return [];
  return [...new Set(value as number[])].sort((a, b) => a - b);
}

/** Structured keys a row lacks for its schedule to be rendered without words
    (rec-engine medication_edit_contract.unresolved_schedule). */
export function medicationScheduleUnresolved(row: Record<string, unknown>): Array<"interval_days" | "dose_times" | "course_days"> {
  const missing: Array<"interval_days" | "dose_times" | "course_days"> = [];
  const asNeeded = row.as_needed === true;
  const perDay = canonicalCount(row.doses_per_day, 1, 12);
  const interval = canonicalCount(row.interval_days, 1, 366);
  const weekdays = canonicalWeekdays(row.weekdays);
  if (!asNeeded) {
    if (!(weekdays.length > 0 && interval === null) && !(interval !== null && weekdays.length === 0)) missing.push("interval_days");
    const times = Array.isArray(row.dose_times) ? row.dose_times : [];
    if (!times.length && perDay === null) missing.push("dose_times");
  }
  if (canonicalCount(row.course_days, 1, 3650) === null && row.open_course !== true) missing.push("course_days");
  return missing;
}

const WORDS: Record<ScheduleLanguage, {
  /* Counted phrases are counted messages (lib/i18n/counted.ts, root CG). */
  asNeeded: string; daily: string; everyN: CountFn; onDays: (days: string) => string;
  perDay: CountFn; at: (times: string) => string; forDays: CountFn; ongoing: string; weekday: string[];
}> = {
  en: {
    asNeeded: "as needed", daily: "every day", everyN: counter("en", { one: "every {n} day", other: "every {n} days" }), onDays: (d) => `on ${d}`,
    perDay: counter("en", { one: "once a day", other: "{n} times a day" }), at: (t) => `at ${t}`,
    forDays: counter("en", { one: "for {n} day", other: "for {n} days" }), ongoing: "ongoing, no end date",
    weekday: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
  },
  ru: {
    asNeeded: "по необходимости", daily: "ежедневно", everyN: counter("ru", { one: "каждые {n} дн.", few: "каждые {n} дн.", many: "каждые {n} дн.", other: "каждые {n} дн." }), onDays: (d) => `по дням: ${d}`,
    perDay: counter("ru", { one: "{n} р. в день", few: "{n} р. в день", many: "{n} р. в день", other: "{n} р. в день" }), at: (t) => `в ${t}`,
    forDays: counter("ru", { one: "в течение {n} дн.", few: "в течение {n} дн.", many: "в течение {n} дн.", other: "в течение {n} дн." }), ongoing: "постоянно, без даты окончания",
    weekday: ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"],
  },
  uz: {
    asNeeded: "zarur boʻlganda", daily: "har kuni", everyN: counter("uz", { one: "har {n} kunda", other: "har {n} kunda" }), onDays: (d) => `kunlari: ${d}`,
    perDay: counter("uz", { one: "kuniga {n} marta", other: "kuniga {n} marta" }), at: (t) => `soat ${t} da`,
    forDays: counter("uz", { one: "{n} kun davomida", other: "{n} kun davomida" }), ongoing: "doimiy, tugash sanasisiz",
    weekday: ["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"],
  },
  "uz-Cyrl": {
    asNeeded: "зарур бўлганда", daily: "ҳар куни", everyN: counter("uz-Cyrl", { one: "ҳар {n} кунда", other: "ҳар {n} кунда" }), onDays: (d) => `кунлари: ${d}`,
    perDay: counter("uz-Cyrl", { one: "кунига {n} марта", other: "кунига {n} марта" }), at: (t) => `соат ${t} да`,
    forDays: counter("uz-Cyrl", { one: "{n} кун давомида", other: "{n} кун давомида" }), ongoing: "доимий, тугаш санасиз",
    weekday: ["Ду", "Се", "Чо", "Па", "Жу", "Ша", "Як"],
  },
};

/** The operative schedule sentence, from the structured fields only; null when
    it cannot be rendered (unresolved). Deterministic for every language. */
export function renderMedicationSchedule(row: Record<string, unknown>, language: ScheduleLanguage): string | null {
  if (medicationScheduleUnresolved(row).length) return null;
  const w = WORDS[language] ?? WORDS.en;
  const parts: string[] = [];
  if (row.as_needed === true) parts.push(w.asNeeded);
  else {
    const weekdays = canonicalWeekdays(row.weekdays);
    const interval = canonicalCount(row.interval_days, 1, 366);
    parts.push(weekdays.length ? w.onDays(weekdays.map((day) => w.weekday[day - 1]).join(", ")) : interval === 1 ? w.daily : w.everyN(interval as number));
  }
  const times = Array.isArray(row.dose_times) ? [...new Set((row.dose_times as unknown[]).filter((t): t is string => typeof t === "string" && DOSE_TIME_PATTERN.test(t)))].sort() : [];
  const perDay = canonicalCount(row.doses_per_day, 1, 12);
  if (perDay !== null) parts.push(w.perDay(perDay));
  else if (times.length) parts.push(w.perDay(times.length));
  if (times.length) parts.push(w.at(times.join(", ")));
  const course = canonicalCount(row.course_days, 1, 3650);
  if (course !== null) parts.push(w.forDays(course));
  else if (row.open_course === true) parts.push(w.ongoing);
  return parts.join(", ");
}

/** The wording keys of a row that differ from the reviewed provenance and are not empty. */
export function medicationWordingEdited(base: Record<string, unknown> | null | undefined, item: Record<string, unknown>): string[] {
  const blank = MEDICATION_LABEL_KEYS.every((key) => item[key] === undefined || item[key] === null || item[key] === "");
  if (blank) return [];
  return MEDICATION_LABEL_KEYS.filter((key) => (item[key] ?? "") !== (base?.[key] ?? ""));
}
