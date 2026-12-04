/** Existing editor bounds, aligned with the server's 600-second rest limit.
 * These limits are not clinical dosing recommendations. Empty remains unstated. */
export const DOSE_INPUT_BOUNDS = {
  sets: [0, 50], reps: [0, 500], duration_minutes: [0, 600],
  hold_seconds: [0, 600], rest_seconds: [0, 600], days_per_week: [1, 7],
  stop_if_pain_exceeds: [0, 10],
} as const;
export type NumericDoseField = keyof typeof DOSE_INPUT_BOUNDS;
export function parseDoseInput(field: NumericDoseField, value: unknown): number | null | undefined {
  const raw = String(value ?? '').trim();
  if (!raw) return null;
  if (!/^[0-9]+$/.test(raw)) return undefined;
  const number = Number(raw);
  const [min, max] = DOSE_INPUT_BOUNDS[field];
  return Number.isInteger(number) && number >= min && number <= max ? number : undefined;
}
