/* THE PLAN VERDICT VOCABULARY, ONCE.
 *
 * The verdict is the first word the doctor reads about a generation: in the
 * review queue, the inbox badge, the plan tile, the escalation reasons and the
 * progress screen. Each of those kept its own hand-written table, so a verdict
 * the server added could render as nothing (or as a raw enum) in one place and
 * correctly in another. Every table is now typed `Record<PlanVerdict, ...>`:
 * a verdict added here and missing from any table is a type error, and
 * scripts/test-plan-verdict-vocabulary.cjs pins this list to the served
 * contract (JobStatusResponse.verdict in contracts/plan-review).
 *
 * `technical_interruption` (engine Verdict.server_owned): no verified plan
 * exists for a reason in the service, not in the patient's case. It must never
 * be worded as a statement about the patient ("insufficient information"). */
export const PLAN_VERDICTS = [
  'proceed',
  'caution',
  'insufficient_information',
  'contraindicated',
  'evidence_unavailable',
  'technical_interruption',
] as const;
export type PlanVerdict = (typeof PLAN_VERDICTS)[number];

/** The fail-closed verdicts: no plan body; the doctor writes the plan. */
export const ABSTAINING_VERDICTS: ReadonlySet<string> = new Set<PlanVerdict>([
  'insufficient_information',
  'contraindicated',
  'evidence_unavailable',
  'technical_interruption',
]);

/** Verdicts that state something about the patient's case. */
export const PATIENT_VERDICTS: ReadonlySet<string> = new Set<PlanVerdict>(['insufficient_information', 'contraindicated']);

export const isPlanVerdict = (value: unknown): value is PlanVerdict =>
  typeof value === 'string' && (PLAN_VERDICTS as readonly string[]).includes(value);
