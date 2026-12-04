import type { PlanReviewAvailability } from '@/lib/plan-review-contract';

/** Why the decision panel is closed. A saved edit still being read back is "pending", not "unavailable". */
export function reviewClosedReason(state: PlanReviewAvailability, revisionPending: boolean): 'pending' | 'unavailable' | null {
  if (state.available) return null;
  return revisionPending ? 'pending' : 'unavailable';
}
