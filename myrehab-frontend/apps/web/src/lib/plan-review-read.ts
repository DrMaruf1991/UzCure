import type { JobRecord } from './job-contract';

export function createPlanReviewReadSequence() {
  let sequence = 0;
  return { begin: () => ++sequence, current: (ticket: number) => ticket === sequence };
}
export type PlanReviewReadSequence = ReturnType<typeof createPlanReviewReadSequence>;

/** Both the route read and accepted-edit readback enter the same authority
 * boundary. A delayed GET cannot roll the reviewed job back or change patient.
 * Replace the record: omitted server authority must never inherit old review. */
export function acceptPlanReviewRead(current: JobRecord | null, incoming: JobRecord): JobRecord | null {
  if (!current) return incoming;
  if (current.job_id !== incoming.job_id || (current.patient_id ?? null) !== (incoming.patient_id ?? null)) return current;
  if (typeof current.edit_count === 'number' && (typeof incoming.edit_count !== 'number' || incoming.edit_count < current.edit_count)) return current;
  return incoming;
}
