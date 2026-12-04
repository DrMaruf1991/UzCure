/**
 * One prescription projection for every surface that shows an exercise to a
 * patient, a caregiver or a printer.
 *
 * The physician's plan row (plan-workspace.tsx ATTRIBUTES) prints dose, setup
 * (side, weight-bearing, assistance), safety (contraindications, precautions,
 * stop threshold, monitoring, ease-off) and the how-to instruction. The
 * patient's plan printed sets/reps/hold/frequency and a precaution; the
 * patient's Today printed "3 x 10 · 30 sec hold" in English under every
 * language; the caregiver saw prescribed sets/reps only. Duration, rest,
 * days a week, side, assistance, weight-bearing, intensity, monitoring and the
 * ease-off rule had no rendering path to the person performing the exercise
 * (board round 2, 2026-09-05). This module is that path: the same fields, the
 * same vocabulary keys, in every language.
 */
import type { LanguageCode } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { attributeValueLabel } from "@/lib/controlled-vocabulary";
import { counted } from "@/lib/i18n/counted";

export type PrescriptionLike = {
  sets?: number | string | null;
  reps?: number | string | null;
  hold_seconds?: number | string | null;
  duration_minutes?: number | string | null;
  rest_seconds?: number | string | null;
  days_per_week?: number | string | null;
  frequency?: string | null;
  intensity?: string | null;
  laterality?: string | null;
  weight_bearing?: string | null;
  assistance_level?: string | null;
  instructions?: string | null;
  description?: string | null;
  contraindications?: string | string[] | null;
  precautions?: string | string[] | null;
  monitoring?: string | string[] | null;
  progression?: string | null;
  regression?: string | null;
  stop_if_pain_exceeds?: number | string | null;
  notes?: string | null;
  video_url?: string | null;
  media_state?: string | null;
};

export type Translate = (key: string, fallback: string) => string;

export type PrescriptionFact = {
  field: string;
  label: string;
  value: string;
  tone: "danger" | "warning" | "watch" | "neutral";
};

export type Prescription = {
  /** "3 × 10 · hold 30 s · rest 60 s · 20 min · 5 days a week · twice daily" or null. */
  dose: string | null;
  /** Side, weight-bearing, assistance — the setup that must be read with the dose. */
  setup: PrescriptionFact[];
  /** Contraindications, precautions, stop threshold, monitoring, ease-off — never folded. */
  safety: PrescriptionFact[];
  /** Intensity, progression, notes — guidance that may fold. */
  guidance: PrescriptionFact[];
  /** How to perform, addressed to the patient. */
  instruction: string | null;
};

const text = (value: unknown): string => {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map((item) => text(item)).filter(Boolean).join("; ");
  const s = String(value).trim();
  return s === "null" || s === "undefined" ? "" : s;
};

const num = (value: unknown): number | null => {
  const s = text(value);
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) && n > 0 ? n : null;
};

/* The pain ceiling admits zero: "stop at any pain" is a prescription the
   physician's editor allows (0-10), and the projection must carry it. */
const ceiling = (value: unknown): number | null => {
  const s = text(value);
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) && n >= 0 ? n : null;
};

export function prescriptionOf(
  exercise: PrescriptionLike,
  t: Translate,
  lang: LanguageCode,
): Prescription {
  /* Every number a patient reads — sets, repetitions, seconds — through the one
     formatter that knows Chrome has no Uzbek Latin data. A local Intl call with
     `uz` falls back to the browser's own locale, so the same prescription could
     group its digits one way on the doctor's screen and another on the
     patient's. */
  const fmt = (n: number) => formatNumber(lang, n);
  const sets = num(exercise.sets);
  const reps = num(exercise.reps);
  const hold = num(exercise.hold_seconds);
  const minutes = num(exercise.duration_minutes);
  const rest = num(exercise.rest_seconds);
  const days = num(exercise.days_per_week);
  const frequency = text(exercise.frequency);

  const parts: string[] = [];
  if (sets && reps) parts.push(`${fmt(sets)} × ${fmt(reps)}`);
  else if (sets) parts.push(counted(t, lang, "ptDoseSetsCount", sets));
  else if (reps) parts.push(counted(t, lang, "ptDoseRepsCount", reps));
  if (hold) parts.push(`${t("ptDoseHold", "hold")} ${fmt(hold)} ${t("ptDoseSecondsShort", "s")}`);
  if (rest) parts.push(`${t("ptDoseRest", "rest")} ${fmt(rest)} ${t("ptDoseSecondsShort", "s")}`);
  if (minutes) parts.push(`${fmt(minutes)} ${t("ptDoseMinutesShort", "min")}`);
  if (days) parts.push(counted(t, lang, "ptDoseDaysAWeekCount", days));
  if (frequency) parts.push(frequency);

  const fact = (field: keyof PrescriptionLike, key: string, fallback: string, tone: PrescriptionFact["tone"]): PrescriptionFact | null => {
    const value = text(exercise[field]);
    return value ? { field, label: t(key, fallback), value, tone } : null;
  };
  const stop = ceiling(exercise.stop_if_pain_exceeds);

  /* Controlled vocabularies, not prose: shown by their label in the reader's
     language, from the one table the doctor's review reads. A value outside the
     vocabulary is shown as received, never hidden. */
  const coded = (field: "laterality" | "weight_bearing" | "assistance_level", key: string, fallback: string, tone: PrescriptionFact["tone"]): PrescriptionFact | null => {
    const found = fact(field, key, fallback, tone);
    return found ? { ...found, value: attributeValueLabel((key, fallback) => t(key, fallback ?? key), field, found.value) } : null;
  };
  const setup = [
    coded("laterality", "planExLaterality", "Side", "neutral"),
    coded("weight_bearing", "planExWeightBear", "Weight-bearing", "warning"),
    coded("assistance_level", "planExAssistance", "Assistance", "neutral"),
  ].filter((f): f is PrescriptionFact => f !== null);

  const safety = [
    fact("contraindications", "planChipContra", "Do not do if", "danger"),
    fact("precautions", "planChipPrecaution", "Precautions", "warning"),
    stop !== null
      ? { field: "stop_if_pain_exceeds", label: t("planExStopPain", "Stop if pain exceeds"), value: t("ptStopIfPainExceeds", "Stop if pain goes above {n}/10.").replace("{n}", fmt(stop)), tone: "warning" as const }
      : null,
    fact("monitoring", "planChipMonitor", "Monitor", "watch"),
    fact("regression", "planChipRegression", "Ease off when", "warning"),
  ].filter((f): f is PrescriptionFact => f !== null);

  const guidance = [
    fact("intensity", "planChipIntensity", "Intensity", "neutral"),
    fact("progression", "planChipProgression", "Progress when", "neutral"),
    fact("notes", "planChipNotes", "Notes", "neutral"),
  ].filter((f): f is PrescriptionFact => f !== null);

  const instruction = text(exercise.instructions) || text(exercise.description) || null;

  return { dose: parts.length ? parts.join(" · ") : null, setup, safety, guidance, instruction };
}
